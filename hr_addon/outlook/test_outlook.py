# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

from datetime import date, time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
import requests
from frappe.tests.utils import FrappeTestCase

from hr_addon.outlook import blocks as calendar
from hr_addon.outlook import graph, sync
from hr_addon.outlook.config import Config, is_enabled

CONFIG = Config(
	tenant_id="tenant",
	client_id="client",
	start_date=date(2027, 1, 1),
	time_zone="W. Europe Standard Time",
	vacation_type="Privilege Leave",
	home_office=True,
	morning_start=time(8),
	midday=time(12),
	afternoon_end=time(17),
)


def _row(first, last, leave_type="Privilege Leave", half=None, part=None, **more):
	return frappe._dict(
		name="R-1",
		from_date=first,
		to_date=last,
		leave_type=leave_type,
		half_day=1 if half else 0,
		half_day_date=half,
		custom_half_day_part=part,
		custom_skip_outlook=0,
		**more,
	)


def _payloads(row):
	return [calendar.event_payload(block, CONFIG) for block in calendar.leave_blocks(row, CONFIG)]


class TestEntries(FrappeTestCase):
	def test_vacation_is_one_entry_that_ends_after_the_last_day(self):
		(event,) = _payloads(_row("2027-03-05", "2027-03-09"))
		self.assertEqual((event["subject"], event["showAs"], event["isAllDay"]), ("Urlaub", "oof", True))
		self.assertEqual(event["start"]["dateTime"], "2027-03-05T00:00:00")
		self.assertEqual(event["end"]["dateTime"], "2027-03-10T00:00:00")
		self.assertEqual(event["start"]["timeZone"], event["end"]["timeZone"])

	def test_sick_leave_cannot_be_told_from_other_leave(self):
		sick, other = (
			_payloads(_row("2027-03-05", "2027-03-05", leave_type))[0]
			for leave_type in ("Sick Leave", "Compensatory Off")
		)
		self.assertEqual(sick, other)
		self.assertEqual(sick["subject"], "Abwesend")

	def test_note_and_leave_type_never_leave_the_system(self):
		event = _payloads(_row("2027-03-05", "2027-03-05", "Sick Leave", description="Grippe"))[0]
		self.assertNotIn("Grippe", str(event))
		self.assertNotIn("Sick", str(event))

	def test_half_day_is_an_entry_with_times(self):
		row = _row("2027-03-01", "2027-03-05", half="2027-03-03", part="Afternoon")
		before, half, after = _payloads(row)
		self.assertEqual(before["end"]["dateTime"], "2027-03-03T00:00:00")
		self.assertFalse(half["isAllDay"])
		self.assertEqual(half["start"]["dateTime"], "2027-03-03T12:00:00")
		self.assertEqual(half["end"]["dateTime"], "2027-03-03T17:00:00")
		self.assertEqual(after["start"]["dateTime"], "2027-03-04T00:00:00")

	def test_half_day_at_the_edge_has_no_empty_entry(self):
		row = _row("2027-03-01", "2027-03-02", half="2027-03-02", part="Morning")
		self.assertEqual(len(_payloads(row)), 2)

	def test_unknown_half_does_not_block_the_whole_day(self):
		(event,) = _payloads(_row("2027-03-01", "2027-03-01", half="2027-03-01"))
		self.assertEqual((event["subject"], event["showAs"]), ("Urlaub (halber Tag)", "free"))

	def test_home_office_leaves_out_free_days_and_leave(self):
		days = {date(2027, 3, day): 1.0 for day in (4, 5, 8, 9, 10)}
		row = _row("2027-03-04", "2027-03-10")
		blocks = calendar.home_office_blocks(row, days, {date(2027, 3, 9)}, CONFIG)
		self.assertEqual(
			[(block.first.day, block.last.day) for block in blocks], [(4, 5), (8, 8), (10, 10)]
		)
		event = calendar.event_payload(blocks[0], CONFIG)
		self.assertEqual((event["subject"], event["showAs"]), ("Homeoffice", "workingElsewhere"))

	def test_half_a_day_of_leave_keeps_home_office(self):
		leave = _row("2027-03-01", "2027-03-02", half="2027-03-02", part="Morning")
		self.assertEqual(calendar.full_leave_days([leave]), {date(2027, 3, 1)})

	def test_nothing_from_before_the_start_or_already_over(self):
		blocks = [
			*calendar.leave_blocks(_row("2026-12-28", "2027-01-08"), CONFIG),
			*calendar.leave_blocks(_row("2027-01-04", "2027-01-08"), CONFIG),
		]
		self.assertEqual(
			[str(block.first) for block in sync.due_blocks(blocks, date(2027, 1, 8))], ["2027-01-04"]
		)
		self.assertEqual(sync.due_blocks(blocks, date(2027, 1, 9)), [])


class TestSwitch(FrappeTestCase):
	def test_a_copy_of_the_site_does_not_write(self):
		self.assertTrue(is_enabled({"outlook_enabled": 1, "outlook_site": frappe.local.site}))
		self.assertFalse(is_enabled({"outlook_enabled": 1, "outlook_site": "production.example"}))
		self.assertFalse(is_enabled({"outlook_enabled": 1}))
		self.assertFalse(is_enabled({"outlook_enabled": 0, "outlook_site": frappe.local.site}))

	@patch.object(sync, "is_enabled", return_value=True)
	def test_only_decided_absences_start_a_run(self, _enabled):
		def runs(**doc):
			with patch.object(sync.frappe, "db") as db:
				sync.on_request_change(SimpleNamespace(**{"employee": "E", **doc}))
			return db.after_commit.add.called

		self.assertFalse(runs(doctype="Leave Application", docstatus=0))
		self.assertTrue(runs(doctype="Leave Application", docstatus=1))
		self.assertTrue(runs(doctype="Leave Application", docstatus=2))
		self.assertTrue(runs(doctype="Attendance Request", docstatus=1, reason="Work From Home"))
		self.assertFalse(runs(doctype="Attendance Request", docstatus=1, reason="On Duty"))


def _response(status, body=None, headers=None):
	return SimpleNamespace(status_code=status, json=lambda: body or {}, headers=headers or {})


class TestGraph(FrappeTestCase):
	def _call(self, *answers):
		client = graph.GraphCalendar(CONFIG)
		http = MagicMock(side_effect=list(answers))
		with (
			patch.object(graph, "_http", http),
			patch.object(graph.time, "sleep"),
			patch.object(client, "_token", return_value="t"),
		):
			try:
				return client.create("a@example.com", {"subject": "Urlaub"}, "mark-1"), http
			except graph.GraphError as error:
				return error, http

	def test_creating_carries_the_mark(self):
		event_id, http = self._call(_response(201, {"id": "AAA"}))
		self.assertEqual(event_id, "AAA")
		sent = http.call_args.kwargs["json"]
		self.assertEqual(sent["transactionId"], "mark-1")
		self.assertEqual(sent["singleValueExtendedProperties"][0]["value"], "mark-1")
		self.assertNotIn("attendees", sent)

	def test_creating_is_repeated_only_when_nothing_was_done(self):
		event_id, http = self._call(_response(429, headers={"Retry-After": "1"}), _response(201, {"id": "A"}))
		self.assertEqual((event_id, http.call_count), ("A", 2))
		error, http = self._call(_response(504))
		self.assertEqual((error.status, http.call_count), (504, 1))

	def test_only_a_missing_entry_counts_as_deleted(self):
		client = graph.GraphCalendar(CONFIG)
		gone = _response(404, {"error": {"code": "ErrorItemNotFound"}})
		no_mailbox = _response(404, {"error": {"code": "MailboxNotEnabledForRESTAPI"}})
		with patch.object(client, "_request", return_value=gone):
			self.assertFalse(client.update("a@example.com", "id", {}))
			client.delete("a@example.com", "id")
		with patch.object(client, "_request", return_value=no_mailbox):
			for call in (lambda: client.update("a@example.com", "id", {}), lambda: client.delete("a@example.com", "id")):
				self.assertRaises(graph.GraphError, call)

	def test_errors_hold_no_content_and_no_mailbox(self):
		error, _http = self._call(
			_response(403, {"error": {"code": "ErrorAccessDenied", "message": "a@example.com secret"}})
		)
		self.assertIn("ErrorAccessDenied", str(error))
		self.assertNotIn("example.com", str(error))
		with patch.object(graph.requests, "request", side_effect=requests.ConnectionError("a@example.com")):
			with self.assertRaises(graph.GraphError) as raised:
				graph._http("GET", "https://graph.microsoft.com")
		self.assertNotIn("example.com", str(raised.exception))
		self.assertTrue(raised.exception.unreachable)
