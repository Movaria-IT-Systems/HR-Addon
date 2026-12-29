# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""The buttons in the Outlook tab of HR Addon Settings."""

import frappe
from frappe import _
from frappe.utils import getdate, validate_email_address

from hr_addon.api.access import HR_ADMIN_ROLES
from hr_addon.outlook import blocks as calendar
from hr_addon.outlook.config import is_enabled, read_config
from hr_addon.outlook.graph import GraphCalendar, GraphError
from hr_addon.outlook.sync import ENTRY, due_blocks, own, sync_all


@frappe.whitelist(methods=["POST"])
def test_access(mailbox):
	"""Whether the application may use this mailbox. Nothing is written, and no appointment is read."""
	frappe.only_for(HR_ADMIN_ROLES)
	mailbox = validate_email_address(mailbox, throw=True)
	try:
		roles = GraphCalendar(read_config()).check_access(mailbox)
	except GraphError as error:
		return {"access": False, "message": str(error)}
	if roles and "Calendars.ReadWrite" not in roles:
		return {"access": False, "message": _("The application may only read calendars, not write to them.")}
	if roles:
		message = _(
			"But the permission was given in Entra, so it holds for every mailbox of the company. Remove it there and give it in Exchange, only for the employees."
		)
		return {"access": True, "message": message}
	return {"access": True, "message": _("Nothing was written. The first real entry shows whether writing works too.")}


@frappe.whitelist()
def preview():
	"""What the next run would write, with the saved settings, also while the sync is off."""
	frappe.only_for(HR_ADMIN_ROLES)
	config = read_config()
	today = getdate()
	known = {
		(row.request_type, row.request, str(row.from_date))
		for row in frappe.get_all(ENTRY, filters=own(), fields=["request_type", "request", "from_date"])
	}
	rows = []
	for employee in frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "employee_name", "user_id"],
		order_by="employee_name",
	):
		for block in due_blocks(calendar.approved_blocks(employee.name, today, config), today):
			if block.key not in known:
				rows.append(
					{
						"employee_name": employee.employee_name,
						"mailbox": employee.user_id or "",
						"title": calendar.title(block),
						"part": block.part if block.part in (calendar.MORNING, calendar.AFTERNOON) else "",
						"from_date": str(block.first),
						"to_date": str(block.last),
						"request_type": block.doctype,
						"request": block.name,
					}
				)
	return rows


@frappe.whitelist(methods=["POST"])
def sync_now():
	frappe.only_for(HR_ADMIN_ROLES)
	if not is_enabled():
		frappe.throw(_("Turn on Write Absences to Outlook and save first."))
	sync_all()
