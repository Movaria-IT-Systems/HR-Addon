"""A leave request of somebody without a Leave Approver waits for HR.

Frappe HR refuses it by default ("Leave Approver is mandatory"), so a new employee could not
report sick before somebody had filled in the field. HR sees every waiting request.
"""

import frappe


def execute():
	frappe.db.set_single_value("HR Settings", "leave_approver_mandatory_in_leave_application", 0)
