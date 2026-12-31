# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

from types import SimpleNamespace
from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from hr_addon.overrides.custom_leave_application import HrAddonLeaveApplication
from hrms.hr.doctype.leave_application.leave_application import AttendanceAlreadyMarkedError


def _application():
	# Skip Document.__init__. Loading Leave Application meta fails in this site's test runner.
	doc = HrAddonLeaveApplication.__new__(HrAddonLeaveApplication)
	doc.employee = "HR-EMP-00001"
	doc.leave_type = "Privilege Leave"
	doc.from_date = "2026-09-28"
	doc.to_date = "2026-09-29"
	doc.status = "Open"
	return doc


MODULE = "hr_addon.overrides.custom_leave_application"


class TestLeaveAttendanceConflict(FrappeTestCase):
	"""Which home office stops a leave request. 28 September 2026 is a Monday."""

	def _validate(self, planned=None, by_hand=(), charges=True, **values):
		doc = _application()
		doc.name = "LA-TEST"
		doc.employee_name = "Test Employee"
		doc.docstatus = 0
		doc.half_day = 0
		doc.half_day_date = None
		for field, value in values.items():
			setattr(doc, field, value)
		planned = {getdate(day): part for day, part in (planned or {}).items()}
		# formatdate reads the language through the mocked get_all.
		with (
			patch.object(HrAddonLeaveApplication, "_date_charges_leave", return_value=charges),
			patch(f"{MODULE}.planned_home_office", return_value=planned) as asked,
			patch(f"{MODULE}.approved_leave", return_value={}),
			patch(f"{MODULE}.waiting_vacation", return_value={}),
			patch(f"{MODULE}.frappe.get_all", return_value=list(by_hand)),
			patch(f"{MODULE}.dates_text", new=str),
		):
			doc.validate_attendance()
		return asked

	def test_worked_days_do_not_block_leave(self):
		self._validate()

	def test_home_office_blocks_leave(self):
		self.assertRaises(AttendanceAlreadyMarkedError, self._validate, {"2026-09-28": 1.0})

	def test_home_office_marked_by_hand_blocks_leave(self):
		self.assertRaises(AttendanceAlreadyMarkedError, self._validate, by_hand=["2026-09-28"])

	def test_home_office_on_a_free_day_does_not_block_leave(self):
		self._validate({"2026-09-28": 1.0}, charges=False)

	def test_two_halves_fit_on_one_day(self):
		half = {"half_day": 1, "half_day_date": "2026-09-28"}
		self._validate({"2026-09-28": 0.5}, **half)
		self.assertRaises(AttendanceAlreadyMarkedError, self._validate, {"2026-09-28": 1.0}, **half)
		self.assertRaises(AttendanceAlreadyMarkedError, self._validate, {"2026-09-29": 0.5}, **half)

	def test_sickness_on_a_home_office_day_is_not_blocked(self):
		self._validate({"2026-09-28": 1.0}, leave_type="Sick Leave")

	def test_a_request_can_always_be_rejected(self):
		self._validate({"2026-09-28": 1.0}, status="Rejected")

	def test_waiting_home_office_counts_only_while_the_leave_waits_too(self):
		self.assertEqual(self._validate().call_args.kwargs, {"waiting": True})
		self.assertEqual(self._validate(docstatus=1).call_args.kwargs, {})


class TestLeaveApprovalKeepsWorkedFreeDay(FrappeTestCase):
	@patch.object(HrAddonLeaveApplication, "create_or_update_attendance")
	@patch("hr_addon.overrides.custom_leave_application.frappe.delete_doc")
	@patch("hr_addon.overrides.custom_leave_application.frappe.get_doc")
	@patch("hr_addon.overrides.custom_leave_application.frappe.db.exists", return_value="ATT-1")
	@patch("hr_addon.overrides.custom_leave_application.is_zero_hour_day", return_value=True)
	@patch("hr_addon.overrides.custom_leave_application.get_holiday_dates_for_employee", return_value=[])
	@patch("hr_addon.overrides.custom_leave_application.frappe.db.get_value", return_value=0)
	def test_approving_leave_keeps_present_attendance_on_a_free_day(
		self, _include, _holidays, _zero, _exists, mock_get_doc, mock_delete, mock_mark
	):
		attendance = SimpleNamespace(status="Present", docstatus=1, cancel=lambda: None)
		mock_get_doc.return_value = attendance
		doc = _application()
		doc.status = "Approved"
		doc.from_date = "2026-09-26"
		doc.to_date = "2026-09-26"
		doc.update_attendance()
		mock_get_doc.assert_called_once()
		mock_delete.assert_not_called()
		mock_mark.assert_not_called()
