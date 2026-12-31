# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

import frappe


def execute():
	"""A settings page that exists already does not get the default values of new fields."""
	settings = "HR Addon Settings"
	for field in frappe.get_meta(settings).fields:
		if field.fieldname.startswith("outlook_") and field.default:
			if not frappe.db.count("Singles", {"doctype": settings, "field": field.fieldname}):
				frappe.db.set_single_value(settings, field.fieldname, field.default, update_modified=False)
