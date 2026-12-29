# Copyright (c) 2026, phamos.eu and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

BOSS = "privacy_boss@test.local"
WORKER = "privacy_worker@test.local"
COLLEAGUE = "privacy_colleague@test.local"
HR = "privacy_hr@test.local"
DOCUMENTS = ("Leave Application", "Attendance Request", "Attendance")


class TestEmployeeDataProtection(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		frappe.flags.in_import = True
		super().setUpClass()
		cls.employees = {}
		for user, role in ((BOSS, "Leave Approver"), (WORKER, None), (COLLEAGUE, None), (HR, "HR User")):
			cls.user(user, "Employee", role)
			if user != HR:
				cls.employees[user] = cls.insert("Employee", user, user_id=user, status="Active")
		frappe.db.set_value("Employee", cls.employees[WORKER], "leave_approver", BOSS)
		frappe.db.set_value("Employee", cls.employees[COLLEAGUE], "reports_to", cls.employees[BOSS])
		cls.documents = {
			(doctype, user): cls.insert(doctype, user, employee=cls.employees[user])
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
		listed = set(frappe.get_list(doctype, filters={"name": ["in", list(names.values())]}, pluck="name"))
		opened = {name for name in names.values() if frappe.has_permission(doctype, "read", name)}
		self.assertEqual(listed, opened, f"{doctype} {user}")
		return {person for person, name in names.items() if name in listed}

	def test_who_sees_whom(self):
		for doctype in ("Employee", *DOCUMENTS):
			with self.subTest(doctype=doctype):
				self.assertEqual(self.seen(WORKER, doctype), {WORKER})
				# Leading somebody (Reports To) does not open their data, approving their leave does.
				self.assertEqual(self.seen(BOSS, doctype), {BOSS, WORKER})
				self.assertEqual(self.seen(HR, doctype), {BOSS, WORKER, COLLEAGUE})

	def test_a_colleague_cannot_take_over_a_request(self):
		for doctype in ("Leave Application", "Attendance Request"):
			with self.subTest(doctype=doctype):
				frappe.set_user(COLLEAGUE)
				doc = frappe.get_doc(doctype, self.documents[doctype, WORKER])
				self.assertFalse(doc.has_permission("write"))
				# save() checks the values sent, so the own employee in them must not help.
				doc.employee = self.employees[COLLEAGUE]
				self.assertFalse(doc.has_permission("write"))

	def test_requests_only_for_oneself(self):
		frappe.set_user(WORKER)
		for doctype in ("Leave Application", "Attendance Request"):
			own = frappe.get_doc({"doctype": doctype, "employee": self.employees[WORKER]})
			other = frappe.get_doc({"doctype": doctype, "employee": self.employees[COLLEAGUE]})
			self.assertTrue(own.has_permission("create"), doctype)
			self.assertFalse(other.has_permission("create"), doctype)

	def test_a_user_without_employee_sees_nobody(self):
		from hr_addon.permissions import employee_query, has_employee_permission

		self.assertEqual(employee_query("Guest"), "1=0")
		worker = frappe.get_doc("Employee", self.employees[WORKER])
		self.assertFalse(has_employee_permission(worker, "read", "Guest"))
