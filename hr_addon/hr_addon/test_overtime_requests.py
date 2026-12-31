# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""The two switches for requests for overtime, with real documents. 1 March 2027 is a Monday."""

from unittest.mock import patch

import frappe
from erpnext.setup.doctype.employee.test_employee import make_employee
from frappe.tests.utils import FrappeTestCase

from hr_addon.api.approvals import decide_request
from hr_addon.api.employee_app import get_my_setup
from hr_addon.api.my_requests import get_request_options, save_my_request
from hr_addon.hr_addon.overtime_requests import PAYOUT, SETTINGS, TIME_OFF, is_allowed

MONDAY = "2027-03-01"
WORKER = "overtime_requests@test.local"
BOSS = "overtime_requests_boss@test.local"
HR_MANAGER = "overtime_requests_hr@test.local"
SYSTEM_MANAGER = "overtime_requests_admin@test.local"
TIME_OFF_REFUSED = "Time off for overtime is switched off"
PAYOUT_REFUSED = "Overtime payout is switched off"


class TestOvertimeRequestSwitches(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		frappe.flags.in_import = True
		super().setUpClass()
		cls.employee = make_employee(WORKER, company="_Test Company")
		for user, role in (
			(BOSS, "Leave Approver"),
			(HR_MANAGER, "HR Manager"),
			(SYSTEM_MANAGER, "System Manager"),
		):
			make_employee(user, company="_Test Company")
			cls._role(user, role)
		cls._role(WORKER, "Employee")
		frappe.db.set_value("Employee", cls.employee, "leave_approver", BOSS)
		frappe.flags.in_import = False
		frappe.db.set_single_value("HR Settings", "send_leave_notification", 0)
		cls.vacation = cls._leave_type("_Test Switch Vacation")
		cls.from_balance = cls._leave_type("_Test Switch Overtime", custom_is_deducted_from_overtime_ledger=1)
		cls.compensatory = cls._leave_type("_Test Switch Compensatory", is_compensatory=1)

	@staticmethod
	def _role(user, role):
		# Written directly: ERPNext takes the role Employee from a user while the employee is imported.
		if not frappe.db.exists("Has Role", {"parent": user, "role": role}):
			frappe.get_doc(
				{"doctype": "Has Role", "parenttype": "User", "parentfield": "roles", "parent": user, "role": role}
			).db_insert()
		frappe.clear_cache(user=user)

	@staticmethod
	def _leave_type(name, **flags):
		if not frappe.db.exists("Leave Type", name):
			frappe.get_doc({"doctype": "Leave Type", "leave_type_name": name, "allow_negative": 1}).insert()
		frappe.db.set_value("Leave Type", name, flags or {"allow_negative": 1})
		return name

	def setUp(self):
		frappe.db.savepoint("each_test")
		# With the overtime ledger on, leave from the overtime balance also needs hours on the balance.
		self._switch(**{TIME_OFF: 0, PAYOUT: 0, "enable_overtime_ledger_feature": 0})

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="each_test")
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		frappe.clear_document_cache("Employee", self.employee)

	@staticmethod
	def _switch(**values):
		frappe.db.set_single_value(SETTINGS, values)

	def _leave(self, leave_type):
		return frappe.new_doc(
			"Leave Application",
			employee=self.employee,
			company="_Test Company",
			leave_type=leave_type,
			from_date=MONDAY,
			to_date=MONDAY,
			leave_approver=BOSS,
			status="Open",
		)

	def _payout_documents(self):
		"""One new document of each kind that asks for money for overtime."""
		return [
			frappe.new_doc("Overtime Payout", employee=self.employee),
			frappe.new_doc("Overtime Slip", employee=self.employee),
			frappe.new_doc("Leave Encashment", employee=self.employee, leave_type=self.from_balance),
			frappe.new_doc("Leave Encashment", employee=self.employee, leave_type=self.compensatory),
		]

	@staticmethod
	def _check(doc):
		"""What a new document passes before its own validation, without the rest of the save."""
		for event in ("before_insert", "before_validate"):
			doc.run_method(event)

	def test_both_switches_are_off_until_somebody_turns_them_on(self):
		frappe.db.delete("Singles", {"doctype": SETTINGS, "field": ("in", (TIME_OFF, PAYOUT))})
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		fields = frappe.get_file_json(
			frappe.get_app_path("hr_addon", "hr_addon", "doctype", "hr_addon_settings", "hr_addon_settings.json")
		)["fields"]
		for switch in (TIME_OFF, PAYOUT):
			self.assertFalse(is_allowed(switch))
			field = next(field for field in fields if field["fieldname"] == switch)
			self.assertEqual((field["fieldtype"], field["default"]), ("Check", "0"))
			self.assertTrue(field["description"])
			self._switch(**{switch: 1})
			self.assertTrue(is_allowed(switch))

	def test_an_employee_cannot_request_time_off_for_overtime(self):
		frappe.set_user(WORKER)
		for leave_type in (self.from_balance, self.compensatory):
			self.assertRaisesRegex(frappe.ValidationError, TIME_OFF_REFUSED, self._leave(leave_type).insert)
			# The HR app sends its requests here.
			self.assertRaisesRegex(
				frappe.ValidationError, TIME_OFF_REFUSED, save_my_request, "leave", MONDAY, leave_type=leave_type
			)
		self.assertFalse(frappe.db.exists("Leave Application", {"employee": self.employee}))
		# Vacation is not touched by the switch.
		self.assertEqual(self._leave(self.vacation).insert().status, "Open")

	def test_the_switch_brings_it_back(self):
		self._switch(**{TIME_OFF: 1})
		frappe.set_user(WORKER)
		self.assertEqual(self._leave(self.from_balance).insert().leave_type, self.from_balance)
		request = save_my_request("leave", "2027-03-02", leave_type=self.compensatory)
		self.assertEqual(request["leave_type"], self.compensatory)

	def test_hr_manager_and_system_manager_can_still_enter_it(self):
		frappe.set_user(WORKER)
		leave = self._leave(self.from_balance)
		self.assertRaisesRegex(frappe.ValidationError, TIME_OFF_REFUSED, leave.run_method, "before_validate")
		for user in (HR_MANAGER, SYSTEM_MANAGER):
			frappe.set_user(user)
			self._leave(self.from_balance).run_method("before_validate")
			frappe.new_doc("Compensatory Leave Request", employee=self.employee).run_method("before_insert")
			for doc in self._payout_documents():
				self._check(doc)
		frappe.set_user(HR_MANAGER)
		self.assertEqual(self._leave(self.from_balance).insert().docstatus, 0)

	def test_a_request_that_exists_stays_and_can_be_decided(self):
		existing = self._leave(self.from_balance).insert()  # entered before the switch, here by the Administrator
		vacation = self._leave(self.vacation)
		vacation.update({"from_date": "2027-03-02", "to_date": "2027-03-02"})
		vacation.insert()

		frappe.set_user(WORKER)
		doc = frappe.get_doc("Leave Application", existing.name)
		self.assertTrue(doc.has_permission("read"))
		doc.description = "Still wanted"
		doc.save()
		# But another request cannot be turned into time off for overtime.
		doc = frappe.get_doc("Leave Application", vacation.name)
		doc.leave_type = self.compensatory
		self.assertRaisesRegex(frappe.ValidationError, TIME_OFF_REFUSED, doc.save)

		frappe.set_user(BOSS)
		decide_request("leave", existing.name, "approve")
		decided = frappe.db.get_value("Leave Application", existing.name, ["status", "docstatus"])
		self.assertEqual(decided, ("Approved", 1))
		frappe.set_user(HR_MANAGER)
		frappe.get_doc("Leave Application", existing.name).cancel()

	def test_the_hr_app_does_not_offer_it(self):
		balances = {
			"leave_allocation": {
				leave_type: {"remaining_leaves": 5}
				for leave_type in (self.vacation, self.from_balance, self.compensatory)
			},
			"lwps": [],
		}
		mine = {self.vacation, self.from_balance, self.compensatory}
		# The leave form of the app asks hrms.api.get_leave_types. This app answers in its place.
		stand_in = frappe.get_hooks("override_whitelisted_methods")["hrms.api.get_leave_types"][-1]
		get_leave_types = frappe.get_attr(stand_in)
		frappe.set_user(WORKER)
		with patch("hrms.hr.doctype.leave_application.leave_application.get_leave_details", return_value=balances):
			for allowed, offered in ((0, {self.vacation}), (1, mine)):
				self._switch(**{TIME_OFF: allowed})
				options = {row["leave_type"] for row in get_request_options(MONDAY)["leave_types"]}
				self.assertEqual(options & mine, offered)
				self.assertEqual(set(get_leave_types(self.employee, MONDAY)) & mine, offered)
				self.assertEqual(get_my_setup()["time_off_for_overtime"], bool(allowed))

	def test_an_employee_cannot_send_a_compensatory_leave_request(self):
		frappe.set_user(WORKER)
		new = {"employee": self.employee, "leave_type": self.compensatory}
		request = frappe.new_doc("Compensatory Leave Request", **new)
		self.assertRaisesRegex(frappe.ValidationError, TIME_OFF_REFUSED, request.insert)
		# One that exists can still be read.
		existing = frappe.new_doc("Compensatory Leave Request", **new)
		existing.name = "SWITCH-COMPENSATORY"
		existing.db_insert()
		self.assertTrue(frappe.get_doc("Compensatory Leave Request", existing.name).has_permission("read"))
		self._switch(**{TIME_OFF: 1})
		frappe.new_doc("Compensatory Leave Request", **new).run_method("before_insert")

	def test_an_employee_cannot_ask_for_an_overtime_payout(self):
		frappe.set_user(WORKER)
		for doc in self._payout_documents():
			with self.subTest(doctype=doc.doctype):
				# Also when the role would let the employee create one.
				doc.flags.ignore_permissions = True
				self.assertRaisesRegex(frappe.ValidationError, PAYOUT_REFUSED, doc.insert)
		# Paying out unused vacation is something else.
		self._check(frappe.new_doc("Leave Encashment", employee=self.employee, leave_type=self.vacation))
		# The other switch does not open it.
		self._switch(**{TIME_OFF: 1})
		for doc in self._payout_documents():
			self.assertRaisesRegex(frappe.ValidationError, PAYOUT_REFUSED, self._check, doc)
		self._switch(**{PAYOUT: 1})
		for doc in self._payout_documents():
			self._check(doc)

	def test_a_leave_encashment_cannot_be_turned_into_an_overtime_payout(self):
		"""Drafts as they lie in the database: saving one would need a salary structure and an allocation."""
		drafts = {}
		for leave_type in (self.vacation, self.from_balance):
			draft = frappe.new_doc("Leave Encashment", employee=self.employee, leave_type=leave_type)
			draft.name = f"SWITCH-ENCASHMENT-{leave_type}"
			draft.db_insert()
			drafts[leave_type] = draft.name

		frappe.set_user(WORKER)
		for leave_type in (self.from_balance, self.compensatory):
			with self.subTest(leave_type=leave_type):
				doc = frappe.get_doc("Leave Encashment", drafts[self.vacation])
				doc.leave_type = leave_type
				# Also when the role lets the employee change the draft.
				doc.flags.ignore_permissions = True
				self.assertRaisesRegex(frappe.ValidationError, PAYOUT_REFUSED, doc.save)
		self.assertEqual(
			frappe.db.get_value("Leave Encashment", drafts[self.vacation], "leave_type"), self.vacation
		)

		# A draft that keeps its leave type passes the check: one for vacation, and one for overtime
		# that was entered before the switch. The second can also become one for vacation.
		for draft, leave_type in (
			(drafts[self.vacation], self.vacation),
			(drafts[self.from_balance], self.from_balance),
			(drafts[self.from_balance], self.vacation),
		):
			doc = frappe.get_doc("Leave Encashment", draft)
			doc.load_doc_before_save()
			doc.leave_type = leave_type
			doc.run_method("before_validate")
