# Copyright (c) 2026, phamos.eu and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.model.meta import Meta
from frappe.permissions import get_role_permissions
from frappe.tests.utils import FrappeTestCase

DOCTYPE = "Overtime Ledger Entry"
USER = "zztest-ole-report@test.local"


def _perms_from_file(roles):
	"""Role permissions as the shipped DocType JSON defines them, for a user with these roles."""
	path = frappe.get_app_path("hr_addon", "hr_addon", "doctype", "overtime_ledger_entry", "overtime_ledger_entry.json")
	meta = Meta(frappe.get_doc(frappe.get_file_json(path)))
	frappe.local.role_permissions = {}
	try:
		with patch("frappe.get_roles", return_value=roles):
			return get_role_permissions(meta, user=USER)
	finally:
		frappe.local.role_permissions = {}


class TestOvertimeLedgerReportAccess(FrappeTestCase):
	def test_report_is_assigned_to_hr_manager(self):
		roles = {row.role for row in frappe.get_doc("Report", "Overtime Ledger").roles}
		self.assertIn("HR Manager", roles)

	def test_hr_manager_can_read_but_not_change_ledger_entries(self):
		perms = _perms_from_file(["HR Manager", "Employee"])
		for ptype in ("read", "report", "export", "print"):
			self.assertTrue(perms.get(ptype), ptype)
		for ptype in ("write", "create", "delete", "submit", "cancel", "amend"):
			self.assertFalse(perms.get(ptype), ptype)

	def test_employee_gets_nothing(self):
		perms = _perms_from_file(["Employee"])
		for ptype in ("read", "report", "export"):
			self.assertFalse(perms.get(ptype), ptype)

	def test_no_custom_docperm_overrides_the_file(self):
		# Custom DocPerm rows replace the DocType's own permissions. If any exist,
		# the HR Manager row in the JSON is ignored and a patch is needed instead.
		if frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE}):
			self.assertTrue(
				frappe.db.exists(
					"Custom DocPerm", {"parent": DOCTYPE, "role": "HR Manager", "report": 1, "permlevel": 0}
				)
			)
