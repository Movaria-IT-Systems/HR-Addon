# Copyright (c) 2026, phamos.eu and Contributors
# See license.txt

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.handler import is_valid_http_method
from frappe.tests.utils import FrappeTestCase

from hr_addon.api import approvals, employee_app, my_requests, project_time
from hr_addon.datafox import api as datafox_api
from hr_addon.events import attendance, overtime_ledger
from hr_addon.hr_addon.doctype.hr_addon_settings import hr_addon_settings
from hr_addon.hr_addon.doctype.weekly_working_hours import weekly_working_hours
from hr_addon.hr_addon.doctype.workday import workday

# Every whitelisted method that changes data. A GET skips Frappe's CSRF check,
# so these must only accept POST. All their callers (desk forms, the HR app)
# already send POST.
WRITERS = (
	employee_app.save_my_checkin,
	employee_app.delete_my_checkin,
	my_requests.save_my_request,
	my_requests.delete_my_request,
	project_time.save_my_project_time,
	approvals.decide_request,
	workday.set_attendance_in_employee_checkins,
	workday.generate_workdays_for_past_7_days_now,
	workday.bulk_process_workdays,
	weekly_working_hours.set_from_to_dates,
	hr_addon_settings.repost_all_overtime_ledger_entries,
	overtime_ledger.repost_overtime_for_employee,
	attendance.delete_workday_and_workday_creation_log_on_attendance_cancel,
)


class TestWriterHttpMethods(FrappeTestCase):
	def test_writers_take_post_only(self):
		for fn in WRITERS:
			self.assertEqual(list(frappe.allowed_http_methods_for_whitelisted_func[fn]), ["POST"], fn.__name__)

	def test_get_on_a_writer_is_refused(self):
		for http_method, refused in (("GET", True), ("POST", False)):
			with patch.object(frappe.local, "request", SimpleNamespace(method=http_method), create=True):
				for fn in WRITERS:
					if refused:
						self.assertRaises(frappe.PermissionError, is_valid_http_method, fn)
					else:
						is_valid_http_method(fn)

	def test_datafox_terminal_keeps_get(self):
		# The terminal sends its punches as GET query strings.
		# Frappe 16 lists QUERY next to GET.
		allowed = set(frappe.allowed_http_methods_for_whitelisted_func[datafox_api.handle_rfid_scan])
		self.assertEqual(allowed - {"QUERY"}, {"GET", "POST"})

	def test_readers_stay_get(self):
		for fn in (
			employee_app.get_my_day,
			employee_app.get_my_workdays,
			my_requests.get_my_requests,
			approvals.get_pending_requests,
			overtime_ledger.get_employee_overtime_balance,
		):
			self.assertIn("GET", frappe.allowed_http_methods_for_whitelisted_func[fn], fn.__name__)
