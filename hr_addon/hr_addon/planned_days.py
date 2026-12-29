# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Which working days of an employee already have home office or leave.

A working day holds one full request or two halves. Leave and home office requests both
ask here, so the rule is the same whichever comes first, and does not depend on check-ins.
"""

import frappe
from frappe.utils import cint, formatdate, getdate

from hr_addon.api.employee_app import _looks_like_illness
from hr_addon.hr_addon.leave_days import home_office_days


def _parts(employee, rows, from_date, to_date):
	"""{date: 0.5, 1.0 or more} of the working days between the dates that the rows cover."""
	from_date, to_date = getdate(from_date), getdate(to_date)
	total = {}
	for row in rows:
		first = max(from_date, getdate(row.from_date))
		last = min(to_date, getdate(row.to_date))
		half = getdate(row.half_day_date or row.from_date) if cint(row.half_day) else None
		holidays = bool(
			row.include_holidays
			or (row.leave_type and frappe.db.get_value("Leave Type", row.leave_type, "include_holiday"))
		)
		for day, part in home_office_days(employee, first, last, bool(half), half, holidays).items():
			total[day] = total.get(day, 0.0) + part
	return total


def _overlapping(doctype, employee, from_date, to_date, filters):
	own_field = "leave_type" if doctype == "Leave Application" else "include_holidays"
	return frappe.get_all(
		doctype,
		filters={
			"employee": employee,
			"from_date": ["<=", to_date],
			"to_date": [">=", from_date],
			**filters,
		},
		fields=["name", "from_date", "to_date", "half_day", "half_day_date", own_field],
		ignore_permissions=True,
	)


def planned_home_office(employee, from_date, to_date, waiting=False):
	"""Approved home office per day. With `waiting`, requests nobody has decided count too."""
	rows = _overlapping(
		"Attendance Request",
		employee,
		from_date,
		to_date,
		{"reason": "Work From Home", "docstatus": ["<", 2] if waiting else 1},
	)
	return _parts(employee, rows, from_date, to_date)


def approved_leave(employee, from_date, to_date, exclude=None):
	filters = {"docstatus": 1, "status": "Approved"}
	if exclude:
		filters["name"] = ["!=", exclude]
	rows = _overlapping("Leave Application", employee, from_date, to_date, filters)
	return _parts(employee, rows, from_date, to_date)


def waiting_vacation(employee, from_date, to_date, exclude=None):
	"""Sickness is left out: it replaces home office, so the two may wait side by side."""
	# On the desk an approver can set Approved and save before submitting.
	filters = {"docstatus": 0, "status": ["in", ["Open", "Approved"]]}
	if exclude:
		filters["name"] = ["!=", exclude]
	rows = _overlapping("Leave Application", employee, from_date, to_date, filters)
	return _parts(
		employee, [row for row in rows if not _looks_like_illness(row.leave_type)], from_date, to_date
	)


def dates_text(days, limit=5):
	days = sorted(days)
	text = ", ".join(formatdate(day) for day in days[:limit])
	return f"{text}, …" if len(days) > limit else text


def _has_attendance(employee, day):
	return frappe.db.exists(
		"Attendance", {"employee": employee, "attendance_date": day, "docstatus": ["<", 2]}
	)


def restore_requested_attendance(employee, from_date, to_date):
	"""Approved home office and On Duty on days whose Attendance went away with a cancelled leave."""
	for row in _overlapping("Attendance Request", employee, from_date, to_date, {"docstatus": 1}):
		request = frappe.get_doc("Attendance Request", row.name)
		for day in _parts(employee, [row], from_date, to_date):
			if not _has_attendance(employee, day) and request.should_mark_attendance(day):
				request.create_or_update_attendance(day)


def restore_leave_attendance(employee, from_date, to_date):
	"""Approved leave on days whose Attendance went away with the other half of the day."""
	for row in _overlapping(
		"Leave Application", employee, from_date, to_date, {"docstatus": 1, "status": "Approved"}
	):
		application = frappe.get_doc("Leave Application", row.name)
		for day in _parts(employee, [row], from_date, to_date):
			if not _has_attendance(employee, day):
				application.create_or_update_attendance(None, day)


def _has_weekly_hours(employee, day):
	from hr_addon.hr_addon.doctype.workday.workday import get_employee_default_work_hour

	try:
		return bool(get_employee_default_work_hour(employee, day, skip_workday_if_no_weekly_hours=True))
	except frappe.ValidationError:
		frappe.clear_last_message()
		return False


def refresh_workdays(employee, from_date, to_date):
	"""Recompute the Workdays in the range, so punches and requests agree.

	A day without exactly one record of weekly hours cannot be computed. It stays as it is and
	must not stop the approval or the cancel.
	"""
	for name, log_date in frappe.get_all(
		"Workday",
		filters={"employee": employee, "log_date": ["between", [getdate(from_date), getdate(to_date)]]},
		fields=["name", "log_date"],
		order_by="log_date",
		as_list=True,
		ignore_permissions=True,
	):
		if not _has_weekly_hours(employee, log_date):
			continue
		workday = frappe.get_doc("Workday", name)
		workday.flags.ignore_permissions = True
		workday.save()
