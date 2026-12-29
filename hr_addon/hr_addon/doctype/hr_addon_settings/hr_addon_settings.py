# Copyright (c) 2022, phamos.eu and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe, os
from frappe.model.document import Document
from frappe import _
from frappe.utils.data import date_diff
from frappe.utils import getdate, today, comma_sep, date_diff, flt, add_days, formatdate
from frappe.core.doctype.role.role import get_info_based_on_role
from frappe.query_builder import DocType
from icalendar import Event, Calendar
from hr_addon.hr_addon.doctype.workday.workday import create_background_job_for_workday_generation
from math import inf


OUTLOOK_TIMES = ("outlook_morning_start", "outlook_midday", "outlook_afternoon_end")
# A change of one of these can change what belongs in the calendars.
OUTLOOK_FIELDS = (
	"outlook_enabled",
	"outlook_site",
	"outlook_start_date",
	"outlook_home_office",
	"outlook_vacation_type",
	"outlook_time_zone",
	"outlook_tenant_id",
	"outlook_client_id",
	"outlook_client_secret",
	*OUTLOOK_TIMES,
)


class HRAddonSettings(Document):
	def before_save(self):
		# remove the old ics file
		old_doc = self.get_doc_before_save()
		if old_doc and (
			old_doc.name_of_calendar_export_ics_file != self.name_of_calendar_export_ics_file
			or old_doc.ics_folder_path != self.ics_folder_path
		):
			old_path = ics_file_path(old_doc.name_of_calendar_export_ics_file, old_doc.ics_folder_path)
			if old_path and os.path.exists(old_path):
				os.remove(old_path)

		remove_public_ics_files(self.name_of_calendar_export_ics_file)
		if old_doc:
			remove_public_ics_files(old_doc.name_of_calendar_export_ics_file)

	def validate(self):
		self.set_default_minimum_break_rules()
		self.create_background_job_if_not_exists()
		self.validate_minimum_break_rules()
		self.validate_ics_export()
		self.validate_outlook()

	def on_update(self):
		self.sync_outlook()
		from hr_addon.hr_addon.hrms_overtime import sync_hrms_overtime_switches

		sync_hrms_overtime_switches()

	def validate_outlook(self):
		from hr_addon.api.employee_app import _looks_like_illness
		from hr_addon.outlook.config import read_config

		# New code can run before the migration has added the fields.
		if not self.meta.has_field("outlook_enabled"):
			return
		if self.outlook_vacation_type and _looks_like_illness(self.outlook_vacation_type):
			frappe.throw(_("Choose the leave type for vacation. Sick leave must not be named in Outlook."))
		if self.outlook_enabled and self.outlook_site and self.outlook_site != frappe.local.site:
			# A copy of another site. Saving something else must not start writing to real calendars.
			self.outlook_enabled = 0
			frappe.msgprint(
				_("Outlook was turned on for the site {0}, so it is off here.").format(self.outlook_site)
			)
		self.outlook_site = frappe.local.site if self.outlook_enabled else None
		if not self.outlook_enabled:
			return
		secret = self.outlook_client_secret
		# Saving replaces a new secret by asterisks before on_update can compare it.
		self.flags.outlook_secret_changed = bool(secret) and not self.is_dummy_password(secret)
		if not (
			self.outlook_start_date
			and self.outlook_vacation_type
			and self.outlook_tenant_id
			and self.outlook_client_id
			and (secret or self.get_password("outlook_client_secret", raise_exception=False))
		):
			frappe.throw(
				_(
					"Outlook needs a start date, the vacation leave type, the tenant ID, the client ID and the client secret."
				)
			)
		config = read_config(self)
		if not config.morning_start < config.midday < config.afternoon_end:
			frappe.throw(_("The half days for Outlook must be in order: morning start, midday, afternoon end."))

	def sync_outlook(self):
		if not self.get("outlook_enabled"):
			return
		before = self.get_doc_before_save()
		if self.flags.outlook_secret_changed:
			before = None
		if before and all(before.get(field) == self.get(field) for field in OUTLOOK_FIELDS):
			return
		frappe.enqueue("hr_addon.outlook.sync.sync_all", enqueue_after_commit=True)

	def validate_ics_export(self):
		if self.ics_folder_path and is_public_path(self.ics_folder_path):
			frappe.throw(
				_("The ICS folder must not be inside a public folder: everyone could download the leave calendar.")
			)
		if self.name_of_calendar_export_ics_file and not ics_file_name(self.name_of_calendar_export_ics_file):
			frappe.throw(
				_("The ICS file name must be a plain file name without a path, for example Urlaubskalender.")
			)

	def set_default_minimum_break_rules(self):
		"""Seed default break-rule rows when table is empty."""
		if self.minimum_break_rule:
			return

		default_rules = [
			{"from_hours": 0, "to_hours": 6, "minimum_break_minutes": 0},
			{"from_hours": 6, "to_hours": 9, "minimum_break_minutes": 30},
			{"from_hours": 9, "to_hours": 100, "minimum_break_minutes": 45},
		]
		for rule in default_rules:
			self.append("minimum_break_rule", rule)
     
	def validate_minimum_break_rules(self):
		rules = sorted(
			(self.minimum_break_rule or []),
			key=lambda row: (
				flt(row.from_hours or 0),
				flt(row.to_hours) if row.to_hours is not None else inf,
			),
		)

		if not rules:
			return

		prev_to = None
		for index, row in enumerate(rules, start=1):
			from_hours = flt(row.from_hours)
			to_hours = flt(row.to_hours) if row.to_hours is not None else None

			if from_hours < 0:
				frappe.throw(_("Row {0}: Hours cannot be negative.").format(index))
			if to_hours is not None and to_hours < 0:
				frappe.throw(_("Row {0}: Hours cannot be negative.").format(index))

			if to_hours is not None and to_hours <= from_hours:
				frappe.throw(
					_("Row {0}: To Hours must be greater than From Hours.").format(index)
				)

			if index == 1 and from_hours != 0:
				frappe.throw(_("Row 1: The first rule must start from 0 hours."))

			if prev_to is not None and from_hours < prev_to:
				frappe.throw(
					_(
						"Row {0}: Rule overlaps with the previous range. "
						"Example of invalid overlap: 0-6 and 3-5."
					).format(index)
				)

			# Open-ended rules (blank To Hours) must be last.
			if to_hours is None and index != len(rules):
				frappe.throw(
					_("Row {0}: Open-ended rule (blank To Hours) must be the last row.").format(index)
				)

			prev_to = to_hours

	def create_background_job_if_not_exists(self):
		create_background_job_for_workday_generation(self)

def ics_file_name(name):
	"""`<name>.ics`, or None when the name is empty, hidden or contains a path."""
	name = (name or "").strip()
	if name.lower().endswith(".ics"):
		name = name[:-4]
	if not name or name.startswith(".") or os.path.basename(name) != name or "\\" in name:
		return None
	return f"{name}.ics"


def is_public_path(path):
	"""True for a folder the web server hands out: sites/<site>/public or sites/assets."""
	sites = os.path.realpath(frappe.utils.get_bench_path() + "/sites")
	target = os.path.realpath(os.path.join(sites, path))
	if os.path.commonpath([sites, target]) != sites:
		return False
	parts = os.path.relpath(target, sites).split(os.sep)
	return parts[0] == "assets" or (len(parts) > 1 and parts[1] == "public")


def ics_file_path(name=None, folder=None, settings=None):
	"""Where the leave calendar is written. None means the export is off or refused."""
	if settings:
		name, folder = settings.name_of_calendar_export_ics_file, settings.ics_folder_path
	file_name = ics_file_name(name)
	if not file_name:
		return None
	folder = (folder or "").strip() or frappe.get_site_path("private", "files")
	if is_public_path(folder):
		frappe.logger("hr_addon").warning(
			f"Leave calendar not written: ICS folder {folder} is inside a public folder."
		)
		return None
	return os.path.join(folder, file_name)


def remove_public_ics_files(name=None):
	"""Delete leave calendars an older version left in the site's public files."""
	public_files = frappe.get_site_path("public", "files")
	for file_name in {".ics", "Urlaubskalender.ics", ics_file_name(name)}:
		path = os.path.join(public_files, file_name) if file_name else None
		if path and os.path.isfile(path):
			os.remove(path)


@frappe.whitelist()
def download_ics_file():
	from hr_addon.api.access import HR_ADMIN_ROLES

	frappe.only_for(HR_ADMIN_ROLES)
	file_name = ics_file_path(settings=frappe.get_single("HR Addon Settings"))
	if not file_name:
		frappe.throw(_("Set a file name for the calendar export first."))

	if os.path.exists(file_name):
		with open(file_name, 'r') as file:
			file_content = file.read()
		return file_content
	else:
		frappe.throw(f"File '{file_name}' not found.")


# ----------------------------------------------------------------------
# WORK ANNIVERSARY REMINDERS SEND TO EMPLOYEES LIST IN HR-ADDON-SETTINGS
# ----------------------------------------------------------------------
def send_work_anniversary_notification():
    hr_addon_settings = frappe.get_single("HR Addon Settings")
    if not hr_addon_settings.enable_work_anniversaries_notification:
        return
    
    """
        Sending email to employees set in HR Addon Settings field anniversary_notification_email_list.
        Filtering recipient employees from just in case employees inactive at some later point in time.
    """
    Employee = DocType("Employee")
    EmployeeItem = DocType("Employee Item")
    emp_email_list = (
        frappe.qb.from_(Employee)
        .join(EmployeeItem)
        .on(Employee.name == EmployeeItem.employee)
        .where(
            (Employee.status == "Active") &
            (EmployeeItem.parent == "HR Addon Settings") &
            (EmployeeItem.parentfield == "anniversary_notification_email_list")
        )
        .select(Employee.name, Employee.user_id, Employee.personal_email, Employee.company_email, Employee.company)
    ).run(as_dict=True)

    recipients = []
    for employee in emp_email_list:
        employee_email = employee.get("user_id") or employee.get("personal_email") or employee.get("company_email")
        if employee_email:
            recipients.append({"employee_email": employee_email, "company": employee.company})

    joining_date = today()
    employees_joined_today = get_employees_having_an_event_on_given_date("work_anniversary", joining_date)
    send_work_anniversary_reminder(employees_joined_today, recipients, joining_date)

    """
        Sending email to specified employees with Role in HR Addon Settings field anniversary_notification_email_recipient_role
    """
    email_recipient_role = hr_addon_settings.anniversary_notification_email_recipient_role
    notification_x_days_before = hr_addon_settings.notification_x_days_before
    joining_date = frappe.utils.add_days(today(), notification_x_days_before)
    employees_joined_seven_days_later = get_employees_having_an_event_on_given_date("work_anniversary", joining_date)
    if email_recipient_role:
        role_email_recipients = []
        users_with_role = get_info_based_on_role(email_recipient_role, field="email")
        for user in users_with_role:
            user_data = frappe.get_cached_value("Employee", {"user_id": user, "status": "Active"}, ["company"], as_dict=True)
            if user_data:
                role_email_recipients.extend([{"employee_email": user, "company": user_data.get("company")}])
            else:
                # TODO: if user not found in employee, then what?
                pass

        send_work_anniversary_reminder(employees_joined_seven_days_later, role_email_recipients, joining_date)

    """
        Sending email to specified employee leave approvers if HR Addon Settings field 
        enable_work_anniversaries_notification_for_leave_approvers is checked
    """
    if int(hr_addon_settings.enable_work_anniversaries_notification_for_leave_approvers):
        leave_approvers_email_list = {}
        for company, anniversary_persons in employees_joined_seven_days_later.items():
            leave_approvers_email_list.setdefault(company, {"leave_approver_missing": [], "leave_approver_not_active": []})
            for anniversary_person in anniversary_persons:
                leave_approver = anniversary_person.get("leave_approver")
                if leave_approver:
                    if frappe.db.exists("Employee", {"user_id": leave_approver, "status": "Active"}):
                        approver_key = leave_approver
                    else:
                        approver_key = "leave_approver_not_active"

                else:
                    approver_key = "leave_approver_missing"

                leave_approvers_email_list[company].setdefault(approver_key, [])
                leave_approvers_email_list[company][approver_key].append(anniversary_person)

        for company, leave_approvers_email_list_by_company in leave_approvers_email_list.items():
            for leave_approver, anniversary_persons in leave_approvers_email_list_by_company.items():
                if leave_approver not in ["leave_approver_missing", "leave_approver_not_active"]:
                    reminder_text, message = get_work_anniversary_reminder_text_and_message(anniversary_persons, joining_date)
                    send_emails(leave_approver, reminder_text, anniversary_persons, message)


def send_work_anniversary_reminder(employees_joined_today, recipients, joining_date):
    for company, anniversary_persons in employees_joined_today.items():
        reminder_text, message = get_work_anniversary_reminder_text_and_message(anniversary_persons, joining_date)
        recipients_by_company = [d.get('employee_email') for d in recipients if d.get('company') == company ]
        if recipients_by_company:
            send_emails(recipients_by_company, reminder_text, anniversary_persons, message)


def get_employees_having_an_event_on_given_date(event_type, date):
    """Get all employee who have `event_type` on specific_date
    & group them based on their company. `event_type`
    can be `birthday` or `work_anniversary`"""

    from collections import defaultdict

    # Set column based on event type
    if event_type == "birthday":
        condition_column = "date_of_birth"
    elif event_type == "work_anniversary":
        condition_column = "date_of_joining"
    else:
        return

    employees_born_on_given_date = frappe.db.sql("""
            SELECT `personal_email`, `company`, `company_email`, `user_id`, `employee_name` AS 'name', `leave_approver`, `image`, `date_of_joining`
            FROM `tabEmployee`
            WHERE
                DAY({0}) = DAY(%(date)s)
            AND
                MONTH({0}) = MONTH(%(date)s)
            AND
                YEAR({0}) < YEAR(%(date)s)
            AND
                `status` = 'Active'
        """.format(condition_column), {"date": date}, as_dict=1
    )
    grouped_employees = defaultdict(lambda: [])

    for employee_doc in employees_born_on_given_date:
        grouped_employees[employee_doc.get("company")].append(employee_doc)

    return grouped_employees


def get_work_anniversary_reminder_text_and_message(anniversary_persons, joining_date):
    today_date = today()
    if joining_date == today_date:
        days_alias = "Today"
        completed = "completed"

    elif joining_date > today_date:
        days_alias = "{0} days later".format(date_diff(joining_date, today_date))
        completed = "will complete"

    if len(anniversary_persons) == 1:
        anniversary_person = anniversary_persons[0]["name"]
        persons_name = anniversary_person
        # Number of years completed at the company (use anniversary date's year for advance notifications)
        completed_years = getdate(joining_date).year - anniversary_persons[0]["date_of_joining"].year
        anniversary_person += f" {completed} {get_pluralized_years(completed_years)}"
    else:
        person_names_with_years = []
        names = []
        for person in anniversary_persons:
            person_text = person["name"]
            names.append(person_text)
            # Number of years completed at the company (use anniversary date's year for advance notifications)
            completed_years = getdate(joining_date).year - person["date_of_joining"].year
            person_text += f" {completed} {get_pluralized_years(completed_years)}"
            person_names_with_years.append(person_text)

        # converts ["Jim", "Rim", "Dim"] to Jim, Rim & Dim
        anniversary_person = comma_sep(person_names_with_years, frappe._("{0} & {1}"), False)
        persons_name = comma_sep(names, frappe._("{0} & {1}"), False)

    reminder_text = _("{0} {1} at our Company! 🎉").format(days_alias, anniversary_person)
    message = _("A friendly reminder of an important date for our team.")
    message += "<br>"
    message += _("Everyone, let’s congratulate {0} on their work anniversary!").format(persons_name)

    return reminder_text, message


def send_emails(recipients, reminder_text, anniversary_persons, message):
    frappe.sendmail(
        recipients=recipients,
        subject=_("Work Anniversary Reminder"),
        template="anniversary_reminder",
        args=dict(
            reminder_text=reminder_text,
            anniversary_persons=anniversary_persons,
            message=message,
        ),
        header=_("Work Anniversary Reminder"),
    )


def get_pluralized_years(years):
    if years == 1:
        return "1 year"
    return f"{years} years"


def generate_leave_ical_file(leave_applications):
    cal = Calendar()

    for leave_application in leave_applications:
        event = Event()

        # Extract data from the Leave Application document
        start_date = leave_application.get('from_date')
        end_date = leave_application.get('to_date')
        end_date += frappe.utils.datetime.timedelta(days=1)
        employee_name = leave_application.get('employee_name')

        uid = leave_application.name
        if uid.count("-") == 4 and uid.find("CANCELLED") < 0:
            uid = uid[:-2]

        event.add('dtstart', start_date)
        event.add('dtend', end_date)
        summary = ""
        if leave_application.get("cancelled"):
            summary = "CANCELLED - "
        # The calendar is shared outside HR: leave type and note can reveal an illness.
        event.add('summary', f'{summary}{employee_name} - Absent')
        event.add("uid", uid)

        cal.add_component(event)

    # Generate the iCalendar data
    ical_data = cal.to_ical()

    return ical_data

def export_calendar(doc, method=None):
    """
    This function is triggered when a Leave Application is created/changed/updated.
    """
    if doc.status == "Approved" or doc.status == "Cancelled":
        file_path = ics_file_path(settings=frappe.get_cached_doc("HR Addon Settings"))
        if not file_path:
            return

        leave_applications = frappe.get_all("Leave Application",
                        filters=[["status", "in", ["Approved", "Cancelled"]]],
                        fields=["name", "status", "from_date", "to_date", "employee_name", "amended_from"])

        index = 0
        for la in leave_applications:
            if la["status"] == "Cancelled":
                la["cancelled"] = False
                if la["name"] in [app["amended_from"] for app in leave_applications]:
                    del leave_applications[index]
                else:
                    la["cancelled"] = True
            index = index + 1

        ical_data = generate_leave_ical_file(leave_applications)
        create_file(file_path, ical_data)


def create_file(file_path, file_content):
    """Write the calendar to the path from ics_file_path."""
    try:
        with open(file_path, 'wb') as ical_file:
            ical_file.write(file_content)
    except OSError:
        # A missing or read-only folder must not block approving the leave.
        frappe.log_error(title="HR Addon: leave calendar export", message=frappe.get_traceback())


@frappe.whitelist(methods=["POST"])
def repost_all_overtime_ledger_entries(employees=None):
	"""Recalculate overtime balances after the frozen date for all or selected employees."""
	import json

	from hr_addon.api.access import HR_ADMIN_ROLES
	from hr_addon.events.overtime_ledger import is_overtime_ledger_enabled, rebuild_overtime_chain

	frappe.only_for(HR_ADMIN_ROLES)
	if not is_overtime_ledger_enabled():
		return _("Overtime Ledger feature is disabled in HR Addon Settings.")

	settings = frappe.get_single("HR Addon Settings")
	overtime_frozen = getattr(settings, "overtime_frozen", None)

	if overtime_frozen:
		from_date = add_days(getdate(overtime_frozen), 1)
	else:
		from_date = getdate("2000-01-01")

	selected = []
	if employees:
		if isinstance(employees, str):
			try:
				employees = json.loads(employees)
			except Exception:
				employees = [e.strip() for e in employees.split(",") if e.strip()]
		if isinstance(employees, (list, tuple)):
			selected = [e for e in employees if e]

	filters = {"is_cancelled": 0}
	if selected:
		filters["employee"] = ["in", selected]

	employees_with_oles = frappe.db.get_all(
		"Overtime Ledger Entry",
		fields=["employee"],
		distinct=True,
		filters=filters,
	)

	if not employees_with_oles:
		return _("No employees found with Overtime Ledger entries.")

	employee_count = len(employees_with_oles)

	for i, emp_data in enumerate(employees_with_oles):
		employee = emp_data.get("employee")
		if employee:
			rebuild_overtime_chain(employee, from_date, "00:00:00")
			frappe.publish_realtime(
				"progress",
				dict(
					progress=[i + 1, employee_count],
					title=_("Reposting Overtime Ledger Entries"),
					description=employee,
				),
				user=frappe.session.user,
			)

	frappe.db.commit()
	from_date_formatted = formatdate(from_date)

	if selected:
		return _(
			"Successfully reposted Overtime Ledger entries for {0} selected employee(s) starting from {1}."
		).format(employee_count, from_date_formatted)

	return _(
		"Successfully reposted Overtime Ledger entries for {0} employee(s) starting from {1}."
	).format(employee_count, from_date_formatted)
