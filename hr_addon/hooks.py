from . import __version__ as app_version
from .permissions import DOCUMENTS as _EMPLOYEE_DOCUMENTS
from .permissions import SIDE_RECORDS as _SIDE_RECORDS

app_name = "hr_addon"
app_title = "HR Addon"
app_publisher = "phamos.eu"
app_description = "Addon for Erpnext attendance and employee checkins"
app_icon = "octicon octicon-file-directory"
app_color = "grey"
app_email = "support@phamos.eu"
app_license = "MIT"

after_install = [
	"hr_addon.hr_addon.doctype.workday.workday.create_background_job_for_workday_generation_after_install",
	"hr_addon.hr_addon.hrms_overtime.sync_hrms_overtime_switches",
	"hr_addon.permissions.restrict_reports",
]
after_migrate = [
	"hr_addon.hr_addon.doctype.workday.workday.create_background_job_for_workday_generation_after_install",
	"hr_addon.hr_addon.hrms_overtime.sync_hrms_overtime_switches",
	"hr_addon.permissions.restrict_reports",
]

fixtures = [
	{"dt": "Custom Field", "filters": [
		["module", "=", "HR Addon"]
	]},
    {
        "dt": "DocType Link",
        "filters": [
            ["parenttype", "=", "DocType"],
            ["parent", "in", ["Employee","Attendance"]],
        ]
    },
]
doctype_js = {
	"HR Settings" : "public/js/hr_settings.js",
	"Employee": "public/js/employee.js",
	"Leave Application": "public/js/leave_application.js",
	"Attendance": "public/js/attendance.js",
}

required_apps = ["hrms"]

doc_events = {
	"Employee": {
		"validate": "hr_addon.hr_addon.time_tracking.only_hr_changes_time_tracking",
		"on_update": "hr_addon.events.employee.on_employee_update",
	},
	"Department": {
		"on_update": "hr_addon.events.employee.on_department_update",
	},
	"Timesheet": {
		"before_validate": "hr_addon.api.project_time.keep_project_hours_internal",
	},
	"Leave Application": {
		"before_validate": "hr_addon.hr_addon.overtime_requests.refuse_time_off_for_overtime",
		"validate": "hr_addon.events.leave_application.validate_leave_application",
		"on_change": [
			"hr_addon.hr_addon.doctype.hr_addon_settings.hr_addon_settings.export_calendar",
			"hr_addon.api.team_calendar.clear_team_today_cache",
			"hr_addon.outlook.sync.on_request_change",
		],
		"on_cancel": [
			"hr_addon.hr_addon.doctype.hr_addon_settings.hr_addon_settings.export_calendar",
			"hr_addon.events.leave_application.restore_overtime_on_leave_cancel",
		],
		"on_submit": "hr_addon.events.leave_application.reduce_overtime_on_leave_submit",
		"on_trash": "hr_addon.api.team_calendar.clear_team_today_cache",
	},
	"Attendance Request": {
		"on_change": "hr_addon.api.team_calendar.clear_team_today_cache",
		"on_trash": "hr_addon.api.team_calendar.clear_team_today_cache",
	},
	"Employee Checkin": {
		"validate": "hr_addon.hr_addon.time_tracking.refuse_checkin_without_time_tracking",
		"on_update": "hr_addon.events.employee_checkin.enqueue_workday_sync",
		"on_trash": "hr_addon.events.employee_checkin.enqueue_workday_sync",
	},
	"Attendance": {
		"on_submit": "hr_addon.events.attendance.create_overtime_ledger_entry_on_attendance_submit",
		"on_cancel": [
			"hr_addon.events.attendance.cancel_overtime_ledger_entry_on_attendance_cancel",
			"hr_addon.events.attendance.clear_workday_reference_on_attendance_trash",
		],
		"on_trash": "hr_addon.events.attendance.clear_workday_reference_on_attendance_trash",
	},
	"Overtime Ledger Entry": {
		"after_insert": "hr_addon.events.overtime_ledger.after_insert_overtime_ledger_entry",
	},
	# New requests for overtime follow the two switches in HR Addon Settings, like the leave above.
	"Compensatory Leave Request": {
		"before_insert": "hr_addon.hr_addon.overtime_requests.refuse_time_off_for_overtime",
	},
	**dict.fromkeys(
		("Overtime Payout", "Overtime Slip"),
		{"before_insert": "hr_addon.hr_addon.overtime_requests.refuse_overtime_payout"},
	),
	# Like a Leave Application: a draft can also be changed to leave that was given for overtime.
	"Leave Encashment": {
		"before_validate": "hr_addon.hr_addon.overtime_requests.refuse_overtime_payout",
	},
}

# Outside HR, a user sees their own records and those they approve. The rules are in permissions.py.
permission_query_conditions = {
	"Employee": "hr_addon.permissions.employee_query",
	**dict.fromkeys(_EMPLOYEE_DOCUMENTS, "hr_addon.permissions.employee_document_query"),
	# Comments, attachments, e-mails and tags of these records. Added to the rule Frappe has for each.
	**dict.fromkeys(_SIDE_RECORDS, "hr_addon.permissions.side_record_query"),
}

has_permission = {
	"Employee": "hr_addon.permissions.has_employee_permission",
	**dict.fromkeys(_EMPLOYEE_DOCUMENTS, "hr_addon.permissions.has_employee_document_permission"),
}

scheduler_events = {
	"yearly": [
		"hr_addon.hr_addon.doctype.weekly_working_hours.weekly_working_hours.set_from_to_dates",
	],
	"daily": [
		"hr_addon.hr_addon.doctype.hr_addon_settings.hr_addon_settings.send_work_anniversary_notification",
		"hr_addon.hr_addon.doctype.hr_addon_settings.hr_addon_settings.repost_all_overtime_ledger_entries",
		"hr_addon.outlook.sync.sync_all",
	],
	"hourly": [
		"hr_addon.outlook.sync.retry_failed",
	],
}

override_whitelisted_methods = {
	# The leave form of the HR app offers no leave type that HR Addon Settings has switched off.
	"hrms.api.get_leave_types": "hr_addon.api.my_requests.get_leave_types",
	# Frappe answers with the tagged records of a document type without asking who sees them.
	"frappe.desk.doctype.tag.tag.get_tagged_docs": "hr_addon.permissions.get_tagged_docs",
}

override_doctype_class = {
	"Leave Application": "hr_addon.overrides.custom_leave_application.HrAddonLeaveApplication",
	"Attendance Request": "hr_addon.overrides.custom_attendance_request.HrAddonAttendanceRequest",
}