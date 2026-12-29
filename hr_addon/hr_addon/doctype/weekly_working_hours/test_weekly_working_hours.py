# Copyright (c) 2022, phamos.eu and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from erpnext.setup.doctype.employee.test_employee import make_employee
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from hr_addon.hr_addon.doctype.weekly_working_hours.weekly_working_hours import set_from_to_dates

MODULE = "hr_addon.hr_addon.doctype.weekly_working_hours.weekly_working_hours"


class TestWeeklyWorkingHours(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		frappe.flags.in_import = True
		super().setUpClass()
		cls.company = "_Test Company"
		cls.employee = make_employee("weekly_hours@test.local", company=cls.company)
		frappe.flags.in_import = False

	def setUp(self):
		frappe.db.savepoint("each_test")

	def tearDown(self):
		frappe.db.rollback(save_point="each_test")
		frappe.clear_document_cache("Employee", self.employee)

	def _hours(self, valid_from, valid_to):
		doc = frappe.get_doc(
			{
				"doctype": "Weekly Working Hours",
				"employee": self.employee,
				"company": self.company,
				"valid_from": valid_from,
				"valid_to": valid_to,
				"hours": [{"day": "Monday", "hours": 8, "break_minutes": 30}],
			}
		)
		doc.insert()
		doc.submit()
		return doc

	def test_a_day_has_one_record_only(self):
		self._hours("2026-01-01", "2026-12-31")
		for period in (
			("2026-07-01", "2027-06-30"),
			("2025-07-01", "2026-01-01"),
			("2026-03-01", "2026-03-31"),
			("2025-01-01", "2027-12-31"),
		):
			self.assertRaises(frappe.ValidationError, self._hours, *period)
		self._hours("2027-01-01", "2027-12-31")

	def test_yearly_job_extends_the_latest_hours_only(self):
		first = self._hours("2026-01-01", "2026-06-30")
		second = self._hours("2026-07-01", "2026-10-31")
		frappe.db.set_value("Employee", self.employee, "permanent", 1)
		with patch(f"{MODULE}.frappe.db.commit"), patch(f"{MODULE}.nowdate", return_value="2026-12-01"):
			with patch(f"{MODULE}.frappe.db.get_value", return_value=getdate("2026-12-31")):
				set_from_to_dates()
		dates = [frappe.db.get_value("Weekly Working Hours", doc.name, ["valid_from", "valid_to"]) for doc in (first, second)]
		self.assertEqual(
			[tuple(str(day) for day in period) for period in dates],
			[("2026-01-01", "2026-06-30"), ("2026-07-01", "2026-12-31")],
		)

	def test_cancelling_keeps_the_hours_of_another_period_on_the_employee(self):
		first = self._hours("2026-01-01", "2026-12-31")
		second = self._hours("2027-01-01", "2027-12-31")
		second.cancel()
		field = "custom_weekly_working_hours"
		self.assertEqual(frappe.db.get_value("Employee", self.employee, field), first.name)
		first.reload()
		first.cancel()
		self.assertFalse(frappe.db.get_value("Employee", self.employee, field))
