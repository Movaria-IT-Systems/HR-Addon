# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Which entries belong in the Outlook calendar of an employee.

Approved leave is one entry from the first to the last day, weekends included. A half day is
always an entry of its own, because Outlook knows only whole all-day entries.

Home office is left out on purpose: the employee is at work, and an entry in the calendar only
gets in the way when others plan a meeting.

Vacation is called "Urlaub". Every other leave type is called "Abwesend", so an entry never
tells that somebody is sick. The leave type and the note are never sent to Microsoft.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import frappe
from frappe.utils import cint, getdate

VACATION = "vacation"
ABSENCE = "absence"

# The calendar is read by the whole company, so the words do not follow the language of the approver.
TITLES = {VACATION: "Urlaub", ABSENCE: "Abwesend"}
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


def approved_blocks(employee, since, config):
	"""Blocks of all approved leave of this employee that ends on or after `since`."""
	leaves = frappe.get_all(
		"Leave Application",
		filters={
			"employee": employee,
			"docstatus": 1,
			"status": "Approved",
			"custom_skip_outlook": 0,
			"to_date": [">=", since],
		},
		fields=[
			"name",
			"leave_type",
			"from_date",
			"to_date",
			"half_day",
			"half_day_date",
			"custom_half_day_part",
		],
	)
	return [block for row in leaves for block in leave_blocks(row, config)]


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
