# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Employee records and HR documents stay with the employee, HR and the people who approve them.

The role Employee opens these doctypes for every record. In standard ERPNext only a User Permission
per employee narrows that, and a user without one reads everybody's birth date, sick leave and
salary. These hooks narrow it for everyone. They can only take rights away: what somebody may do
with the records left to them still comes from their roles.
"""

import frappe

from hr_addon.api.access import HR_ROLES, approved_employees, is_hr, supervised_employees


def _own(user):
	return set(frappe.get_all("Employee", filters={"user_id": user}, pluck="name", ignore_permissions=True))


def _approvers(employee_field, department_table):
	"""Employees who name the user as this kind of approver, on their record or through the department."""

	def employees(user):
		names = set(
			frappe.get_all("Employee", filters={employee_field: user}, pluck="name", ignore_permissions=True)
		)
		departments = frappe.get_all(
			"Department Approver",
			filters={"approver": user, "parentfield": department_table},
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

	return employees


def _nobody(user):
	return set()


_expense_approver = _approvers("expense_approver", "expense_approvers")
_shift_approver = _approvers("shift_request_approver", "shift_request_approver")

# Who sees a document besides the employee and HR. An approver named only on the document itself gets
# it shared by HRMS, and a share is not touched here.
DOCUMENTS = {
	# The leave approver
	"Leave Application": approved_employees,
	"Attendance Request": approved_employees,
	"Attendance": approved_employees,
	"Compensatory Leave Request": approved_employees,
	"Overtime Slip": approved_employees,
	# The leave approver and the person the employee reports to
	"Employee Checkin": supervised_employees,
	"Goal": supervised_employees,
	"Appraisal": supervised_employees,
	"Employee Performance Feedback": supervised_employees,
	# The expense approver
	"Expense Claim": _expense_approver,
	"Employee Advance": _expense_approver,
	# The shift approver
	"Shift Request": _shift_approver,
	"Shift Assignment": _shift_approver,
	"Shift Schedule Assignment": _shift_approver,
	# Nobody else
	"Salary Slip": _nobody,
	"Salary Structure Assignment": _nobody,
	"Salary Withholding": _nobody,
	"Payroll Correction": _nobody,
	"Employee Incentive": _nobody,
	"Employee Other Income": _nobody,
	"Employee Benefit Application": _nobody,
	"Employee Benefit Claim": _nobody,
	"Employee Benefit Ledger": _nobody,
	"Employee Tax Exemption Declaration": _nobody,
	"Employee Tax Exemption Proof Submission": _nobody,
	"Retention Bonus": _nobody,
	"Leave Encashment": _nobody,
	"Bank Details Change Request": _nobody,
	"Employee Promotion": _nobody,
	"Employee Transfer": _nobody,
	"Employee Grievance": _nobody,
	"Employee Referral": _nobody,
	"Travel Request": _nobody,
	"Asset Request": _nobody,
	"Training Feedback": _nobody,
}

# The field that names the employee, where it is not "employee".
EMPLOYEE_FIELD = {"Employee Grievance": "raised_by", "Employee Referral": "referrer"}

# A second employee who works on the document: the reviewer writes the feedback about a colleague.
AUTHOR_FIELD = {"Employee Performance Feedback": "reviewer"}

# Others may look, only the employee and HR may change.
READ_ONLY_FOR_OTHERS = {"Employee Checkin"}
READING = {None, "read", "select", "report", "export", "print", "email"}

# These HRMS reports read the tables directly, past the rules below, and show everybody's clock times
# and claims. HRMS opens them to Employee and Expense Approver.
HR_ONLY_REPORTS = ("Shift Attendance", "Unpaid Expense Claim")


def restrict_reports():
	"""After every migrate, because an HRMS update can write the roles of its reports again."""
	for report in HR_ONLY_REPORTS:
		if not frappe.db.exists("Report", report):
			continue
		# A report with a Custom Role follows only that one.
		custom = frappe.db.get_value("Custom Role", {"report": report})
		parent = {
			"parent": custom or report,
			"parenttype": "Custom Role" if custom else "Report",
			"parentfield": "roles",
		}
		frappe.db.delete("Has Role", {**parent, "role": ("not in", HR_ROLES)})
		# A report without any role would be open to everybody.
		if not frappe.db.exists("Has Role", {**parent, "role": "HR Manager"}):
			frappe.get_doc({"doctype": "Has Role", **parent, "role": "HR Manager"}).db_insert()
		frappe.clear_document_cache(parent["parenttype"], parent["parent"])


def employee_query(user=None, doctype=None):
	user = user or frappe.session.user
	if is_hr(user):
		return ""
	return _in("Employee", "name", _own(user) | approved_employees(user))


def employee_document_query(user=None, doctype=None):
	user = user or frappe.session.user
	if is_hr(user):
		return ""
	own = _own(user)
	condition = _in(doctype, EMPLOYEE_FIELD.get(doctype, "employee"), own | DOCUMENTS[doctype](user))
	if author := AUTHOR_FIELD.get(doctype):
		condition = f"({condition} or {_in(doctype, author, own)})"
	return condition


def _in(doctype, fieldname, employees):
	if not employees:
		return "1=0"
	names = ", ".join(frappe.db.escape(name) for name in sorted(employees))
	return f"`tab{doctype}`.`{fieldname}` in ({names})"


def has_employee_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	return is_hr(user) or doc.is_new() or doc.name in _own(user) | approved_employees(user)


def has_employee_document_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if is_hr(user):
		return True
	own = _own(user)
	allowed = set(own)
	if ptype in READING or doc.doctype not in READ_ONLY_FOR_OTHERS:
		allowed |= DOCUMENTS[doc.doctype](user)

	field = EMPLOYEE_FIELD.get(doc.doctype, "employee")
	author = AUTHOR_FIELD.get(doc.doctype)

	def is_allowed(values):
		return values.get(field) in allowed or bool(author and values.get(author) in own)

	# A new form has no employee yet. The field is mandatory, so it cannot be saved like that.
	if doc.get(field) and not is_allowed(doc):
		return False
	if doc.is_new():
		return True
	# The document may carry unsaved values: another employee in it must not open the stored one.
	stored = frappe.db.get_value(doc.doctype, doc.name, [field, author or field], as_dict=True)
	return not stored or is_allowed(stored)
