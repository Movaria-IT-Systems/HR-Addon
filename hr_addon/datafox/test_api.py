# Copyright (c) 2026, phamos.eu and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, get_datetime, now_datetime

from hr_addon.datafox.api import _ip_allowed, handle_rfid_scan, punch_time

SECRET = "s3cret-terminal-token"


def _scan(**extra):
	return {
		"df_col_Ausweis_NR": "no-such-badge-4711",
		"df_col_Datum": now_datetime().strftime("%Y-%m-%dT%H:%M:%S"),
		"df_col_Kennung": "K",
		**extra,
	}


class TestDatafoxAuthorization(FrappeTestCase):
	def setUp(self):
		frappe.local.request_ip = "192.168.10.20"
		settings = patch("hr_addon.datafox.api.frappe.db.get_single_value", return_value=None)
		self.settings = settings.start()
		self.addCleanup(settings.stop)

	@patch("hr_addon.datafox.api._configured_secret", return_value=None)
	@patch("hr_addon.datafox.api.frappe.log_error")
	def test_without_a_configured_secret_every_punch_is_refused(self, _log, _secret):
		response = handle_rfid_scan(**_scan(token="anything"))
		self.assertEqual(response.status_code, 403)

	@patch("hr_addon.datafox.api._configured_secret", return_value=SECRET)
	@patch("hr_addon.datafox.api.frappe.log_error")
	def test_wrong_or_missing_secret_is_refused_without_error_log(self, log_error, _secret):
		self.assertEqual(handle_rfid_scan(**_scan()).status_code, 403)
		self.assertEqual(handle_rfid_scan(**_scan(token="wrong")).status_code, 403)
		self.assertEqual(handle_rfid_scan(**_scan(token=["like", "%"])).status_code, 403)
		log_error.assert_not_called()

	@patch("hr_addon.datafox.api._configured_secret", return_value=SECRET)
	@patch("hr_addon.datafox.api.frappe.log_error")
	def test_badge_filter_object_is_refused(self, log_error, _secret):
		response = handle_rfid_scan(**_scan(token=SECRET, df_col_Ausweis_NR=["like", "%1%"]))
		self.assertEqual(response.status_code, 400)
		self.assertIn(b"Invalid parameters", response.get_data())
		log_error.assert_not_called()

	@patch("hr_addon.datafox.api._configured_secret", return_value=SECRET)
	def test_badge_with_wildcards_matches_nobody(self, _secret):
		response = handle_rfid_scan(**_scan(token=SECRET, df_col_Ausweis_NR="%"))
		self.assertIn(b"Employee not found", response.get_data())

	@patch("hr_addon.datafox.api._configured_secret", return_value=SECRET)
	def test_backdated_punch_is_refused(self, _secret):
		old = add_to_date(now_datetime(), days=-3).strftime("%Y-%m-%dT%H:%M:%S")
		response = handle_rfid_scan(**_scan(token=SECRET, df_col_Datum=old))
		self.assertEqual(response.status_code, 400)
		self.assertIn(b"clock", response.get_data())

	@patch("hr_addon.datafox.api._configured_secret", return_value=SECRET)
	def test_ip_outside_the_allowlist_is_refused(self, _secret):
		self.settings.return_value = "10.0.0.0/8"
		self.assertEqual(handle_rfid_scan(**_scan(token=SECRET)).status_code, 403)


class TestDatafoxHelpers(FrappeTestCase):
	def test_ip_allowlist(self):
		self.assertTrue(_ip_allowed("", "1.2.3.4"))
		self.assertTrue(_ip_allowed("192.168.10.0/24\n10.1.1.1", "192.168.10.20"))
		self.assertTrue(_ip_allowed("192.168.10.0/24, 10.1.1.1", "10.1.1.1"))
		self.assertFalse(_ip_allowed("192.168.10.0/24", "192.168.11.1"))
		self.assertFalse(_ip_allowed("192.168.10.0/24", None))

	@patch("hr_addon.datafox.api.max_clock_skew")
	def test_punch_time_tolerance(self, skew):
		from datetime import timedelta

		skew.return_value = timedelta(minutes=15)
		now = get_datetime("2026-12-10 12:00:00")
		self.assertEqual(punch_time("2026-12-10T11:50:00", now), get_datetime("2026-12-10 11:50:00"))
		# A terminal clock slightly ahead is stored at the server time.
		self.assertEqual(punch_time("2026-12-10T12:05:00", now), now)
		self.assertIsNone(punch_time("2026-12-10T11:40:00", now))
		self.assertIsNone(punch_time("2026-12-10T12:20:00", now))
