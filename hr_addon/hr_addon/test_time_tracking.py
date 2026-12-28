# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from hr_addon.api import employee_app
from hr_addon.api.insights import _home_office_totals, count_sick_times
from hr_addon.api.my_requests import split_by_allocation
from hr_addon.hr_addon import time_tracking
from hr_addon.hr_addon.leave_days import home_office_days, is_zero_hour_day

WEEKDAYS = lambda day: getdate(day).weekday() < 5  # noqa: E731


def _employee(changed=True, new=False):
	return SimpleNamespace(
		is_new=lambda: new,
		has_value_changed=lambda field: changed,
		meta=SimpleNamespace(has_field=lambda field: True),
	)


class TestTimeTrackingSwitch(FrappeTestCase):
	@patch("hr_addon.api.access.is_hr", return_value=False)
	def test_only_hr_changes_it(self, _is_hr):
		with self.assertRaises(frappe.PermissionError):
			time_tracking.only_hr_changes_time_tracking(_employee())
		time_tracking.only_hr_changes_time_tracking(_employee(changed=False))
		time_tracking.only_hr_changes_time_tracking(_employee(new=True))

	@patch("hr_addon.api.access.is_hr", return_value=True)
	def test_hr_changes_it(self, _is_hr):
		time_tracking.only_hr_changes_time_tracking(_employee())

	@patch.object(time_tracking, "tracks_time", return_value=False)
	def test_no_checkin_without_time_tracking(self, _tracks):
		checkin = SimpleNamespace(employee="HR-EMP-00001")
		with patch("hr_addon.api.access.is_hr", return_value=False):
			with self.assertRaises(frappe.PermissionError):
				time_tracking.refuse_checkin_without_time_tracking(checkin)
		with patch("hr_addon.api.access.is_hr", return_value=True):
			time_tracking.refuse_checkin_without_time_tracking(checkin)


class TestDaysWithoutSetup(FrappeTestCase):
	def _days(self, tracking, weekly_hours=()):
		request = frappe._dict(
			from_date=getdate("2026-10-06"),
			to_date=getdate("2026-10-06"),
			name="HO-1",
			docstatus=1,
			half_day=0,
			half_day_date=None,
			explanation="",
		)
		with (
			patch.object(employee_app, "getdate", side_effect=lambda d=None: getdate(d or "2026-10-20")),
			patch.object(employee_app.frappe, "get_cached_value", return_value=(None, None)),
			patch.object(employee_app, "tracks_time", return_value=tracking),
			patch.object(employee_app, "_weekly_hours", return_value=list(weekly_hours)),
			patch.object(employee_app, "_holidays_between", return_value=set()),
			patch.object(employee_app, "_leave_rows", return_value=[]),
			patch.object(employee_app, "_home_office_rows", return_value=[request]),
		):
			rows = employee_app._days_for_range("NO-SUCH-EMPLOYEE", getdate("2026-10-05"), getdate("2026-10-11"))
		return {str(row["date"]): row for row in rows}

	def test_home_office_shows_without_weekly_hours(self):
		days = self._days(tracking=True)
		self.assertTrue(days["2026-10-06"]["home_office"])
		self.assertEqual(days["2026-10-10"]["status"], "Off")

	def test_no_day_is_missing_without_weekly_hours(self):
		self.assertNotIn("Missing", {row["status"] for row in self._days(tracking=True).values()})

	def test_only_people_who_track_time_miss_a_day(self):
		hours = {day: frappe._dict(day=day, hours=8) for day in ("Monday", "Tuesday", "Wednesday")}
		plan = frappe._dict(valid_from="2026-01-01", valid_to="2026-12-31", days=hours)
		self.assertEqual(self._days(True, [plan])["2026-10-07"]["status"], "Missing")
		self.assertEqual(self._days(False, [plan])["2026-10-07"]["status"], "Open")


class TestRequestDays(FrappeTestCase):
	@patch("hr_addon.hr_addon.leave_days._has_weekly_hours", return_value=False)
	@patch("hr_addon.hr_addon.leave_days.get_employee_default_work_hour", return_value=None)
	def test_monday_to_friday_without_weekly_hours(self, _default, _has):
		self.assertFalse(is_zero_hour_day("E", "2026-10-09"))
		self.assertTrue(is_zero_hour_day("E", "2026-10-10"))

	@patch("hr_addon.hr_addon.leave_days._holiday_dates", return_value={"2026-10-07"})
	@patch("hr_addon.hr_addon.leave_days.is_zero_hour_day", side_effect=lambda e, day: not WEEKDAYS(day))
	def test_only_the_half_day_is_half(self, _zero, _holidays):
		days = home_office_days("E", "2026-10-05", "2026-10-11", 1, "2026-10-09")
		self.assertEqual(sum(days.values()), 3.5)

	@patch("hr_addon.api.insights.home_office_days")
	def test_sick_on_a_home_office_day_is_not_home_office(self, mock_days):
		days = [getdate(f"2026-10-0{n}") for n in (5, 6, 7)]
		mock_days.return_value = dict.fromkeys(days, 1.0)
		home = SimpleNamespace(from_date=days[0], to_date=days[2], half_day=0, half_day_date=None, docstatus=1)
		sick = SimpleNamespace(from_date=days[1], to_date=days[1], half_day=0, half_day_date=None, docstatus=1)
		totals = _home_office_totals("E", [home], [sick], getdate("2026-01-01"), getdate("2026-12-31"), days[1])
		self.assertEqual(totals, (1.0, 1.0, 0))

	def test_sick_times(self):
		self.assertEqual(count_sick_times([], WEEKDAYS), 0)
		# Friday and Monday are one sickness, the week after is another one.
		periods = [("2026-10-12", "2026-10-12"), ("2026-10-09", "2026-10-09"), ("2026-10-19", "2026-10-20")]
		self.assertEqual(count_sick_times(periods, WEEKDAYS), 2)


class TestSplitByAllocation(FrappeTestCase):
	START, END = getdate("2026-12-28"), getdate("2027-01-08")

	def _split(self, ends, free=(0, 0)):
		real = frappe.db.get_value

		def get_value(doctype, *args, **kwargs):
			return free if doctype == "Leave Type" else real(doctype, *args, **kwargs)

		with (
			patch("hr_addon.api.my_requests.frappe.db.get_value", side_effect=get_value),
			patch("hr_addon.api.my_requests._allocation_end", side_effect=ends),
		):
			return split_by_allocation("E", "Privilege Leave", self.START, self.END)

	def test_new_year_gives_two_requests(self):
		self.assertEqual(
			self._split([getdate("2026-12-31"), getdate("2027-12-31")]),
			[(self.START, getdate("2026-12-31")), (getdate("2027-01-01"), self.END)],
		)

	def test_next_year_must_be_allocated(self):
		with self.assertRaises(frappe.ValidationError):
			self._split([getdate("2026-12-31"), None])

	def test_sick_leave_stays_whole(self):
		self.assertEqual(self._split([], free=(0, 1)), [(self.START, self.END)])
