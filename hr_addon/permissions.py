# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Employee records, leave and attendance stay with the employee, HR and the leave approver.

The roles Employee and Leave Approver open these doctypes for every record. In standard ERPNext
only a User Permission per employee narrows that, and a user without one reads everybody's birth
date and sick leave. These hooks narrow it for everyone. They can only take rights away: what
somebody may do with the records left to them still comes from their roles.
"""

import frappe

from hr_addon.api.access import leave_detail_scope


def employee_query(user=None, doctype=None):
	return _query("Employee", "name", user)


def employee_document_query(user=None, doctype=None):
	return _query(doctype, "employee", user)


def _query(doctype, fieldname, user):
	scope = leave_detail_scope(user)
	if scope is None:
		return ""
	if not scope:
		return "1=0"
	names = ", ".join(frappe.db.escape(name) for name in sorted(scope))
	return f"`tab{doctype}`.`{fieldname}` in ({names})"


def has_employee_permission(doc, ptype=None, user=None, debug=False):
	scope = leave_detail_scope(user)
	return scope is None or doc.is_new() or doc.name in scope


def has_employee_document_permission(doc, ptype=None, user=None, debug=False):
	scope = leave_detail_scope(user)
	if scope is None:
		return True
	employees = {doc.get("employee")}
	if not doc.is_new():
		# The document may carry unsaved values: another employee in it must not open the stored one.
		employees.add(frappe.db.get_value(doc.doctype, doc.name, "employee"))
	# A new form has no employee yet. The field is mandatory, so it cannot be saved like that.
	employees.discard(None)
	employees.discard("")
	return employees <= scope
