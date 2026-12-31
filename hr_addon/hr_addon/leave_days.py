# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Leave days that actually count.

A day is not deducted, and does not block another request, when Weekly Working
Hours says it is not a working day: the weekday row has 0 hours, or the
employee has weekly hours for that date but no row for that weekday. An
employee without weekly hours for that date works Monday to Friday. A holiday
is skipped too, unless the leave type includes holidays.
"""

import frappe
from frappe.utils import add_days, cint, flt, getdate

from hr_addon.api.employee_app import _weekly_hours, in_standard_week, schedule_kind


def _dates(from_date, to_date):
	current = getdate(from_date)
	last = getdate(to_date)
	while current <= last:
		yield current
		current = add_days(current, 1)


def zero_hour_test(employee, from_date, to_date):
	"""A function that tells for each date in the range whether it is not a working day.

	A 0-hour row counts, and so does a missing weekday when the employee does
	have weekly hours covering the date. With no weekly hours at all, Monday to
	Friday count, so leave and home office work before that setup exists.

	The weekly hours are loaded once. When two of them overlap, the newest one
	applies, as in the calendars, so one wrong record never stops a page.
	"""
	plans = _weekly_hours(employee, getdate(from_date), getdate(to_date))

	def is_zero(day):
		day = getdate(day)
		plan = next((row for row in plans if getdate(row.valid_from) <= day <= getdate(row.valid_to)), None)
		if not plan:
			return not in_standard_week(day)
		return schedule_kind(plan.days.get(day.strftime("%A"))) != "work"

	return is_zero


def is_zero_hour_day(employee, day):
	"""True when this date is not a working day, see `zero_hour_test`."""
	return zero_hour_test(employee, day, day)(day)


def _holiday_dates(employee, from_date, to_date, public_only=False):
	from hrms.hr.utils import get_holidays_for_employee

	rows = (
		get_holidays_for_employee(
			employee, from_date, to_date, raise_exception=False, only_non_weekly=public_only
		)
		or []
	)
	return {str(getdate(row.holiday_date)) for row in rows}


def charged_leave_days(employee, leave_type, from_date, to_date, half_day=0, half_day_date=None):
	"""Leave days to deduct. Holidays (unless the type includes them) and non-working days count as 0."""
	if not employee or not from_date or not to_date or getdate(to_date) < getdate(from_date):
		return 0.0

	include_holiday = False
	if leave_type:
		include_holiday = bool(frappe.db.get_value("Leave Type", leave_type, "include_holiday"))
	holidays = set() if include_holiday else _holiday_dates(employee, from_date, to_date)
	half = getdate(half_day_date) if cint(half_day) and half_day_date else None

	is_zero = zero_hour_test(employee, from_date, to_date)
	total = 0.0
	for day in _dates(from_date, to_date):
		if str(day) in holidays or is_zero(day):
			continue
		total += 0.5 if half and day == half else 1.0
	return flt(total)


def home_office_days(
	employee, from_date, to_date, half_day=0, half_day_date=None, include_holidays=False
):
	"""{date: 1.0 or 0.5} of the working days in a home office request.

	Only `half_day_date` is a half day, the other days of the request are full days.
	"""
	holidays = set() if include_holidays else _holiday_dates(employee, from_date, to_date)
	half = getdate(half_day_date or from_date) if cint(half_day) else None
	is_zero = zero_hour_test(employee, from_date, to_date)
	return {
		day: 0.5 if day == half else 1.0
		for day in _dates(from_date, to_date)
		if str(day) not in holidays and not is_zero(day)
	}
