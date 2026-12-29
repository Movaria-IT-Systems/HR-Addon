# Copyright (c) 2026, phamos.eu and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from hr_addon.permissions import (
	DOCUMENTS,
	EMPLOYEE_FIELD,
	HR_ONLY_REPORTS,
	employee_document_query,
	employee_query,
	has_employee_document_permission,
	has_employee_permission,
	restrict_reports,
)

BOSS = "privacy_boss@test.local"
WORKER = "privacy_worker@test.local"
COLLEAGUE = "privacy_colleague@test.local"
HR = "privacy_hr@test.local"
EXPENSES = "privacy_expenses@test.local"
SHIFTS = "privacy_shifts@test.local"

# The people besides the employee and HR who see a document of WORKER and of COLLEAGUE.
# BOSS approves the leave of WORKER, and COLLEAGUE reports to BOSS.
LEAVE_APPROVER = {WORKER: BOSS}
LEAD = {WORKER: BOSS, COLLEAGUE: BOSS}
EXPENSE_APPROVER = {WORKER: EXPENSES}
SHIFT_APPROVER = {WORKER: SHIFTS}
OTHERS = {
	"Leave Application": LEAVE_APPROVER,
	"Attendance Request": LEAVE_APPROVER,
	"Attendance": LEAVE_APPROVER,
	"Compensatory Leave Request": LEAVE_APPROVER,
	"Overtime Slip": LEAVE_APPROVER,
	"Employee Checkin": LEAD,
	"Goal": LEAD,
	"Appraisal": LEAD,
	"Employee Performance Feedback": LEAD,
	"Expense Claim": EXPENSE_APPROVER,
	"Employee Advance": EXPENSE_APPROVER,
	"Shift Request": SHIFT_APPROVER,
	"Shift Assignment": SHIFT_APPROVER,
	"Shift Schedule Assignment": SHIFT_APPROVER,
}


class TestEmployeeDataProtection(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		frappe.flags.in_import = True
		super().setUpClass()
		cls.employees = {}
		for user, role in (
			(BOSS, "Leave Approver"),
			(WORKER, None),
			(COLLEAGUE, None),
			(HR, "HR User"),
			(EXPENSES, "Expense Approver"),
			(SHIFTS, None),
		):
			cls.user(user, "Employee", role)
			if user in (BOSS, WORKER, COLLEAGUE):
				cls.employees[user] = cls.insert("Employee", user, user_id=user, status="Active")
		frappe.db.set_value(
			"Employee",
			cls.employees[WORKER],
			{"leave_approver": BOSS, "expense_approver": EXPENSES, "shift_request_approver": SHIFTS},
		)
		frappe.db.set_value("Employee", cls.employees[COLLEAGUE], "reports_to", cls.employees[BOSS])
		cls.documents = {
			(doctype, user): cls.insert(
				doctype, user, **{EMPLOYEE_FIELD.get(doctype, "employee"): cls.employees[user]}
			)
			for doctype in DOCUMENTS
			for user in (BOSS, WORKER, COLLEAGUE)
		}
		frappe.flags.in_import = False

	@staticmethod
	def user(name, *roles):
		if not frappe.db.exists("User", name):
			frappe.get_doc(
				{"doctype": "User", "email": name, "first_name": name, "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		for role in filter(None, roles):
			# Written directly: ERPNext takes the role Employee from a user without an employee.
			if not frappe.db.exists("Has Role", {"parent": name, "role": role}):
				frappe.get_doc(
					{
						"doctype": "Has Role",
						"parenttype": "User",
						"parentfield": "roles",
						"parent": name,
						"role": role,
					}
				).db_insert()
		frappe.clear_cache(user=name)

	@staticmethod
	def insert(doctype, key, **values):
		"""Only the columns the rules look at, so the test needs no company, leave type or shift."""
		doc = frappe.get_doc({"doctype": doctype, **values})
		doc.name = f"PRIVACY-{doctype}-{key}"
		doc.db_insert()
		return doc.name

	def tearDown(self):
		frappe.set_user("Administrator")

	def seen(self, user, doctype):
		"""The test people whose records the user finds in a list; the same must hold for opening one."""
		frappe.set_user(user)
		names = {
			person: self.employees[person] if doctype == "Employee" else self.documents[doctype, person]
			for person in self.employees
		}
		if not frappe.has_permission(doctype, "read"):
			# The role right differs per site. Without it, only the rule itself can be asked.
			return self.allowed_by_hook(user, doctype)
		listed = set(frappe.get_list(doctype, filters={"name": ["in", list(names.values())]}, pluck="name"))
		opened = {name for name in names.values() if frappe.has_permission(doctype, "read", name)}
		self.assertEqual(listed, opened, f"{doctype} {user}")
		return {person for person, name in names.items() if name in listed}

	def test_who_sees_whose_employee_record(self):
		self.assertEqual(self.seen(WORKER, "Employee"), {WORKER})
		# Leading somebody (Reports To) does not open their data, approving their leave does.
		self.assertEqual(self.seen(BOSS, "Employee"), {BOSS, WORKER})
		self.assertEqual(self.seen(HR, "Employee"), {BOSS, WORKER, COLLEAGUE})

	def test_who_sees_whose_documents(self):
		for doctype in DOCUMENTS:
			others = OTHERS.get(doctype, {})
			for user in (BOSS, WORKER, COLLEAGUE, EXPENSES, SHIFTS):
				with self.subTest(doctype=doctype, user=user):
					expected = {person for person, other in others.items() if other == user}
					self.assertEqual(self.seen(user, doctype), expected | ({user} & set(self.employees)))
			with self.subTest(doctype=doctype, user=HR):
				self.assertEqual(employee_document_query(HR, doctype), "")
				self.assertEqual(self.allowed_by_hook(HR, doctype), {BOSS, WORKER, COLLEAGUE})

	def allowed_by_hook(self, user, doctype):
		"""The rule alone, without the role right the user may lack on this document."""
		docs = {person: frappe.get_doc(doctype, self.documents[doctype, person]) for person in self.employees}
		return {person for person, doc in docs.items() if has_employee_document_permission(doc, "read", user)}

	def test_every_document_open_to_employees_is_covered(self):
		"""An HRMS update may add a document that the role Employee opens for everybody."""
		known = {*DOCUMENTS, "Leave Ledger Entry"}  # its rule covers only rows the user created
		for doctype in frappe.get_all(
			"DocType", {"module": ("in", ["HR", "Payroll", "HR Addon"]), "istable": 0, "issingle": 0}, pluck="name"
		):
			meta = frappe.get_meta(doctype)
			roles = {rule.role for rule in meta.permissions if rule.read and not rule.permlevel}
			if meta.has_field("employee") and roles & {"All", "Desk User", "Employee", "Employee Self Service"}:
				self.assertIn(doctype, known)

	def test_reports_past_the_rules_are_for_hr(self):
		for name in HR_ONLY_REPORTS:
			report = frappe.get_doc("Report", name)
			report.append("roles", {"role": "Employee"}).db_insert()
			restrict_reports()
			for user, expected in ((WORKER, False), (EXPENSES, False), (HR, True)):
				frappe.set_user(user)
				self.assertEqual(bool(frappe.get_doc("Report", name).is_permitted()), expected, f"{name} {user}")
			frappe.set_user("Administrator")

	def test_a_lead_reads_punches_but_does_not_change_them(self):
		frappe.set_user(BOSS)
		doc = frappe.get_doc("Employee Checkin", self.documents["Employee Checkin", WORKER])
		self.assertTrue(doc.has_permission("read"))
		self.assertFalse(doc.has_permission("write"))
		self.assertFalse(doc.has_permission("delete"))
		own = frappe.get_doc("Employee Checkin", self.documents["Employee Checkin", BOSS])
		self.assertTrue(own.has_permission("write"))

	def test_the_reviewer_reads_the_feedback_about_a_colleague(self):
		doctype = "Employee Performance Feedback"
		name = self.insert(
			doctype, "review", employee=self.employees[WORKER], reviewer=self.employees[COLLEAGUE]
		)
		for user, expected in ((COLLEAGUE, True), (WORKER, True), (EXPENSES, False)):
			frappe.set_user(user)
			self.assertEqual(bool(frappe.get_list(doctype, {"name": name})), expected, user)
			self.assertEqual(bool(frappe.has_permission(doctype, "read", name)), expected, user)

	def test_a_colleague_cannot_take_over_a_request(self):
		for doctype in ("Leave Application", "Attendance Request", "Expense Claim", "Employee Checkin"):
			with self.subTest(doctype=doctype):
				frappe.set_user(COLLEAGUE)
				doc = frappe.get_doc(doctype, self.documents[doctype, WORKER])
				self.assertFalse(doc.has_permission("write"))
				# save() checks the values sent, so the own employee in them must not help.
				doc.employee = self.employees[COLLEAGUE]
				self.assertFalse(doc.has_permission("write"))

	def test_requests_only_for_oneself(self):
		frappe.set_user(WORKER)
		for doctype in ("Leave Application", "Attendance Request", "Expense Claim", "Employee Checkin"):
			own = frappe.get_doc({"doctype": doctype, "employee": self.employees[WORKER]})
			other = frappe.get_doc({"doctype": doctype, "employee": self.employees[COLLEAGUE]})
			self.assertTrue(own.has_permission("create"), doctype)
			self.assertFalse(other.has_permission("create"), doctype)

	def test_a_user_without_employee_sees_nobody(self):
		self.assertEqual(employee_query("Guest"), "1=0")
		worker = frappe.get_doc("Employee", self.employees[WORKER])
		self.assertFalse(has_employee_permission(worker, "read", "Guest"))
