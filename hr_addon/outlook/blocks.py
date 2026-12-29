# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Which entries belong in the Outlook calendar of an employee.

Approved leave is one entry from the first to the last day, weekends included. Home office
is written only for the days the employee really works, so it can be several entries. A half
day is always an entry of its own, because Outlook knows only whole all-day entries.

Vacation is called "Urlaub". Every other leave type is called "Abwesend", so an entry never
tells that somebody is sick. The leave type and the note are never sent to Microsoft.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import frappe
from frappe.utils import cint, getdate

from hr_addon.hr_addon.leave_days import home_office_days

VACATION = "vacation"
ABSENCE = "absence"
HOME_OFFICE = "home_office"

# The calendar is read by the whole company, so the words do not follow the language of the approver.
TITLES = {VACATION: "Urlaub", ABSENCE: "Abwesend", HOME_OFFICE: "Homeoffice"}
HALF_DAY_TITLE = "{0} (halber Tag)"
BODY = (
	"Automatisch aus dem DMS eingetragen. Bitte Änderungen und Stornierungen im DMS vornehmen: "
	"Wer diesen Termin löscht, storniert damit nichts."
)

MORNING = "Morning"
AFTERNOON = "Afternoon"
UNKNOWN = "Unknown"
FULL = ""

ONE_DAY = timedelta(days=1)


@dataclass(frozen=True)
class Block:
	doctype: str
	name: str
	kind: str
	first: date
	last: date
	part: str = FULL
	# Requests that start before the start date in the settings are not written by us.
	starts_in_time: bool = True

	@property
	def key(self):
		return (self.doctype, self.name, str(self.first))


def _half_date(row):
	if not cint(row.half_day):
		return None
	if row.half_day_date:
		return getdate(row.half_day_date)
	return getdate(row.from_date) if getdate(row.from_date) == getdate(row.to_date) else None


def _part(row):
	part = row.get("custom_half_day_part")
	return part if part in (MORNING, AFTERNOON) else UNKNOWN


def leave_blocks(row, config):
	first, last, half = getdate(row.from_date), getdate(row.to_date), _half_date(row)
	kind = VACATION if config.vacation_type and row.leave_type == config.vacation_type else ABSENCE
	if half and first <= half <= last:
		spans = [(first, half - ONE_DAY, FULL), (half, half, _part(row)), (half + ONE_DAY, last, FULL)]
	else:
		spans = [(first, last, FULL)]
	return [
		Block("Leave Application", row.name, kind, start, end, part, first >= config.start_date)
		for start, end, part in spans
		if start <= end
	]


def home_office_blocks(row, days, on_leave, config):
	"""`days`: {date: 1.0 or 0.5} from home_office_days. `on_leave`: days with a full day of leave."""
	blocks = []
	for day in sorted(days):
		if day in on_leave:
			continue
		part = _part(row) if days[day] < 1 else FULL
		previous = blocks[-1] if blocks else None
		if previous and part == FULL == previous.part and previous.last + ONE_DAY == day:
			blocks[-1] = Block(*_same(previous), previous.first, day, FULL, previous.starts_in_time)
			continue
		in_time = getdate(row.from_date) >= config.start_date
		blocks.append(Block("Attendance Request", row.name, HOME_OFFICE, day, day, part, in_time))
	return blocks


def _same(block):
	return block.doctype, block.name, block.kind


def full_leave_days(leaves):
	days = set()
	for row in leaves:
		half = _half_date(row)
		day = getdate(row.from_date)
		while day <= getdate(row.to_date):
			if day != half:
				days.add(day)
			day += ONE_DAY
	return days


def approved_blocks(employee, since, config):
	"""Blocks of everything approved for this employee that ends on or after `since`."""
	fields = [
		"name",
		"from_date",
		"to_date",
		"half_day",
		"half_day_date",
		"custom_half_day_part",
		"custom_skip_outlook",
	]
	homes = []
	if config.home_office:
		homes = frappe.get_all(
			"Attendance Request",
			filters={
				"employee": employee,
				"docstatus": 1,
				"reason": "Work From Home",
				"to_date": [">=", since],
			},
			fields=fields,
		)
	# Leave hides home office on the same day, also leave that is itself not written.
	leaves = frappe.get_all(
		"Leave Application",
		filters={
			"employee": employee,
			"docstatus": 1,
			"status": "Approved",
			"to_date": [">=", min([since, *(getdate(row.from_date) for row in homes)])],
		},
		fields=[*fields, "leave_type"],
	)
	on_leave = full_leave_days(leaves)

	blocks = []
	for row in leaves:
		if not cint(row.custom_skip_outlook) and getdate(row.to_date) >= since:
			blocks += leave_blocks(row, config)
	for row in homes:
		if cint(row.custom_skip_outlook):
			continue
		days = home_office_days(employee, row.from_date, row.to_date, row.half_day, row.half_day_date)
		blocks += home_office_blocks(row, days, on_leave, config)
	return blocks


def title(block):
	text = TITLES[block.kind]
	return HALF_DAY_TITLE.format(text) if block.part == UNKNOWN else text


def event_payload(block, config):
	"""The event for Microsoft Graph. An all-day event ends at midnight after its last day."""
	all_day = block.part in (FULL, UNKNOWN)
	if all_day:
		start = datetime.combine(block.first, datetime.min.time())
		end = datetime.combine(block.last + ONE_DAY, datetime.min.time())
	elif block.part == MORNING:
		start = datetime.combine(block.first, config.morning_start)
		end = datetime.combine(block.first, config.midday)
	else:
		start = datetime.combine(block.first, config.midday)
		end = datetime.combine(block.first, config.afternoon_end)

	if block.kind == HOME_OFFICE:
		show_as = "workingElsewhere"
	else:
		# Without morning or afternoon the person must not look away for the whole day.
		show_as = "free" if block.part == UNKNOWN else "oof"
	return {
		"subject": title(block),
		"body": {"contentType": "text", "content": BODY},
		"isAllDay": all_day,
		"start": {"dateTime": start.isoformat(), "timeZone": config.time_zone},
		"end": {"dateTime": end.isoformat(), "timeZone": config.time_zone},
		"showAs": show_as,
		"sensitivity": "normal",
		"isReminderOn": False,
	}
