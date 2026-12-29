# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class OutlookCalendarEntry(Document):
	"""What `hr_addon.outlook.sync` wrote into a calendar. Nobody edits it by hand."""
