# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Every calendar year starts with an overtime balance of 0."""

import uuid

import frappe
from erpnext.setup.doctype.employee.test_employee import make_employee
from frappe.tests.utils import FrappeTestCase

from hr_addon.events.overtime_ledger import (
	get_employee_overtime_balance,
	overtime_balance_of_year,
	overtime_per_year,
)
from hr_addon.hr_addon.doctype.overtime_ledger_entry.overtime_ledger_entry import make_ole_entry
from hr_addon.hr_addon.report.overtime_ledger.overtime_ledger import execute as overtime_report


class TestOvertimeYear(FrappeTestCase):
	def setUp(self):
		frappe.db.set_single_value(
			"HR Addon Settings", {"overtime_frozen": "2024-12-31", "enable_overtime_ledger_feature": 1}
		)

	def tearDown(self):
		frappe.db.rollback()

	def _attendance(self, employee, day):
		return (
			frappe.get_doc(
				{
					"doctype": "Attendance",
					"employee": employee,
					"attendance_date": day,
					"status": "Present",
					"company": "_Test Company",
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def _entry(self, employee, day, hours, time="17:00:00"):
		return make_ole_entry(
			{
				"employee": employee,
				"company": "_Test Company",
				"posting_date": day,
				"posting_time": time,
				"hour_variance": hours,
				"voucher_type": "Attendance",
				"voucher_no": self._attendance(employee, day),
			}
		)

	def test_every_year_starts_with_a_balance_of_zero(self):
		"""The hours of the old year stay in the old year, also after a rebuild and a late entry."""
		employee = make_employee(f"ole_year_{uuid.uuid4().hex[:10]}@test.local", company="_Test Company")
		self._entry(employee, "2025-12-30", 3)
		last = self._entry(employee, "2025-12-31", 2, "23:59:59")
		first = self._entry(employee, "2026-01-01", 1, "00:00:00")
		second = self._entry(employee, "2026-01-02", -4)
		self.assertEqual((last.balance_after, first.balance_before, first.balance_after), (5, 0, 1))

		# Forgotten in December, entered in January.
		self._entry(employee, "2025-12-29", 10)
		frappe.db.commit()

		balances = [
			frappe.db.get_value("Overtime Ledger Entry", row.name, ["balance_before", "balance_after"])
			for row in (last, first, second)
		]
		self.assertEqual(balances, [(13, 15), (0, 1), (1, -3)])
		self.assertEqual(get_employee_overtime_balance(employee, "2025-12-31")["balance"], 15)
		self.assertEqual(get_employee_overtime_balance(employee, "2026-01-02")["balance"], -3)
		self.assertEqual(overtime_balance_of_year(employee, "2025-06-01")["balance"], 15)
		self.assertEqual(overtime_per_year(employee, 2026), {2025: 15})
		self.assertEqual(overtime_per_year(employee, 2027), {2025: 15, 2026: -3})

		# The report adds the year-end back: 10 on 29 December, 15 at the end, -3 in the new year.
		filters = {"from_date": "2025-12-29", "to_date": "2026-01-02", "range_delta": 1}
		rows = overtime_report({**filters, "company": "_Test Company", "employee": [employee]})[1]
		self.assertEqual([row["balance_after"] for row in rows], [10, -3])
		self.assertEqual(rows[1]["delta"], 2)

		# The first entry in the range is in the new year. The opening row still shows the old year.
		filters = {"from_date": "2025-12-31", "to_date": "2026-01-02", "company": "_Test Company"}
		frappe.db.set_value("Overtime Ledger Entry", last.name, "posting_datetime", "2025-12-30 18:00:00")
		rows = overtime_report({**filters, "employee": [employee]})[1]
		self.assertEqual((rows[0]["voucher_type"], rows[0]["balance_after"]), ("Opening", 15))
		self.assertEqual([row["balance_after"] for row in rows[1:]], [1, -3])
