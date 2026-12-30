# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Test helper: one overtime balance over New Year."""

from unittest.mock import patch

from frappe.utils import getdate

from hr_addon.events.overtime_ledger import employee_overtime_balance


def ignore_new_year(test):
	"""For tests with dates around today, so they also pass at the turn of the year.

	The yearly start itself is tested in test_overtime_year.
	"""
	always = getdate("2000-01-01")
	for target, replacement in (
		("hr_addon.events.overtime_ledger.year_start", lambda day: always),
		("hr_addon.hr_addon.report.overtime_ledger.overtime_ledger.year_start", lambda day: always),
		(
			"hr_addon.events.leave_application.overtime_balance_of_year",
			lambda employee, day=None: employee_overtime_balance(employee),
		),
	):
		patcher = patch(target, replacement)
		patcher.start()
		test.addCleanup(patcher.stop)
