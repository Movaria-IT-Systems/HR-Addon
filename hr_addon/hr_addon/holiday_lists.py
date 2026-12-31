# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Which holiday list counts for an employee on a day.

Up to HRMS 15 that is the field Employee.holiday_list. HRMS 16 assigns holiday
lists for a period with Holiday List Assignment, to an employee or to a whole
company, and no longer keeps the field current. ERPNext 16 asks the app that
assigns them through the hook `employee_holiday_list`. This module asks the
same way, so workdays, target hours and the employee app follow the list that
leave and payroll use.
"""

import frappe
from frappe.utils import getdate


def holiday_list_on(employee, day=None):
	"""Name of the holiday list of `employee` on `day` (today when empty), or None."""
	resolvers = frappe.get_hooks("employee_holiday_list")
	if resolvers:
		# raise_exception=False: an employee without a list has no holidays, as before.
		return frappe.get_attr(resolvers[-1])(employee, False, getdate(day))
	return frappe.get_cached_value("Employee", employee, "holiday_list")


def holiday_lists_on(employees, day=None):
	"""{employee: holiday list or None} for several employees on one day."""
	employees = list(employees)
	if not employees:
		return {}
	if frappe.get_hooks("employee_holiday_list"):
		return {employee: holiday_list_on(employee, day) for employee in employees}
	rows = frappe.get_all(
		"Employee",
		filters={"name": ["in", employees]},
		fields=["name", "holiday_list"],
		ignore_permissions=True,
	)
	return {row.name: row.holiday_list for row in rows}
