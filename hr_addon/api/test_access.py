# Copyright (c) 2026, phamos.eu and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from erpnext.setup.doctype.employee.test_employee import make_employee
from frappe.tests.utils import FrappeTestCase

from hr_addon.api.access import can_see_employee, leave_detail_scope
from hr_addon.events.overtime_ledger import get_employee_overtime_balance, get_overtime_ledger_entries
from hr_addon.hr_addon.doctype.workday.workday import get_employee_log_for_workday

BOSS = "access_boss@test.local"
WORKER = "access_worker@test.local"
COLLEAGUE = "access_colleague@test.local"


class TestEmployeeAccess(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		frappe.flags.in_import = True
		super().setUpClass()
		cls.boss = make_employee(BOSS, company="_Test Company")
		cls.worker = make_employee(WORKER, company="_Test Company")
		frappe.db.set_value("Employee", cls.worker, {"leave_approver": BOSS, "reports_to": None})
		cls.colleague = make_employee(COLLEAGUE, company="_Test Company")
		frappe.db.set_value("Employee", cls.colleague, {"leave_approver": None, "reports_to": cls.boss})
		frappe.flags.in_import = False

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_guest_and_filter_objects_see_nothing(self):
		self.assertFalse(can_see_employee(self.worker, "Guest"))
		self.assertFalse(can_see_employee(["like", "%"], "Administrator"))

	@patch("hr_addon.api.access.is_hr", return_value=False)
	def test_own_approver_and_manager(self, _hr):
		self.assertTrue(can_see_employee(self.worker, WORKER))
		self.assertTrue(can_see_employee(self.worker, BOSS))
		self.assertTrue(can_see_employee(self.colleague, BOSS))
		self.assertFalse(can_see_employee(self.worker, COLLEAGUE))

	@patch("hr_addon.api.access.is_hr", return_value=False)
	def test_leave_type_only_for_leave_approver(self, _hr):
		scope = leave_detail_scope(BOSS)
		self.assertIn(self.worker, scope)
		# Reports To alone does not show which leave a person is on.
		self.assertNotIn(self.colleague, scope)
		self.assertEqual(leave_detail_scope(COLLEAGUE), {self.colleague})

	@patch("hr_addon.api.access.is_hr", return_value=False)
	def test_colleague_cannot_read_overtime_or_punches(self, _hr):
		frappe.set_user(COLLEAGUE)
		with self.assertRaises(frappe.PermissionError):
			get_employee_overtime_balance(self.worker)
		with self.assertRaises(frappe.PermissionError):
			get_overtime_ledger_entries(self.worker)
		with self.assertRaises(frappe.PermissionError):
			get_employee_log_for_workday(self.worker, "2026-12-01")

	@patch("hr_addon.api.access.is_hr", return_value=False)
	def test_employee_reads_own_balance(self, _hr):
		frappe.set_user(WORKER)
		self.assertEqual(get_employee_overtime_balance(self.worker)["employee"], self.worker)
