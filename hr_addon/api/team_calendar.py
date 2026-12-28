# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Month overview of the whole company for the HR app: one row per employee.

Colleagues see each other's leave only as "absent". Leave type, illness and
worked hours are shown for the viewer's own row, to HR, and to the people who
approve that employee's leave (hours also to the person they report to).
"""

import frappe
from frappe.utils import add_days, add_months, cint, flt, get_last_day, getdate

from hr_addon.api.access import is_hr, leave_detail_scope, supervised_employees
from hr_addon.api.employee_app import _current_employee, _days_for_range, _looks_like_illness, _month_bounds
from hr_addon.hr_addon.holiday_lists import holiday_lists_on
from hr_addon.hr_addon.leave_days import is_zero_hour_day

WORKED_STATUSES = {"Present", "Half Day", "Missing Checkin"}
# The Home card is opened by every employee, often. Absences change rarely.
TEAM_TODAY_TTL = 5 * 60
TEAM_TODAY_HORIZON_DAYS = 14
UPCOMING_LIMIT = 5
# The calendar scrolls past the end of the month; more than this is never shown at once.
MAX_CALENDAR_DAYS = 93


def team_cell(day, own=False, leave_detail=True, hours=True):
	"""Reduce one day from `_days_for_range` to what a colleague needs to see.

	`own` adds the request behind the cell so the employee can open and edit it.
	Without `leave_detail` a vacation or sick day is only "absent", without leave type,
	and a day with and without check-ins look the same, so a forgotten one does not show.
	"""
	leave = day.get("leave")
	home = day.get("home_office")
	status = day.get("status") or ""
	cell = {
		"date": day["date"],
		"kind": "free",
		"pending": False,
		"half_day": False,
		"hours": flt(day.get("actual_working_hours"), 2) if hours else 0,
		"leave_type": None,
		"request": None,
	}

	if leave and status in ("On Leave", "Pending Leave", "Half Day"):
		cell["kind"] = "sick" if leave.get("illness") else "leave"
		cell["pending"] = leave.get("docstatus") == 0
		cell["half_day"] = status == "Half Day" or bool(leave.get("half_day"))
		cell["leave_type"] = leave.get("leave_type")
		if not leave_detail:
			cell["kind"] = "absent"
			cell["leave_type"] = None
	elif status == "Holiday":
		cell["kind"] = "holiday"
	elif home:
		cell["kind"] = "home"
		cell["pending"] = home.get("docstatus") == 0
		cell["half_day"] = bool(home.get("half_day"))
	elif status in WORKED_STATUSES:
		cell["kind"] = "work" if own or leave_detail or hours else "open"
	elif status in ("Missing", "Absent"):
		# A forgotten check-in is between the employee, the supervisor and HR.
		cell["kind"] = "missing" if own or leave_detail or hours else "open"
	elif status == "Open":
		cell["kind"] = "open"

	if own:
		if cell["kind"] in ("leave", "sick"):
			cell["request"] = {"kind": "leave", "name": leave.get("name")}
		elif cell["kind"] == "home":
			cell["request"] = {"kind": "home_office", "name": home.get("name")}
	return cell


def _departments(company):
	return sorted(
		{
			row.department
			for row in frappe.get_all(
				"Employee",
				filters={"company": company, "status": "Active", "department": ["is", "set"]},
				fields=["department"],
				ignore_permissions=True,
			)
		}
	)


def _hours_scope():
	"""Employees whose worked hours the viewer may see. None means every employee."""
	return None if is_hr() else supervised_employees()


@frappe.whitelist()
def get_team_calendar(year=None, month=None, department=None, months=1):
	"""One row per employee for `months` months, starting with the given one."""
	me = _current_employee()
	company = frappe.db.get_value("Employee", me, "company")
	today = getdate()
	start, end = _month_bounds(year or today.year, month or today.month)
	if cint(months) > 1:
		end = min(getdate(get_last_day(add_months(start, cint(months) - 1))), add_days(start, MAX_CALENDAR_DAYS - 1))
	detail_scope = leave_detail_scope()
	hours_scope = _hours_scope()

	filters = {"company": company, "status": "Active"}
	if department:
		filters["department"] = department
	members = frappe.get_all(
		"Employee",
		filters=filters,
		fields=["name", "employee_name", "department", "designation", "image"],
		order_by="employee_name asc",
		ignore_permissions=True,
	)

	department_names = dict(
		frappe.get_all(
			"Department", fields=["name", "department_name"], as_list=True, ignore_permissions=True, limit=0
		)
	)
	rows = []
	for member in members:
		days = _days_for_range(member.name, start, end)
		own = member.name == me
		leave_detail = own or detail_scope is None or member.name in detail_scope
		hours = own or hours_scope is None or member.name in hours_scope
		rows.append(
			{
				"employee": member.name,
				"employee_name": member.employee_name,
				"department": member.department,
				"department_name": department_names.get(member.department) or member.department,
				"designation": member.designation,
				"image": member.image,
				"is_me": own,
				"days": [team_cell(day, own=own, leave_detail=leave_detail, hours=hours) for day in days],
			}
		)

	return {
		"year": start.year,
		"month": start.month,
		"from_date": str(start),
		"to_date": str(end),
		"company": company,
		"departments": [
			{"value": name, "label": department_names.get(name) or name} for name in _departments(company)
		],
		"members": rows,
	}


def _team_today_key(company, today):
	return f"hr_addon:team-today:{company}:{today}"


def clear_team_today_cache(doc=None, method=None):
	frappe.cache.delete_keys("hr_addon:team-today:")


def _expected_today(employees, today):
	"""Employees who work today by their Weekly Working Hours, or Monday to Friday without any."""
	return {employee for employee in employees if not is_zero_hour_day(employee, today)}


def _off_today(members, today):
	"""Employees for whom today is in their holiday list."""
	assigned = holiday_lists_on([member.name for member in members], today)
	lists = {holiday_list for holiday_list in assigned.values() if holiday_list}
	if not lists:
		return set()
	holiday_lists = set(
		frappe.get_all(
			"Holiday",
			filters={"parent": ["in", list(lists)], "parenttype": "Holiday List", "holiday_date": today},
			pluck="parent",
			ignore_permissions=True,
		)
	)
	return {employee for employee, holiday_list in assigned.items() if holiday_list in holiday_lists}


def _half_day_on(row, day):
	return bool(row.half_day and (not row.half_day_date or getdate(row.half_day_date) == getdate(day)))


def team_today_rows(company, today):
	"""Absences of one company for today and the next two weeks, with leave types.

	Cached briefly and shared by every viewer; `get_team_today` removes what a viewer may not see.
	"""
	today = getdate(today)
	horizon = add_days(today, TEAM_TODAY_HORIZON_DAYS)
	members = frappe.get_all(
		"Employee",
		filters={"company": company, "status": "Active"},
		fields=["name", "employee_name"],
		ignore_permissions=True,
	)
	if not members:
		return {"away": [], "upcoming": []}
	names = {member.name: member for member in members}
	employees = list(names)

	leaves = frappe.get_all(
		"Leave Application",
		filters={
			"employee": ["in", employees],
			"docstatus": ["<", 2],
			"status": ["not in", ["Rejected", "Cancelled"]],
			"from_date": ["<=", horizon],
			"to_date": [">=", today],
		},
		fields=["employee", "leave_type", "from_date", "to_date", "docstatus", "half_day", "half_day_date"],
		order_by="from_date asc",
		ignore_permissions=True,
	)
	homes = frappe.get_all(
		"Attendance Request",
		filters={
			"employee": ["in", employees],
			"reason": "Work From Home",
			"docstatus": ["<", 2],
			"from_date": ["<=", today],
			"to_date": [">=", today],
		},
		fields=["employee", "docstatus", "half_day", "half_day_date"],
		ignore_permissions=True,
	)
	# Only people with a request can be away, so only their schedule is read.
	expected = _expected_today({row.employee for row in [*leaves, *homes]}, today)
	off = _off_today(members, today)

	away = {}
	upcoming = []
	for row in leaves:
		entry = {
			"employee": row.employee,
			"employee_name": names[row.employee].employee_name,
			"kind": "sick" if _looks_like_illness(row.leave_type) else "leave",
			"pending": row.docstatus == 0,
		}
		starts_today = getdate(row.from_date) <= today
		if starts_today and row.employee in expected and row.employee not in off:
			away[row.employee] = {**entry, "half_day": _half_day_on(row, today)}
		elif getdate(row.to_date) > today:
			# A leave that began on a weekend or holiday is listed from tomorrow on.
			start = add_days(today, 1) if starts_today else getdate(row.from_date)
			upcoming.append({**entry, "from_date": str(start), "to_date": str(row.to_date)})

	for row in homes:
		if row.employee in away or row.employee not in expected or row.employee in off:
			continue
		away[row.employee] = {
			"employee": row.employee,
			"employee_name": names[row.employee].employee_name,
			"kind": "home",
			"pending": row.docstatus == 0,
			"half_day": _half_day_on(row, today),
		}

	upcoming.sort(key=lambda row: (row["from_date"], row["employee_name"] or ""))
	return {"away": list(away.values()), "upcoming": upcoming[:UPCOMING_LIMIT]}


def _for_viewer(row, me, detail_scope):
	row = {**row, "is_me": row["employee"] == me}
	if row["kind"] in ("leave", "sick") and not (
		row["is_me"] or detail_scope is None or row["employee"] in detail_scope
	):
		row["kind"] = "absent"
	return row


@frappe.whitelist()
def get_team_today():
	"""Who is away today and who goes on leave in the next two weeks, for the Home card."""
	me = _current_employee()
	company = frappe.db.get_value("Employee", me, "company")
	today = getdate()
	key = _team_today_key(company, today)
	cache = frappe.cache
	data = cache.get_value(key, expires=True)
	if data is None:
		data = team_today_rows(company, today)
		cache.set_value(key, data, expires_in_sec=TEAM_TODAY_TTL)

	detail_scope = leave_detail_scope()
	return {
		"date": str(today),
		"away": [_for_viewer(row, me, detail_scope) for row in data["away"]],
		"upcoming": [_for_viewer(row, me, detail_scope) for row in data["upcoming"]],
	}
