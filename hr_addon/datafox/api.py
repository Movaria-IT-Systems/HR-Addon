import hmac
import ipaddress
import re
from datetime import datetime, timedelta

import frappe
from frappe.utils import cint, now_datetime, getdate
from frappe.utils.password import get_decrypted_password
from werkzeug.wrappers import Response

from hr_addon.hr_addon.time_tracking import tracks_time

DEFAULT_MAX_CLOCK_SKEW_MINUTES = 15
SECRET_HEADER = "X-Datafox-Token"
SECRET_PARAM = "token"


def _logger():
    return frappe.logger("hr_addon.datafox")


def _reply(message, status=400):
    return Response(f"df_api=1&df_msg='{message}'", status=status, content_type="text/plain")


def _configured_secret():
    secret = get_decrypted_password(
        "HR Addon Settings", "HR Addon Settings", "datafox_secret", raise_exception=False
    )
    return secret or frappe.conf.get("datafox_secret")


def _report_missing_secret():
    """Every refused punch is logged to the file log, the Error Log gets one entry per hour."""
    _logger().error("Datafox punch refused: no Datafox Secret in HR Addon Settings or site_config.")
    cache = frappe.cache
    key = "hr_addon:datafox:missing-secret-reported"
    if cache.get_value(key, expires=True):
        return
    cache.set_value(key, 1, expires_in_sec=3600)
    # Deferred: a GET request is rolled back at its end.
    frappe.log_error(
        title="Datafox: no secret configured",
        message="Punches from the Datafox terminal are refused until HR Addon Settings > "
        "Check-ins > Datafox Secret (or datafox_secret in site_config.json) is set.",
        defer_insert=True,
    )


def _ip_allowed(allowed, ip):
    entries = [entry.strip() for entry in re.split(r"[\s,]+", allowed or "") if entry.strip()]
    if not entries:
        return True
    try:
        address = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    for entry in entries:
        try:
            if address in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def _authorized(kwargs):
    """None when the request may book a punch, otherwise the refusal Response."""
    secret = _configured_secret()
    if not secret:
        _report_missing_secret()
        return _reply("Terminal not authorized", status=403)

    request = getattr(frappe.local, "request", None)
    ip = getattr(frappe.local, "request_ip", None)
    sent = (request.headers.get(SECRET_HEADER) if request else None) or kwargs.get(SECRET_PARAM)
    if not isinstance(sent, str) or not hmac.compare_digest(sent.encode(), secret.encode()):
        _logger().warning(f"Datafox punch refused: wrong or missing secret from {ip}")
        return _reply("Terminal not authorized", status=403)

    allowed = frappe.db.get_single_value("HR Addon Settings", "datafox_allowed_ips")
    if not _ip_allowed(allowed, ip):
        _logger().warning(f"Datafox punch refused: {ip} is not in Datafox Allowed IPs")
        return _reply("Terminal not authorized", status=403)
    return None


def max_clock_skew():
    minutes = cint(frappe.db.get_single_value("HR Addon Settings", "datafox_max_clock_skew_minutes"))
    return timedelta(minutes=minutes or DEFAULT_MAX_CLOCK_SKEW_MINUTES)


def punch_time(scan_time, now=None):
    """The time to store, or None when the terminal clock is too far from the server's.

    A terminal running a little ahead is stored at the server's now, as live punches from the app.
    """
    scan_datetime = datetime.strptime(scan_time, "%Y-%m-%dT%H:%M:%S")
    now = (now or now_datetime()).replace(microsecond=0)
    skew = max_clock_skew()
    if abs(scan_datetime - now) > skew:
        return None
    return min(scan_datetime, now)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def handle_rfid_scan(**kwargs):
    """Handle incoming Datafox RFID scan requests"""

    refused = _authorized(kwargs)
    if refused:
        return refused

    # Validate mandatory parameters
    if not all(k in kwargs for k in ['df_col_Ausweis_NR', 'df_col_Datum']):
        return _reply("Missing required parameters: df_col_Ausweis_NR and df_col_Datum")

    badge_id = kwargs.get('df_col_Ausweis_NR')
    scan_time = kwargs.get('df_col_Datum')
    device_id = kwargs.get('df_col_df_serial') or 'Unknown Device'
    log_direction = kwargs.get('df_col_Kennung') # 'K' for IN, 'G' for OUT

    # Values must be plain text: a list such as ["like", "%"] would become a filter.
    if not all(isinstance(value, str) for value in (badge_id, scan_time, device_id)):
        return _reply("Invalid parameters")
    badge_id = badge_id.strip()
    if not badge_id or len(badge_id) > 140:
        return _reply("Invalid badge number")

    try:
        try:
            scan_datetime = punch_time(scan_time)
        except ValueError:
            return _reply("Invalid date")
        if not scan_datetime:
            _logger().warning(f"Datafox punch refused: {scan_time} is too far from the server time")
            return _reply("Terminal clock is wrong. Please report.")

        Employee = frappe.qb.DocType("Employee")
        rows = (
            frappe.qb.from_(Employee)
            .select(Employee.name, Employee.employee_name)
            .where(Employee.attendance_device_id == badge_id)
            .where(Employee.status == "Active")
            .limit(1)
        ).run(as_dict=True)
        employee = rows[0] if rows else None

        if not employee:
            _logger().info(f"Datafox punch refused: no active employee with badge {badge_id}")
            return _reply("Employee not found")
        if not tracks_time(employee.name):
            return _reply("Time tracking is off for you")

        # Convert Kennung to log_type
        log_type = "IN" if str(log_direction).upper() == "K" else "OUT"

        # Check for existing checkin with same time and log_type
        existing = frappe.db.exists("Employee Checkin", {
            "employee": employee.name,
            "time": scan_datetime,
            "log_type": log_type
        })

        if existing:
            return _reply(f"{log_type} already recorded at {scan_datetime}")

        # Save new Employee Checkin
        doc = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": employee.name,
            "employee_name": employee.employee_name,
            "log_type": log_type,
            "time": scan_datetime,
            "device_id": device_id[:140]
        })
        doc.insert(ignore_permissions=True)
        frappe.db.commit()

        # Success response
        current_time = now_datetime().strftime("%Y-%m-%dT%H:%M:%S")
        beep_code = 1 if log_type == "IN" else 2
        action_msg = 'Checked in' if log_type == 'IN' else 'Checked out'
        
        response_body = (f"df_api=1&df_time={current_time}&df_beep={beep_code}&df_msg='{action_msg}: {employee.employee_name}'")
        
        return Response(response_body, 
                      status=200, 
                      content_type="text/plain")

    except Exception as e:
        frappe.log_error(f"Datafox RFID Error: {str(e)}")
        return _reply("System error. Please report.")

def calculate_working_hours(check_in, check_out):
    """Calculate working hours between two time objects"""
    if not all([check_in, check_out]):
        return 0
        
    delta = datetime.combine(getdate(), check_out) - datetime.combine(getdate(), check_in)
    return delta.seconds / 3600  # Convert to hours
