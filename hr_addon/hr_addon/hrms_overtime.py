# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""One overtime model at a time.

HRMS 16 has its own overtime: a Shift Type with "Allow Overtime" and an Overtime
Type makes HRMS write overtime onto the Attendance and into Overtime Slips. The
Overtime Ledger of this app counts the same hours from the Workday. With both
switched on an employee would have two overtime figures that do not agree.

While the Overtime Ledger is enabled in HR Addon Settings, the fields that switch
the HRMS overtime on are hidden. Disabling the ledger shows them again. On
HRMS 15 these fields do not exist and nothing happens.
"""

import frappe

from hr_addon.events.overtime_ledger import is_overtime_ledger_enabled

# The switches. What HRMS shows on Attendance and Employee Checkin stays hidden
# by itself as long as no Overtime Type is set.
HRMS_OVERTIME_SWITCHES = {
	"Shift Type": ("overtime_section", "allow_overtime", "overtime_type"),
	"Shift Assignment": ("overtime_type",),
}
_MODULE = "HR Addon"


def sync_hrms_overtime_switches():
	"""Hide the HRMS overtime switches while the Overtime Ledger is on, show them otherwise."""
	hide = bool(is_overtime_ledger_enabled())
	for doctype, fieldnames in HRMS_OVERTIME_SWITCHES.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		changed = False
		for fieldname in fieldnames:
			if meta.has_field(fieldname):
				changed = _set_hidden(doctype, fieldname, hide) or changed
		if changed:
			frappe.clear_cache(doctype=doctype)


def _set_hidden(doctype, fieldname, hide):
	"""Returns whether a Property Setter was added or removed."""
	setter = frappe.db.get_value(
		"Property Setter",
		{"doc_type": doctype, "field_name": fieldname, "property": "hidden"},
		["name", "module"],
		as_dict=True,
	)
	if hide:
		if setter:
			return False
		from frappe.custom.doctype.property_setter.property_setter import make_property_setter

		made = make_property_setter(
			doctype, fieldname, "hidden", "1", "Check", validate_fields_for_doctype=False
		)
		# Marks it as ours, so only what this app hid is shown again.
		frappe.db.set_value("Property Setter", made.name, "module", _MODULE, update_modified=False)
		return True
	if setter and setter.module == _MODULE:
		frappe.delete_doc("Property Setter", setter.name, force=True, ignore_permissions=True)
		return True
	return False
