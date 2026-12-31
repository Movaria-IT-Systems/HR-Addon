# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Who may see another employee's hours, punches, overtime and leave details.

The employee themselves, HR (HR Manager, HR User, System Manager), and the
people who approve or lead them: Leave Approver, a Department Approver of
their department, or the user of the employee they report to.

Leave types are health data when they name an illness. Outside HR, only the
employee and their leave approvers see which leave a colleague is on.
"""

import frappe
from frappe import _

HR_ROLES = {"HR Manager", "HR User", "System Manager"}
HR_ADMIN_ROLES = ["HR Manager", "System Manager"]


def is_hr(user=None):
	user = user or frappe.session.user
	return user == "Administrator" or bool(set(frappe.get_roles(user)) & HR_ROLES)


def approved_employees(user=None):
	"""Employees whose leave this user approves: Leave Approver or Department Approver."""
	user = user or frappe.session.user
	names = set(
		frappe.get_all(
			"Employee",
			filters={"leave_approver": user},
			pluck="name",
			ignore_permissions=True,
		)
	)
	departments = frappe.get_all(
		"Department Approver",
		filters={"approver": user, "parentfield": "leave_approvers"},
		pluck="parent",
		ignore_permissions=True,
	)
	if departments:
		names.update(
			frappe.get_all(
				"Employee",
				filters={"department": ["in", departments]},
				pluck="name",
				ignore_permissions=True,
			)
		)
	return names


def supervised_employees(user=None):
	"""Employees whose leave this user approves or who report to this user."""
	user = user or frappe.session.user
	names = approved_employees(user)
	own = frappe.get_all("Employee", filters={"user_id": user}, pluck="name", ignore_permissions=True)
	if own:
		names.update(
			frappe.get_all(
				"Employee",
				filters={"reports_to": ["in", own]},
				pluck="name",
				ignore_permissions=True,
			)
		)
	return names


def leave_detail_scope(user=None):
	"""Employees whose leave type this user may see. None means every employee."""
	user = user or frappe.session.user
	if is_hr(user):
		return None
	names = approved_employees(user)
	names.update(frappe.get_all("Employee", filters={"user_id": user}, pluck="name", ignore_permissions=True))
	return names


def can_see_employee(employee, user=None):
	user = user or frappe.session.user
	if not isinstance(employee, str) or not employee or user in (None, "Guest"):
		return False
	if is_hr(user):
		return True
	if frappe.db.get_value("Employee", employee, "user_id") == user:
		return True
	return employee in supervised_employees(user)


def assert_can_see_employee(employee):
	if not can_see_employee(employee):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
