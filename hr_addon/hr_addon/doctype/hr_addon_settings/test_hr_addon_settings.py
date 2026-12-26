# Copyright (c) 2022, phamos.eu and Contributors
# See license.txt

import os
import tempfile
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from hr_addon.hr_addon.doctype.hr_addon_settings.hr_addon_settings import (
	generate_leave_ical_file,
	ics_file_name,
	ics_file_path,
	is_public_path,
	remove_public_ics_files,
)


class TestLeaveCalendarExport(FrappeTestCase):
	def test_file_name_must_be_plain(self):
		self.assertEqual(ics_file_name("Urlaubskalender"), "Urlaubskalender.ics")
		self.assertEqual(ics_file_name("Urlaubskalender.ics"), "Urlaubskalender.ics")
		for name in (None, "", "  ", ".ics", ".hidden", "../x", "a/b", "a\\b"):
			self.assertIsNone(ics_file_name(name), name)

	def test_public_folders_are_recognised(self):
		self.assertTrue(is_public_path(frappe.get_site_path("public", "files")))
		self.assertTrue(is_public_path(os.path.abspath(frappe.get_site_path("public"))))
		self.assertTrue(is_public_path("assets"))
		self.assertFalse(is_public_path(frappe.get_site_path("private", "files")))
		self.assertFalse(is_public_path("/home/frappe/owncloud/calendar"))

	def test_no_file_without_a_name(self):
		self.assertIsNone(ics_file_path("", ""))
		self.assertIsNone(ics_file_path(None, "/tmp"))

	def test_default_folder_is_private(self):
		path = ics_file_path("Urlaubskalender", "")
		self.assertEqual(path, os.path.join(frappe.get_site_path("private", "files"), "Urlaubskalender.ics"))

	def test_public_folder_is_refused(self):
		self.assertIsNone(ics_file_path("Urlaubskalender", frappe.get_site_path("public", "files")))

	def test_settings_reject_public_folder(self):
		settings = frappe.get_single("HR Addon Settings")
		settings.ics_folder_path = os.path.abspath(frappe.get_site_path("public", "files"))
		with self.assertRaises(frappe.ValidationError):
			settings.validate_ics_export()

	def test_calendar_hides_leave_type_and_note(self):
		leave = frappe._dict(
			name="HR-LAP-2026-00001",
			from_date=getdate("2026-12-01"),
			to_date=getdate("2026-12-02"),
			employee_name="Max Muster",
			leave_type="Sick Leave",
			description="Grippe",
		)
		data = generate_leave_ical_file([leave]).decode()
		self.assertIn("Max Muster - Absent", data)
		self.assertNotIn("Sick", data)
		self.assertNotIn("Grippe", data)

	def test_public_leftovers_are_removed(self):
		with tempfile.TemporaryDirectory() as folder:
			for name in (".ics", "Urlaubskalender.ics", "Team.ics", "keep.txt"):
				open(os.path.join(folder, name), "w").close()
			with patch(
				"hr_addon.hr_addon.doctype.hr_addon_settings.hr_addon_settings.frappe.get_site_path",
				return_value=folder,
			):
				remove_public_ics_files("Team")
			self.assertEqual(sorted(os.listdir(folder)), ["keep.txt"])


class TestHrmsOvertimeSwitches(FrappeTestCase):
	def test_switches_are_hidden_while_the_ledger_is_on(self):
		"""HRMS 16 overtime cannot be switched on next to the Overtime Ledger."""
		from hr_addon.hr_addon.hrms_overtime import sync_hrms_overtime_switches

		if not frappe.get_meta("Shift Type").has_field("allow_overtime"):
			self.skipTest("HRMS overtime starts with HRMS 16")

		def hidden():
			return bool(frappe.get_meta("Shift Type").get_field("allow_overtime").hidden)

		with patch("hr_addon.hr_addon.hrms_overtime.is_overtime_ledger_enabled", return_value=1):
			sync_hrms_overtime_switches()
			self.assertTrue(hidden())
		with patch("hr_addon.hr_addon.hrms_overtime.is_overtime_ledger_enabled", return_value=0):
			sync_hrms_overtime_switches()
			self.assertFalse(hidden())
