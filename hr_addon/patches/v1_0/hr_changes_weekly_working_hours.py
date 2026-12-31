"""HR may cancel and amend Weekly Working Hours.

New hours for an employee mean ending the submitted record first. HR Manager could submit
one but not cancel it. Custom permissions of the site win over those of the DocType.
"""

import frappe


def execute():
	for name in frappe.get_all(
		"Custom DocPerm",
		filters={"parent": "Weekly Working Hours", "role": "HR Manager", "permlevel": 0},
		pluck="name",
	):
		frappe.db.set_value("Custom DocPerm", name, {"submit": 1, "cancel": 1, "amend": 1})
	frappe.clear_cache(doctype="Weekly Working Hours")
