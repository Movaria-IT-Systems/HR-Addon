# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""A new approver takes over the waiting leave requests, and the former one no longer reads the leave.

The approver changes with the Leave Approver or the department of an employee, and with the leave
approvers of the department. Frappe HR keeps the approver and the share with them on each Leave
Application. Without this the former approver could still open the sick leave of the employee, and
the new one could not.
"""

import frappe

from hr_addon.api.access import approved_employees


def _department_approvers(department):
	if not department:
		return []
	return frappe.get_all(
		"Department Approver",
		filters={"parent": department, "parentfield": "leave_approvers"},
		order_by="idx",
		pluck="approver",
		ignore_permissions=True,
	)


def on_employee_update(doc, method=None):
	before = doc.get_doc_before_save()
	if not before or (before.leave_approver or None, before.department or None) == (
		doc.leave_approver or None,
		doc.department or None,
	):
		return

	# The Leave Approver gets the requests, or else the first approver of the department.
	former = [before.leave_approver] if before.leave_approver else []
	former += _department_approvers(before.department)
	current = [doc.leave_approver] if doc.leave_approver else _department_approvers(doc.department)
	_move_waiting_leave([doc.name], next(iter(former), None), next(iter(current), None))
	_remove_shares([doc.name], former)


def on_department_update(doc, method=None):
	before = doc.get_doc_before_save()
	if not before:
		return
	former = [row.approver for row in before.get("leave_approvers") or []]
	current = [row.approver for row in doc.get("leave_approvers") or []]
	if former == current:
		return

	employees = frappe.get_all(
		"Employee",
		filters={"department": doc.name},
		fields=["name", "leave_approver"],
		ignore_permissions=True,
	)
	_move_waiting_leave(
		[row.name for row in employees if not row.leave_approver],
		next(iter(former), None),
		next(iter(current), None),
	)
	_remove_shares([row.name for row in employees], set(former) - set(current))


def _move_waiting_leave(employees, former, current):
	if former == current or not employees:
		return

	for name in frappe.get_all(
		"Leave Application",
		filters={
			"employee": ["in", employees],
			"docstatus": 0,
			"status": "Open",
			"leave_approver": former or ["is", "not set"],
		},
		pluck="name",
		ignore_permissions=True,
	):
		application = frappe.get_doc("Leave Application", name)
		application.db_set(
			{
				"leave_approver": current,
				"leave_approver_name": frappe.db.get_value("User", current, "full_name") if current else None,
			}
		)
		if current and not frappe.has_permission(doc=application, ptype="submit", user=current):
			frappe.share.add_docshare(
				application.doctype,
				application.name,
				current,
				submit=1,
				flags={"ignore_share_permission": True},
			)


def _remove_shares(employees, users):
	"""Users who still approve an employee, for example through the department, keep the access."""
	for user in set(users):
		lost = set(employees) - set(approved_employees(user))
		if not lost:
			continue
		applications = frappe.get_all(
			"Leave Application",
			filters={"employee": ["in", list(lost)]},
			pluck="name",
			ignore_permissions=True,
		)
		if not applications:
			continue
		for share in frappe.get_all(
			"DocShare",
			filters={
				"share_doctype": "Leave Application",
				"share_name": ["in", applications],
				"user": user,
			},
			pluck="name",
			ignore_permissions=True,
		):
			frappe.delete_doc(
				"DocShare", share, ignore_permissions=True, flags={"ignore_share_permission": True}
			)
