# Copyright (c) 2026, phamos.eu and Contributors
# See license.txt

import frappe
from frappe.desk.doctype.tag import tag as frappe_tag
from frappe.model.db_query import DatabaseQuery
from frappe.tests.utils import FrappeTestCase

from hr_addon.permissions import (
	DOCUMENTS,
	EMPLOYEE_FIELD,
	HR_ONLY_REPORTS,
	SIDE_RECORDS,
	employee_document_query,
	employee_query,
	get_tagged_docs,
	has_employee_document_permission,
	has_employee_permission,
	restrict_reports,
	side_record_query,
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

# What a row of each side doctype needs besides the document it hangs on.
SIDE_VALUES = {
	"Comment": {"comment_type": "Comment", "content": "PRIVACY"},
	"File": {"file_name": "PRIVACY.pdf", "file_url": "/private/files/PRIVACY.pdf", "is_private": 1},
	"Communication": {"communication_medium": "Other", "subject": "PRIVACY", "content": "PRIVACY"},
	"Tag Link": {"tag": "PRIVACY", "title": "PRIVACY"},
}
# Rows that hang on no HR document: on nothing, and on a document type everybody reads.
ELSEWHERE = (None, "ToDo")
# Frappe itself lists a private file on no document only for its owner, and no tag without a document.
SHOWN_ONLY_ON_A_DOCUMENT = ("File", "Tag Link")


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
		# One comment, attachment, e-mail and tag on every one of these records.
		records = {
			**{("Employee", user): name for user, name in cls.employees.items()},
			**cls.documents,
			**{(doctype, None): "PRIVACY-ELSEWHERE" for doctype in ELSEWHERE},
		}
		cls.side_rows = {
			(side, doctype, user): cls.insert(
				side,
				f"{doctype}-{user}",
				**SIDE_VALUES[side],
				**dict(zip(fields, (doctype, name if doctype else None), strict=True)),
			)
			for side, fields in SIDE_RECORDS.items()
			for (doctype, user), name in records.items()
		}
		# Frappe also keeps the tags on the record itself, and its tag endpoint reads them there.
		for (doctype, user), name in records.items():
			if user:
				frappe.db.set_value(doctype, name, "_user_tags", ",PRIVACY", update_modified=False)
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

	def side_rows_on(self, side, records):
		return {self.side_rows[side, doctype, user] for doctype, user in records}

	def tagged(self, doctype, tag="%PRIVACY%"):
		"""What /api/method/frappe.desk.doctype.tag.tag.get_tagged_docs answers the user."""
		before, frappe.local.form_dict = frappe.local.form_dict, frappe._dict(doctype=doctype, tag=tag)
		try:
			return frappe.handler.execute_cmd("frappe.desk.doctype.tag.tag.get_tagged_docs")
		finally:
			frappe.local.form_dict = before

	def undo_afterwards(self, *users):
		"""What the test changes for the people is taken back, also when it fails."""
		frappe.db.savepoint("before_the_change")

		def undo():
			frappe.set_user("Administrator")
			frappe.db.rollback(save_point="before_the_change")
			for user in users:
				frappe.clear_cache(user=user)

		self.addCleanup(undo)

	def test_comments_attachments_mails_and_tags_follow_their_record(self):
		"""The rule alone, as SQL on each of the four tables and for every protected document type."""
		elsewhere = [(doctype, None) for doctype in ELSEWHERE]
		for side in SIDE_RECORDS:
			for user in (BOSS, WORKER, COLLEAGUE, EXPENSES, SHIFTS):
				with self.subTest(side=side, user=user):
					own = {user} & set(self.employees)
					expected = [("Employee", person) for person in own | ({WORKER} if user == BOSS else set())]
					for doctype in DOCUMENTS:
						others = {person for person, other in OTHERS.get(doctype, {}).items() if other == user}
						expected += [(doctype, person) for person in own | others]
					listed = frappe.db.sql(
						f"select name from `tab{side}` where locate('PRIVACY-', name) = 1"
						f" and {side_record_query(user, side)}",
						pluck=True,
					)
					self.assertEqual(set(listed), self.side_rows_on(side, expected + elsewhere))
			self.assertEqual(side_record_query(HR, side), "")

	def test_lists_and_counts_hide_what_hangs_on_a_colleagues_record(self):
		"""Through both list builders of Frappe: get_list and link search, and the report view with its counts."""
		self.undo_afterwards(BOSS, WORKER, COLLEAGUE, HR)
		for user in (BOSS, WORKER, COLLEAGUE, HR):
			# Desk users who open the lists of Comment and Communication, as most people in the company can.
			frappe.db.set_value("User", user, "user_type", "System User")
			self.user(user, "Website Manager", "Inbox User")
		elsewhere = [(doctype, None) for doctype in ELSEWHERE]
		for side in SIDE_RECORDS:
			free = elsewhere[1:] if side in SHOWN_ONLY_ON_A_DOCUMENT else elsewhere
			for doctype in ("Employee", "Leave Application"):
				records = {
					(doctype, person): self.employees[person]
					if doctype == "Employee"
					else self.documents[doctype, person]
					for person in self.employees
				}
				names = list(self.side_rows_on(side, [*records, *elsewhere]))
				for user in (BOSS, WORKER, COLLEAGUE, HR):
					with self.subTest(side=side, doctype=doctype, user=user):
						frappe.set_user(user)
						readable = [
							key for key, name in records.items() if frappe.has_permission(doctype, "read", name)
						]
						expected = self.side_rows_on(side, readable + free)
						filters = {"name": ["in", names]}
						self.assertEqual(set(frappe.get_list(side, filters=filters, pluck="name")), expected)
						self.assertEqual(set(DatabaseQuery(side).execute(filters=filters, pluck="name")), expected)
						count = DatabaseQuery(side).execute(fields=["count(*) as total"], filters=filters)
						self.assertEqual(count[0].total, len(expected))
						frappe.set_user("Administrator")
		# The case of the finding: neither the comment nor the file on a colleague's leave request.
		frappe.set_user(WORKER)
		for side in ("Comment", "File"):
			hidden = self.side_rows[side, "Leave Application", COLLEAGUE]
			self.assertFalse(frappe.get_list(side, filters={"name": hidden}))
			own = self.side_rows[side, "Leave Application", WORKER]
			self.assertTrue(frappe.get_list(side, filters={"name": own}))

	def test_the_tag_endpoint_names_only_records_the_user_sees(self):
		"""get_tagged_docs of Frappe reads the tags on the records, past the Tag Link list."""
		self.undo_afterwards()
		for doctype in ("Employee", "Leave Application"):
			names = {
				person: self.employees[person] if doctype == "Employee" else self.documents[doctype, person]
				for person in self.employees
			}
			for user in (BOSS, WORKER, COLLEAGUE, HR):
				# "%" asks for every record that has a tag.
				for tag in ("%PRIVACY%", "%"):
					with self.subTest(doctype=doctype, user=user, tag=tag):
						frappe.set_user(user)
						readable = {name for name in names.values() if frappe.has_permission(doctype, "read", name)}
						named = {row[0] for row in self.tagged(doctype, tag)}
						self.assertEqual(named & set(names.values()), readable)
						frappe.set_user("Administrator")
			# Who sees every record gets the answer of Frappe, in the same form.
			answer, of_frappe = self.tagged(doctype), frappe_tag.get_tagged_docs(doctype, "%PRIVACY%")
			self.assertEqual((type(answer), sorted(answer)), (type(of_frappe), sorted(of_frappe)))
			self.assertEqual(len(answer), 3)
		frappe.set_user(WORKER)
		nothing = frappe_tag.get_tagged_docs("Employee", "%NO SUCH TAG%")
		self.assertEqual(self.tagged("Employee", "%NO SUCH TAG%"), nothing)

		# Every other document type is answered by Frappe itself, as before: a task of somebody else
		# is not in the list of the user, but its ID is named.
		frappe.set_user("Administrator")
		task = frappe.get_doc({"doctype": "ToDo", "description": "PRIVACY"}).insert().name
		frappe.db.set_value("ToDo", task, "_user_tags", ",PRIVACY", update_modified=False)
		frappe.set_user(WORKER)
		self.assertFalse(frappe.get_list("ToDo", filters={"name": task}))
		self.assertIn(task, [row[0] for row in self.tagged("ToDo")])
		self.assertEqual(self.tagged("ToDo"), frappe_tag.get_tagged_docs("ToDo", "%PRIVACY%"))
		# Without the right to read the document type there is no answer at all, as before.
		frappe.set_user("Guest")
		for answer in (get_tagged_docs, frappe_tag.get_tagged_docs):
			self.assertRaises(frappe.PermissionError, answer, "Employee", "%")

	def test_a_shared_record_shows_what_hangs_on_it(self):
		record = self.documents["Leave Application", COLLEAGUE]
		row = self.side_rows["Comment", "Leave Application", COLLEAGUE]
		query = "select name from `tabComment` where name = %s and "
		self.assertFalse(frappe.db.sql(query + side_record_query(WORKER, "Comment"), row))
		self.undo_afterwards()
		frappe.share.add_docshare(
			"Leave Application", record, WORKER, read=1, flags={"ignore_share_permission": True}
		)
		self.assertTrue(frappe.db.sql(query + side_record_query(WORKER, "Comment"), row))
		self.assertFalse(frappe.db.sql(query + side_record_query(EXPENSES, "Comment"), row))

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
