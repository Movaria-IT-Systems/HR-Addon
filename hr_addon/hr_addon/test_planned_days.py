# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Home office and leave on the same working day, with real documents. 1 March 2027 is a Monday."""

from unittest.mock import patch

import frappe
from erpnext.setup.doctype.employee.test_employee import make_employee
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate
from hrms.hr.doctype.leave_application.leave_application import AttendanceAlreadyMarkedError

from hr_addon.api.employee_app import _days_for_range
from hr_addon.events.leave_application import validate_leave_application
from hr_addon.hr_addon.doctype.workday.workday import (
	approved_leave_on,
	get_submitted_leave_application,
)
from hr_addon.hr_addon.planned_days import approved_leave, planned_home_office, waiting_vacation

MONDAY = "2027-03-01"
SATURDAY = "2027-03-06"
BOSS = "planned_boss@test.local"
NEW_BOSS = "planned_new_boss@test.local"


class TestPlannedDays(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		frappe.flags.in_import = True
		super().setUpClass()
		cls.employee = make_employee("planned_days@test.local", company="_Test Company")
		for user in (BOSS, NEW_BOSS):
			make_employee(user, company="_Test Company")
		frappe.db.set_value("Employee", cls.employee, "leave_approver", BOSS)
		frappe.flags.in_import = False
		frappe.db.set_single_value("HR Settings", "send_leave_notification", 0)
		cls.vacation = cls._leave_type("_Test Planned Vacation")
		cls.sickness = cls._leave_type("_Test Planned Sick Leave")
		cls.other = cls._leave_type("_Test Planned Special Vacation")

	def setUp(self):
		frappe.db.savepoint("each_test")

	def tearDown(self):
		frappe.db.rollback(save_point="each_test")
		frappe.clear_document_cache("Employee", self.employee)
		# Saving an Employee gives the approver a role, which stays in the cache after the rollback.
		for user in (BOSS, NEW_BOSS):
			frappe.clear_cache(user=user)

	@staticmethod
	def _leave_type(name):
		if not frappe.db.exists("Leave Type", name):
			frappe.get_doc({"doctype": "Leave Type", "leave_type_name": name, "allow_negative": 1}).insert()
		return name

	def _home(self, from_date=MONDAY, to_date=None, half=False, submit=False):
		doc = frappe.get_doc(
			{
				"doctype": "Attendance Request",
				"employee": self.employee,
				"company": "_Test Company",
				"from_date": from_date,
				"to_date": to_date or from_date,
				"half_day": int(half),
				"half_day_date": from_date if half else None,
				"reason": "Work From Home",
			}
		).insert()
		if submit:
			doc.submit()
		return doc

	def _leave(self, leave_type=None, half=False, submit=False, status="Approved"):
		doc = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.employee,
				"company": "_Test Company",
				"leave_type": leave_type or self.vacation,
				"from_date": MONDAY,
				"to_date": MONDAY,
				"half_day": int(half),
				"half_day_date": MONDAY if half else None,
				"leave_approver": BOSS,
				"status": "Open",
			}
		).insert()
		if submit:
			doc.status = status
			doc.submit()
		return doc

	def _attendance(self):
		return frappe.get_all(
			"Attendance",
			filters={"employee": self.employee, "attendance_date": MONDAY, "docstatus": 1},
			fields=["status", "leave_application", "attendance_request"],
		)

	def test_home_office_needs_a_working_day(self):
		self.assertRaises(frappe.ValidationError, self._home, SATURDAY)

	def test_home_office_marks_working_days_only(self):
		request = self._home("2027-03-05", "2027-03-08", submit=True)
		days = frappe.get_all("Attendance", {"attendance_request": request.name}, pluck="attendance_date")
		self.assertEqual(sorted(days), [getdate("2027-03-05"), getdate("2027-03-08")])

	def test_waiting_requests_block_each_other(self):
		self._home()
		self.assertRaises(AttendanceAlreadyMarkedError, self._leave)

	def test_waiting_sickness_does_not_block_home_office(self):
		self._leave(self.sickness)
		self.assertEqual(waiting_vacation(self.employee, MONDAY, MONDAY), {})
		self._home().delete()

	def test_waiting_vacation_blocks_home_office(self):
		self._leave()
		self.assertRaises(frappe.ValidationError, self._home)

	def test_sickness_replaces_approved_home_office(self):
		self._home(submit=True)
		sick = self._leave(self.sickness, submit=True)
		self.assertEqual([row.leave_application for row in self._attendance()], [sick.name])

	def test_two_halves_in_either_order(self):
		for first, second in ((self._home, self._leave), (self._leave, self._home)):
			with self.subTest(first=first.__name__):
				frappe.db.savepoint("halves")
				first(half=True, submit=True)
				second(half=True, submit=True)
				self.assertEqual([row.status for row in self._attendance()], ["Half Day"])
				monday = {getdate(MONDAY): 0.5}
				self.assertEqual(planned_home_office(self.employee, MONDAY, MONDAY), monday)
				self.assertEqual(approved_leave(self.employee, MONDAY, MONDAY), monday)
				frappe.db.rollback(save_point="halves")

	def test_cancelling_one_half_keeps_the_other(self):
		home = self._home(half=True, submit=True)
		leave = self._leave(half=True, submit=True)
		home.reload()
		home.cancel()
		self.assertEqual([row.leave_application for row in self._attendance()], [leave.name])

	def test_a_day_has_two_halves_only(self):
		self._home(half=True, submit=True)
		self._leave(half=True, submit=True)
		self.assertRaises(AttendanceAlreadyMarkedError, self._leave, self.other, half=True)

	def test_rejected_leave_does_not_count(self):
		self._leave(submit=True, status="Rejected")
		self.assertEqual(approved_leave_on(self.employee, MONDAY), [])
		self.assertIsNone(get_submitted_leave_application(self.employee, MONDAY))
		self._home(submit=True)

	def test_a_leave_can_be_rejected_without_overtime_left(self):
		frappe.db.set_value("Leave Type", self.other, "custom_is_deducted_from_overtime_ledger", 1)
		with patch("hr_addon.events.leave_application.is_overtime_ledger_enabled", return_value=True):
			doc = frappe._dict(leave_type=self.other, employee=self.employee, from_date=MONDAY, total_leave_days=1)
			with patch("hr_addon.events.leave_application.employee_overtime_balance", return_value={}) as balance:
				validate_leave_application(frappe._dict(doc, status="Rejected"))
				balance.assert_not_called()

	def test_two_half_leaves_show_as_a_full_day(self):
		for leave_type, status in ((self.vacation, "Half Day"), (self.sickness, "On Leave")):
			self._leave(leave_type, half=True, submit=True)
			day = _days_for_range(self.employee, getdate(MONDAY), getdate(MONDAY))[0]
			self.assertEqual(day["status"], status)

	def test_new_approver_of_the_department_takes_over(self):
		department = frappe.get_doc(
			{
				"doctype": "Department",
				"department_name": "_Test Planned Days",
				"company": "_Test Company",
				"leave_approvers": [{"approver": BOSS}],
			}
		).insert()
		frappe.db.set_value("Employee", self.employee, {"leave_approver": None, "department": department.name})
		sick = self._leave(self.sickness, submit=True)
		waiting = self._leave_on("2027-03-02")
		for name in (sick.name, waiting.name):
			frappe.share.add_docshare(
				"Leave Application", name, BOSS, submit=1, flags={"ignore_share_permission": True}
			)

		department.reload()
		department.leave_approvers[0].approver = NEW_BOSS
		department.save()
		self.assertEqual(frappe.db.get_value("Leave Application", waiting.name, "leave_approver"), NEW_BOSS)
		self.assertFalse(
			frappe.get_all("DocShare", {"share_name": ["in", [sick.name, waiting.name]], "user": BOSS})
		)

	def _leave_on(self, day):
		return frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.employee,
				"company": "_Test Company",
				"leave_type": self.vacation,
				"from_date": day,
				"to_date": day,
				"leave_approver": BOSS,
				"status": "Open",
			}
		).insert()

	def test_new_leave_approver_takes_over(self):
		sick = self._leave(self.sickness, submit=True)
		waiting = self._leave_on("2027-03-02")
		shared = {"share_doctype": "Leave Application", "share_name": ["in", [sick.name, waiting.name]]}
		self.assertTrue(frappe.get_all("DocShare", {**shared, "user": BOSS}))

		employee = frappe.get_doc("Employee", self.employee)
		employee.leave_approver = NEW_BOSS
		employee.save()
		self.assertEqual(frappe.db.get_value("Leave Application", waiting.name, "leave_approver"), NEW_BOSS)
		self.assertFalse(frappe.get_all("DocShare", {**shared, "user": BOSS}))
		waiting.reload()
		# Through the role Leave Approver or, where a user permission limits it, through a share.
		self.assertTrue(frappe.has_permission(doc=waiting, ptype="submit", user=NEW_BOSS))
