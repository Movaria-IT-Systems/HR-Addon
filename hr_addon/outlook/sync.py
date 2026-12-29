# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Keeps the Outlook calendar of an employee in line with their approved absences.

There is only one operation: compare what should be in the calendar (`blocks`) with what we
wrote (Outlook Calendar Entry), and correct the difference. Approving, cancelling and the
nightly run all do the same, so a missed or failed step is repaired by the next one.

What the employee does in Outlook wins: an entry they delete is not written again.
Entries of the past stay as they are, unless the request was cancelled.

Every entry names the site that wrote it. A copy of the site brings the entries along, but
they belong to real calendars, so only the site that wrote an entry may change it.
"""

import hashlib
import json
from functools import partial

import frappe
from frappe import _
from frappe.utils import add_days, cint, getdate
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock

from hr_addon.outlook import blocks as calendar
from hr_addon.outlook.config import SETTINGS, is_enabled, read_config
from hr_addon.outlook.graph import GraphCalendar, GraphError

ENTRY = "Outlook Calendar Entry"
WAITING = "Waiting"
WRITTEN = "Written"
FAILED = "Failed"
DELETED = "Deleted in Outlook"

# Tried again every hour for a day, then once a night.
HOURLY_ATTEMPTS = 24
REPORT_AFTER_ATTEMPTS = 3
KEEP_DAYS = 365


def own(**filters):
	"""Filters for the entries this site wrote."""
	return {"site": frappe.local.site, **filters}


# ---------------------------------------------------------------- when it runs


def on_request_change(doc, method=None):
	"""Leave Application and Attendance Request, on every change of a decided request."""
	if doc.docstatus == 0 or not doc.employee:
		return
	if doc.doctype == "Attendance Request" and doc.reason != "Work From Home":
		return
	if is_enabled():
		# Only after the commit: a decision that is rolled back must not reach Outlook.
		frappe.db.after_commit.add(partial(enqueue_employee, doc.employee))


def enqueue_employee(employee):
	# Not deduplicated: a job that already runs may have read the data before this change.
	frappe.enqueue("hr_addon.outlook.sync.sync_employee", queue="default", employee=employee)


def sync_all():
	"""Every night, and after the settings changed."""
	if not is_enabled():
		return
	_forget_old_entries()
	employees = set(frappe.get_all("Employee", filters={"status": "Active"}, pluck="name"))
	employees.update(frappe.get_all(ENTRY, filters=own(), pluck="employee", distinct=True))
	for employee in sorted(employees):
		enqueue_employee(employee)
	report_failures()


def retry_failed():
	"""Every hour. New access rights at Microsoft take up to two hours to work."""
	if not is_enabled():
		return
	for employee in frappe.get_all(
		ENTRY,
		filters=own(status=["in", [WAITING, FAILED]], attempts=["<", HOURLY_ATTEMPTS]),
		pluck="employee",
		distinct=True,
	):
		enqueue_employee(employee)


# ---------------------------------------------------------------- the comparison


def sync_employee(employee):
	lock = "outlook_" + hashlib.sha256(employee.encode()).hexdigest()[:24]
	try:
		with filelock(lock, timeout=60):
			# What another run changed while this one waited is visible only in a new transaction.
			frappe.db.commit()
			settings = frappe.get_single(SETTINGS)
			if is_enabled(settings):
				config = read_config(settings)
				_Sync(employee, config, GraphCalendar(config)).run()
	except LockTimeoutError:
		raise frappe.RetryBackgroundJobError from None


def due_blocks(blocks, today):
	"""What is written new: nothing that is over, and nothing from before the start date."""
	return [block for block in blocks if block.starts_in_time and block.last >= today]


class _Sync:
	def __init__(self, employee, config, graph):
		self.employee = employee
		self.config = config
		self.graph = graph
		self.today = getdate()
		# The user is also the sign-in name at Microsoft.
		self.mailbox = (frappe.db.get_value("Employee", employee, "user_id") or "").strip().lower()

	def run(self):
		entries = [
			frappe.get_doc(ENTRY, name)
			for name in frappe.get_all(ENTRY, filters=own(employee=self.employee), pluck="name")
		]
		since = min([self.today, *(getdate(entry.from_date) for entry in entries)])
		blocks = calendar.approved_blocks(self.employee, since, self.config)
		wanted = {block.key: block for block in blocks}
		new = {block.key: block for block in due_blocks(blocks, self.today)}
		try:
			# First remove, then write: a changed request is never in the calendar twice.
			keep = []
			for entry in entries:
				key = (entry.request_type, entry.request, str(getdate(entry.from_date)))
				block = wanted.get(key)
				if not block:
					if not self._stays_as_past(entry):
						self._attempt(entry, partial(self._replace, new=new))
				elif self._is_elsewhere(entry) and block.last >= self.today:
					self._attempt(entry, partial(self._move, block=block, new=new))
				else:
					new.pop(key, None)
					keep.append((entry, block))
			for entry, block in keep:
				self._attempt(entry, partial(self._write, block=block))
				if entry.status == DELETED:
					self._keep_deleted(entry, new)
			if self.mailbox:
				for block in new.values():
					self._attempt(self._new_entry(block), partial(self._write, block=block))
		except GraphError:
			# Microsoft is not reachable. The entry that noticed it is marked and tried again later.
			return

	def _attempt(self, entry, action):
		try:
			action(entry)
		except GraphError as error:
			entry.db_set({"status": FAILED, "last_error": str(error)[:140], "attempts": cint(entry.attempts) + 1})
			frappe.db.commit()
			if error.unreachable:
				raise
		else:
			frappe.db.commit()

	def _is_over(self, entry):
		# The last day is the one Outlook shows: it is noted only after a successful write.
		return getdate(entry.to_date) < self.today

	def _is_elsewhere(self, entry):
		return bool(self.mailbox) and entry.mailbox != self.mailbox and entry.status != DELETED

	def _stays_as_past(self, entry):
		"""An absence that is over and still approved, whose days are cut differently by now."""
		if not self._is_over(entry) or entry.status not in (WRITTEN, DELETED):
			return False
		fields = ["docstatus", "custom_skip_outlook"]
		if entry.request_type == "Leave Application":
			fields.append("status")
		request = frappe.db.get_value(entry.request_type, entry.request, fields, as_dict=True)
		return bool(
			request
			and request.docstatus == 1
			and not cint(request.custom_skip_outlook)
			and request.get("status", "Approved") == "Approved"
		)

	def _replace(self, entry, new):
		"""Remove an entry whose first day is not one any more. Its days may be in another block now."""
		if any(block.name == entry.request for block in new.values()):
			if entry.status == DELETED or (
				entry.event_id and not self.graph.find(entry.mailbox, entry.name)
			):
				self._keep_deleted(entry, new)
		self._remove(entry)

	def _keep_deleted(self, entry, new):
		"""The employee deleted this entry, so the same days of the same request are not written again."""
		for key, block in list(new.items()):
			same_request = (block.doctype, block.name) == (entry.request_type, entry.request)
			if same_request and block.first <= getdate(entry.to_date) and block.last >= getdate(entry.from_date):
				self._new_entry(new.pop(key), DELETED)

	def _move(self, entry, block, new):
		"""The employee has another sign-in name: the same mailbox renamed, or a different one."""
		key_is_new = new.pop(block.key, None)
		self._find_lost(entry)
		if entry.event_id:
			payload = calendar.event_payload(block, self.config)
			try:
				renamed = self.graph.update(self.mailbox, entry.event_id, payload)
			except GraphError as error:
				# 400: the ID belongs to another mailbox.
				if error.status != 400:
					raise
				renamed = False
			if renamed:
				entry.db_set("mailbox", self.mailbox)
				self._note_written(entry, block, _fingerprint(payload))
				return
		# From here on it is certain that the entry is not in the new mailbox.
		if key_is_new:
			new[block.key] = block
		try:
			self._remove(entry)
		except GraphError as error:
			# The old mailbox does not exist any more, and the entry went with it.
			if error.status != 404:
				raise
			_forget(entry)

	def _new_entry(self, block, status=WAITING):
		entry = frappe.new_doc(ENTRY)
		entry.update(
			{
				"employee": self.employee,
				"site": frappe.local.site,
				"mailbox": self.mailbox,
				"request_type": block.doctype,
				"request": block.name,
				"from_date": block.first,
				"to_date": block.last,
				"status": status,
			}
		)
		return entry.insert(ignore_permissions=True)

	def _write(self, entry, block):
		if entry.status == DELETED:
			return
		payload = calendar.event_payload(block, self.config)
		fingerprint = _fingerprint(payload)
		over = self._is_over(entry) and block.last < self.today
		if entry.status == WRITTEN and (entry.fingerprint == fingerprint or over):
			return

		self._find_lost(entry)
		if entry.event_id:
			if not self.graph.update(entry.mailbox, entry.event_id, payload):
				entry.db_set({"status": DELETED, "last_error": None, "reported": 0})
				return
		else:
			# Noted before the call: if the answer gets lost, the next run looks for the entry first.
			entry.db_set("asked", 1)
			frappe.db.commit()
			entry.event_id = self.graph.create(entry.mailbox, payload, entry.name)
		self._note_written(entry, block, fingerprint)

	def _note_written(self, entry, block, fingerprint):
		entry.db_set(
			{
				"event_id": entry.event_id,
				"to_date": block.last,
				"fingerprint": fingerprint,
				"status": WRITTEN,
				"last_error": None,
				"attempts": 0,
				"reported": 0,
			}
		)

	def _remove(self, entry):
		self._find_lost(entry)
		if entry.event_id:
			self.graph.delete(entry.mailbox, entry.event_id)
		_forget(entry)

	def _find_lost(self, entry):
		if not entry.event_id and cint(entry.asked):
			entry.event_id = self.graph.find(entry.mailbox, entry.name)
			if entry.event_id:
				entry.db_set("event_id", entry.event_id)


def _fingerprint(payload):
	return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _forget(entry):
	# Permanently: the copy in Deleted Document would keep the mailbox and the days for good.
	frappe.delete_doc(ENTRY, entry.name, ignore_permissions=True, force=True, delete_permanently=True)


# ---------------------------------------------------------------- housekeeping


def _forget_old_entries():
	"""Entries stay in Outlook. Only our note about them goes a year after the absence."""
	frappe.db.delete(ENTRY, {"to_date": ["<", add_days(getdate(), -KEEP_DAYS)]})


def report_failures():
	"""One message about all new problems, not one every night."""
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	user = frappe.db.get_single_value(SETTINGS, "outlook_report_to")
	failed = frappe.get_all(
		ENTRY,
		filters=own(status=FAILED, reported=0, attempts=[">=", REPORT_AFTER_ATTEMPTS]),
		pluck="name",
	)
	if not user or not failed:
		return
	enqueue_create_notification(
		user,
		{
			"type": "Alert",
			"document_type": SETTINGS,
			"document_name": SETTINGS,
			"subject": _("{0} absences could not be written to Outlook. See Outlook Calendar Entry.").format(
				len(failed)
			),
			"from_user": "Administrator",
		},
	)
	frappe.db.set_value(ENTRY, {"name": ["in", failed]}, "reported", 1, update_modified=False)
