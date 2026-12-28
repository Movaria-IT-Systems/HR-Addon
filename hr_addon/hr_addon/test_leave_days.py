# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from hr_addon.hr_addon.leave_days import charged_leave_days


WORKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


def _plan(hours, valid_from="2026-01-01"):
	"""Weekly Working Hours for 2026 with {weekday: hours}."""
	return frappe._dict(
		valid_from=valid_from,
		valid_to="2026-12-31",
		days={day: frappe._dict(day=day, hours=value) for day, value in hours.items()},
	)


FULL_WEEK = {**dict.fromkeys(WORKDAYS, 8), "Saturday": 0, "Sunday": 0}


class TestChargedLeaveDays(FrappeTestCase):
	@patch("hr_addon.hr_addon.leave_days._holiday_dates", return_value=set())
	@patch("hr_addon.hr_addon.leave_days._weekly_hours", return_value=[_plan(FULL_WEEK)])
	def test_zero_hour_days_are_not_deducted(self, _hours, _holidays):
		# Friday to Monday: Friday and Monday count, the weekend does not.
		self.assertEqual(charged_leave_days("HR-EMP-00002", "Privilege Leave", "2026-10-02", "2026-10-05"), 2)
		# Saturday and Sunday alone deduct nothing, because their row is 0 hours, not because of the weekday name.
		self.assertEqual(charged_leave_days("HR-EMP-00002", "Privilege Leave", "2026-10-03", "2026-10-04"), 0)

	@patch("hr_addon.hr_addon.leave_days._holiday_dates", return_value=set())
	@patch("hr_addon.hr_addon.leave_days._weekly_hours", return_value=[_plan({"Monday": 8})])
	def test_missing_weekday_is_not_deducted_when_weekly_hours_exist(self, _hours, _holidays):
		self.assertEqual(charged_leave_days("HR-EMP-00002", "Privilege Leave", "2026-10-07", "2026-10-07"), 0)

	@patch("hr_addon.hr_addon.leave_days._holiday_dates", return_value=set())
	@patch("hr_addon.hr_addon.leave_days._weekly_hours", return_value=[])
	def test_day_still_counts_when_the_employee_has_no_weekly_hours(self, _hours, _holidays):
		self.assertEqual(charged_leave_days("HR-EMP-00002", "Privilege Leave", "2026-10-07", "2026-10-07"), 1)

	@patch("hr_addon.hr_addon.leave_days._holiday_dates", return_value=set())
	@patch("hr_addon.hr_addon.leave_days._weekly_hours")
	def test_the_newest_of_two_overlapping_weekly_hours_applies(self, mock_hours, _holidays):
		# Newest first, as _weekly_hours returns them. From July on, Friday is free.
		mock_hours.return_value = [_plan({**FULL_WEEK, "Friday": 0}, "2026-07-01"), _plan(FULL_WEEK)]
		self.assertEqual(charged_leave_days("HR-EMP-00002", "Privilege Leave", "2026-10-05", "2026-10-11"), 4)
		self.assertEqual(charged_leave_days("HR-EMP-00002", "Privilege Leave", "2026-06-01", "2026-06-07"), 5)

	@patch("hr_addon.hr_addon.leave_days.frappe.db.get_value", return_value=0)
	@patch("hr_addon.hr_addon.leave_days._holiday_dates", return_value={"2026-10-02"})
	@patch("hr_addon.hr_addon.leave_days._weekly_hours", return_value=[_plan(FULL_WEEK)])
	def test_holiday_is_not_deducted_when_the_type_excludes_holidays(self, _hours_mock, _holidays, _include):
		self.assertEqual(charged_leave_days("HR-EMP-00002", "Privilege Leave", "2026-10-02", "2026-10-02"), 0)
