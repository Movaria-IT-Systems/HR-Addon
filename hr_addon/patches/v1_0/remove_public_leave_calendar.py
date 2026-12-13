"""Delete leave calendars that older versions wrote to the site's public files.

With an empty file name the export wrote `public/files/.ics`, which every guest
could download. The export now writes to the private files folder only.
"""

import frappe

from hr_addon.hr_addon.doctype.hr_addon_settings.hr_addon_settings import remove_public_ics_files


def execute():
	remove_public_ics_files(
		frappe.db.get_single_value("HR Addon Settings", "name_of_calendar_export_ics_file")
	)
