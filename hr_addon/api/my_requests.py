# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Leave and home office requests of the logged-in employee, for the HR app calendar.

Requests are the normal Frappe HR documents: a Leave Application, or an
Attendance Request with reason "Work From Home". They are saved as drafts and
approved the usual way. Only drafts can be changed or withdrawn here.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, formatdate, getdate

from hr_addon.api.employee_app import _current_employee, _looks_like_illness
from hr_addon.hr_addon.overtime_requests import offered_leave_types

KINDS = {"leave": "Leave Application", "home_office": "Attendance Request"}
# An Attendance Request has no status of its own.
HOME_OFFICE_STATUS = {0: "Open", 1: "Approved", 2: "Cancelled"}
HALF_DAY_PARTS = ("Morning", "Afternoon")


def _doctype(kind):
	if kind not in KINDS:
		frappe.throw(_("Unknown request type {0}").format(kind))
	return KINDS[kind]


def _kind_of(doctype):
	return next(kind for kind, name in KINDS.items() if name == doctype)


def _own_draft(doctype, name, employee):
	doc = frappe.get_doc(doctype, name)
	if doc.employee != employee:
		frappe.throw(_("You can only change your own requests."), frappe.PermissionError)
	if doc.docstatus != 0 or (doctype == "Leave Application" and doc.status != "Open"):
		frappe.throw(_("This request was already decided. Ask HR to change it."))
	return doc


def request_payload(doc):
	kind = _kind_of(doc.doctype)
	payload = {
		"kind": kind,
		"doctype": doc.doctype,
		"name": doc.name,
		"from_date": str(doc.from_date),
		"to_date": str(doc.to_date),
		"half_day": cint(doc.half_day),
		"half_day_date": str(doc.half_day_date) if doc.half_day_date else None,
		"half_day_part": doc.get("custom_half_day_part") or None,
		"docstatus": doc.docstatus,
		"editable": doc.docstatus == 0,
	}
	if kind == "leave":
		payload.update(
			{
				"leave_type": doc.leave_type,
				"illness": _looks_like_illness(doc.leave_type),
				"status": doc.status,
				"note": doc.description or "",
				"total_days": flt(doc.total_leave_days),
				"editable": doc.docstatus == 0 and doc.status == "Open",
			}
		)
	else:
		payload.update({"status": HOME_OFFICE_STATUS[doc.docstatus], "note": doc.explanation or ""})
	return payload


@frappe.whitelist()
def get_my_requests():
	"""Every vacation, sick and home office request of the logged-in employee."""
	from hr_addon.hr_addon.leave_days import charged_leave_days, home_office_days

	employee = _current_employee()
	leaves = frappe.get_all(
		"Leave Application",
		filters={"employee": employee},
		fields=[
			"name",
			"leave_type",
			"from_date",
			"to_date",
			"half_day",
			"half_day_date",
			"description",
			"status",
			"docstatus",
		],
		order_by="from_date desc",
		limit=80,
	)
	homes = frappe.get_all(
		"Attendance Request",
		filters={"employee": employee, "reason": "Work From Home"},
		fields=["name", "from_date", "to_date", "half_day", "half_day_date", "explanation", "docstatus"],
		order_by="from_date desc",
		limit=80,
	)
	rows = []
	for row in leaves:
		illness = _looks_like_illness(row.leave_type)
		rows.append(
			{
				"kind": "sick" if illness else "leave",
				"request_kind": "leave",
				"name": row.name,
				"from_date": str(row.from_date),
				"to_date": str(row.to_date),
				"leave_type": row.leave_type,
				"days": flt(
					charged_leave_days(
						employee,
						row.leave_type,
						row.from_date,
						row.to_date,
						row.half_day,
						row.half_day_date,
					)
				),
				"calendar_days": date_diff(row.to_date, row.from_date) + 1,
				"half_day": bool(row.half_day),
				"note": row.description or "",
				"status": row.status,
				"docstatus": row.docstatus,
				"editable": row.docstatus == 0 and row.status == "Open",
			}
		)
	for row in homes:
		rows.append(
			{
				"kind": "home",
				"request_kind": "home_office",
				"name": row.name,
				"from_date": str(row.from_date),
				"to_date": str(row.to_date),
				"leave_type": None,
				"days": sum(
					home_office_days(
						employee, row.from_date, row.to_date, row.half_day, row.half_day_date
					).values()
				),
				"calendar_days": date_diff(row.to_date, row.from_date) + 1,
				"half_day": bool(row.half_day),
				"note": row.explanation or "",
				"status": HOME_OFFICE_STATUS[row.docstatus],
				"docstatus": row.docstatus,
				"editable": row.docstatus == 0,
			}
		)
	rows.sort(key=lambda row: (row["from_date"], row["name"]), reverse=True)
	return rows


@frappe.whitelist()
def get_my_request(kind, name):
	employee = _current_employee()
	doc = frappe.get_doc(_doctype(kind), name)
	if doc.employee != employee:
		frappe.throw(_("You can only open your own requests."), frappe.PermissionError)
	return request_payload(doc)


def _waiting_days_by_type(employee, exclude=None):
	"""Leave days in requests that are still waiting for approval, per leave type.

	Counted the same way as a saved application: 0-hour days and holidays are not included,
	even when an older request still stores them in total_leave_days.
	"""
	from hr_addon.hr_addon.leave_days import charged_leave_days

	rows = frappe.get_all(
		"Leave Application",
		filters={"employee": employee, "docstatus": 0, "status": "Open"},
		fields=["name", "leave_type", "from_date", "to_date", "half_day", "half_day_date"],
		ignore_permissions=True,
		limit_page_length=200,
	)
	totals = {}
	for row in rows:
		if exclude and row.name == exclude:
			continue
		days = charged_leave_days(
			employee, row.leave_type, row.from_date, row.to_date, row.half_day, row.half_day_date
		)
		totals[row.leave_type] = totals.get(row.leave_type, 0.0) + days
	return totals


@frappe.whitelist()
def get_request_options(from_date, exclude=None):
	"""Leave types with balance on `from_date`, illness types first.

	`balance` is what Frappe HR reports (allocation minus approved leave).
	`waiting` is days in requests not yet approved, and `available` is what's
	left once those are counted too. `exclude` is the request being edited, so
	its own days are not counted twice.
	"""
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	employee = _current_employee()
	try:
		details = get_leave_details(employee, getdate(from_date))
	except Exception:
		details = {}

	waiting = _waiting_days_by_type(employee, exclude)
	options = []
	for leave_type, row in (details.get("leave_allocation") or {}).items():
		balance = flt(row.get("remaining_leaves"))
		pending = flt(waiting.get(leave_type))
		options.append(
			{
				"leave_type": leave_type,
				"illness": _looks_like_illness(leave_type),
				"balance": balance,
				"waiting": pending,
				"available": flt(balance - pending),
				"without_pay": False,
			}
		)
	for leave_type in details.get("lwps") or []:
		if not any(option["leave_type"] == leave_type for option in options):
			options.append(
				{
					"leave_type": leave_type,
					"illness": _looks_like_illness(leave_type),
					"balance": None,
					"waiting": flt(waiting.get(leave_type)),
					"available": None,
					"without_pay": True,
				}
			)
	# Nobody has to be given sick days before falling ill. A sick leave type that may go
	# negative is always offered, without a balance.
	for leave_type in frappe.get_all(
		"Leave Type", filters={"allow_negative": 1}, pluck="name", ignore_permissions=True
	):
		if _looks_like_illness(leave_type) and not any(row["leave_type"] == leave_type for row in options):
			options.append(
				{
					"leave_type": leave_type,
					"illness": True,
					"balance": None,
					"waiting": flt(waiting.get(leave_type)),
					"available": None,
					"without_pay": False,
				}
			)
	# Time off for overtime is only offered while HR Addon Settings allows it.
	offered = offered_leave_types([row["leave_type"] for row in options])
	options = [row for row in options if row["leave_type"] in offered]
	options.sort(key=lambda row: (not row["illness"], row["without_pay"], row["leave_type"]))
	return {"leave_types": options}


@frappe.whitelist()
def get_leave_types(employee: str, date: str) -> list:
	"""Stands in for hrms.api.get_leave_types, which fills the leave types of the HR app's leave form."""
	from hrms.api import get_leave_types as all_leave_types

	return offered_leave_types(all_leave_types(employee, date))


@frappe.whitelist()
def preview_leave_days(leave_type, from_date, to_date=None, half_day=0, half_day_date=None):
	"""How many leave days will be deducted. 0-hour days and holidays count as nothing."""
	from hr_addon.hr_addon.leave_days import charged_leave_days

	employee = _current_employee()
	to_date = to_date or from_date
	if getdate(to_date) < getdate(from_date):
		return {"days": 0}
	days = charged_leave_days(
		employee,
		leave_type,
		getdate(from_date),
		getdate(to_date),
		cint(half_day),
		getdate(half_day_date) if cint(half_day) and half_day_date else None,
	)
	return {"days": flt(days)}


def _allocation_end(employee, leave_type, day):
	"""Last day of the leave allocation that covers `day`, or None."""
	return frappe.db.get_value(
		"Leave Allocation",
		{
			"employee": employee,
			"leave_type": leave_type,
			"docstatus": 1,
			"from_date": ["<=", day],
			"to_date": [">=", day],
		},
		"to_date",
	)


def split_by_allocation(employee, leave_type, from_date, to_date):
	"""The periods to request, one per leave allocation.

	Vacation over New Year comes from two years' allocations, and Frappe HR takes
	one allocation per Leave Application. Types without a fixed balance stay whole.
	"""
	free = frappe.db.get_value("Leave Type", leave_type, ["is_lwp", "allow_negative"])
	if free and any(free):
		return [(from_date, to_date)]
	periods = []
	start = from_date
	while start <= to_date:
		last = _allocation_end(employee, leave_type, start)
		if not last:
			if periods:
				frappe.throw(
					_("No {0} is allocated to you from {1} on. Ask HR, or end the request on {2}.").format(
						_(leave_type), formatdate(start), formatdate(add_days(start, -1))
					)
				)
			return [(from_date, to_date)]
		end = min(getdate(last), to_date)
		periods.append((start, end))
		start = add_days(end, 1)
	return periods


@frappe.whitelist(methods=["POST"])
def save_my_request(kind, from_date, to_date=None, leave_type=None, half_day=0, half_day_date=None, note=None, name=None, half_day_part=None):
	from hr_addon.hr_addon.leave_days import charged_leave_days

	employee = _current_employee()
	doctype = _doctype(kind)
	from_date = getdate(from_date)
	to_date = getdate(to_date or from_date)
	half_day = cint(half_day)
	if kind == "leave" and half_day and not half_day_part and name:
		# An app that was loaded before the choice existed does not send it. Keep what is stored.
		half_day_part = _own_draft(doctype, name, employee).get("custom_half_day_part")
	half_day_part = half_day_part if half_day and half_day_part in HALF_DAY_PARTS else None

	if kind == "leave":
		if not leave_type:
			frappe.throw(_("Choose a leave type."))
		if to_date < from_date:
			frappe.throw(_("The end date must be on or after the start date."))
		half_date = getdate(half_day_date or from_date) if half_day else None
		if half_date and from_date == to_date:
			half_date = from_date
		if half_date and not from_date <= half_date <= to_date:
			frappe.throw(_("Half Day Date should be between From Date and To Date"))
		periods = [
			(start, end, half_date if half_date and start <= half_date <= end else None)
			for start, end in split_by_allocation(employee, leave_type, from_date, to_date)
		]
		# A part that falls only on free days deducts nothing, so it is not requested.
		charged = [
			period
			for period in periods
			if charged_leave_days(employee, leave_type, period[0], period[1], bool(period[2]), period[2]) > 0
		] or periods[:1]
		saved = [
			_save_leave(employee, leave_type, *period, note, name if index == 0 else None, half_day_part)
			for index, period in enumerate(charged)
		]
		return {**request_payload(saved[0]), "parts": len(saved)}

	if name:
		doc = _own_draft(doctype, name, employee)
	else:
		doc = frappe.new_doc(doctype)
		doc.employee = employee
		doc.company = frappe.db.get_value("Employee", employee, "company")

	doc.from_date = from_date
	doc.to_date = to_date
	doc.half_day = half_day
	doc.half_day_date = getdate(half_day_date or from_date) if half_day else None

	doc.reason = "Work From Home"
	doc.explanation = note or ""
	doc.save()
	return {**request_payload(doc), "parts": 1}


def _save_leave(employee, leave_type, from_date, to_date, half_day_date, note, name=None, half_day_part=None):
	from hrms.hr.doctype.leave_application.leave_application import get_leave_approver

	if name:
		doc = _own_draft("Leave Application", name, employee)
	else:
		doc = frappe.new_doc("Leave Application")
		doc.employee = employee
		doc.company = frappe.db.get_value("Employee", employee, "company")
	doc.from_date = from_date
	doc.to_date = to_date
	doc.half_day = 1 if half_day_date else 0
	doc.half_day_date = half_day_date
	doc.custom_half_day_part = half_day_part if half_day_date else None
	doc.leave_type = leave_type
	doc.description = note or ""
	if not doc.leave_approver:
		doc.leave_approver = get_leave_approver(employee)
	doc.save()
	return doc


@frappe.whitelist(methods=["POST"])
def delete_my_request(kind, name):
	"""Withdraw a request that is still waiting for approval.

	Employees have no delete right on Leave Application, so the ownership and
	draft checks above stand in for it.
	"""
	employee = _current_employee()
	doctype = _doctype(kind)
	_own_draft(doctype, name, employee)
	frappe.delete_doc(doctype, name, ignore_permissions=True)
	return {"deleted": name}
