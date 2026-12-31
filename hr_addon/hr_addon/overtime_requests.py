# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Requests for overtime: time off for it, and money for it.

HR Addon Settings has one switch for each, both off until the company wants them:
**Allow Time Off for Overtime** and **Allow Overtime Payout**.

Off: the HR app does not offer the request, and the server refuses a new one from the
app, the desk or a direct call. HR Manager and System Manager, who can turn the switch,
can still enter one on the desk, for example to correct hours. Documents that exist
stay as they are and can still be approved, rejected and cancelled. The overtime ledger
and the balance do not depend on these switches.
"""

import frappe
from frappe import _
from frappe.utils import cint

from hr_addon.api.access import HR_ADMIN_ROLES

SETTINGS = "HR Addon Settings"
TIME_OFF = "allow_time_off_for_overtime"
PAYOUT = "allow_overtime_payout"

# Leave that is taken for overtime: from the overtime balance of this app, or the compensatory
# leave of Frappe HR.
OVERTIME_LEAVE_FLAGS = ("custom_is_deducted_from_overtime_ledger", "is_compensatory")


def is_allowed(switch):
	# Until the migration has added the switch, it is off.
	return bool(cint(frappe.get_cached_doc(SETTINGS).get(switch)))


def can_enter_anyway(user=None):
	user = user or frappe.session.user
	return user == "Administrator" or bool(set(frappe.get_roles(user)) & set(HR_ADMIN_ROLES))


def overtime_leave_types():
	meta = frappe.get_meta("Leave Type")
	flags = [flag for flag in OVERTIME_LEAVE_FLAGS if meta.has_field(flag)]
	if not flags:
		return set()
	return set(
		frappe.get_all(
			"Leave Type", or_filters=[[flag, "=", 1] for flag in flags], pluck="name", ignore_permissions=True
		)
	)


def is_overtime_leave_type(leave_type):
	return bool(leave_type) and leave_type in overtime_leave_types()


def offered_leave_types(leave_types):
	"""The leave types an employee can choose from, without those that are switched off."""
	if is_allowed(TIME_OFF):
		return list(leave_types)
	hidden = overtime_leave_types()
	return [leave_type for leave_type in leave_types if leave_type not in hidden]


def refuse_time_off_for_overtime(doc, method=None):
	"""A new Compensatory Leave Request, and a Leave Application of such a leave type."""
	if is_allowed(TIME_OFF) or can_enter_anyway():
		return
	if doc.doctype != "Leave Application":
		frappe.throw(_("Time off for overtime is switched off. Ask HR."))
	# A request that exists can still be changed and decided, but not turned into this leave.
	if (doc.is_new() or doc.has_value_changed("leave_type")) and is_overtime_leave_type(doc.leave_type):
		frappe.throw(_("Time off for overtime is switched off. Choose another leave type or ask HR."))


def refuse_overtime_payout(doc, method=None):
	"""A new Overtime Payout or Overtime Slip, and a Leave Encashment of leave that was given for overtime."""
	if is_allowed(PAYOUT) or can_enter_anyway():
		return
	if doc.doctype == "Leave Encashment":
		# One that exists can still be changed and decided, but not turned into a payout for overtime.
		changed = doc.is_new() or doc.has_value_changed("leave_type")
		if not (changed and is_overtime_leave_type(doc.leave_type)):
			return
	frappe.throw(_("Overtime payout is switched off. Ask HR."))
