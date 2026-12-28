# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Time tracking per employee: the check box **Time Tracking** on the Employee.

On (the default): check-ins, workdays, hours and the overtime balance.
Off: none of these. The HR app hides them, nobody but HR can add a check-in, and
no Workday is generated. Vacation, sick days and home office are not affected.
"""

import frappe
from frappe import _
from frappe.utils import cint

FIELD = "custom_time_tracking"


def tracks_time(employee):
	# Until the migration has added the field, everyone tracks time as before.
	if not frappe.get_meta("Employee").has_field(FIELD):
		return True
	value = frappe.get_cached_value("Employee", employee, FIELD)
	return value is None or bool(cint(value))


def only_hr_changes_time_tracking(doc, method=None):
	from hr_addon.api.access import is_hr

	if doc.is_new() or not doc.meta.has_field(FIELD):
		return
	if doc.get(FIELD) is None:
		# Sent by a form that was opened before the field existed. Frappe would store 0.
		doc.set(FIELD, doc.get_value_before_save(FIELD))
		return
	if not doc.has_value_changed(FIELD):
		return
	if not is_hr():
		frappe.throw(_("Only HR can turn time tracking on or off."), frappe.PermissionError)


def assert_tracks_time(employee):
	if not tracks_time(employee):
		frappe.throw(_("Time tracking is off for you. Ask HR if that looks wrong."), frappe.PermissionError)


def refuse_checkin_without_time_tracking(doc, method=None):
	"""Covers the HR app, the terminal and the desk. HR can still correct old punches."""
	from hr_addon.api.access import is_hr

	if doc.employee and not is_hr():
		assert_tracks_time(doc.employee)
