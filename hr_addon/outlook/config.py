# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""The Outlook tab of HR Addon Settings, as the sync needs it."""

from dataclasses import dataclass
from datetime import date, time

import frappe
from frappe.utils import cint, get_time, getdate

SETTINGS = "HR Addon Settings"
DEFAULT_TIME_ZONE = "W. Europe Standard Time"


class NotConfigured(Exception):
	pass


@dataclass(frozen=True)
class Config:
	tenant_id: str
	client_id: str
	start_date: date
	time_zone: str
	vacation_type: str
	home_office: bool
	morning_start: time
	midday: time
	afternoon_end: time


def _time(value, default):
	# A Time field comes as timedelta, text or None. Midnight is a value, not empty.
	return get_time(default if value in (None, "") else value)


def read_config(settings=None):
	settings = settings or frappe.get_single(SETTINGS)
	return Config(
		tenant_id=(settings.get("outlook_tenant_id") or "").strip(),
		client_id=(settings.get("outlook_client_id") or "").strip(),
		start_date=getdate(settings.get("outlook_start_date")),
		time_zone=(settings.get("outlook_time_zone") or DEFAULT_TIME_ZONE).strip(),
		vacation_type=settings.get("outlook_vacation_type") or "",
		home_office=bool(cint(settings.get("outlook_home_office"))),
		morning_start=_time(settings.get("outlook_morning_start"), "08:00:00"),
		midday=_time(settings.get("outlook_midday"), "12:00:00"),
		afternoon_end=_time(settings.get("outlook_afternoon_end"), "17:00:00"),
	)


def client_secret():
	return frappe.get_single(SETTINGS).get_password("outlook_client_secret", raise_exception=False)


def is_enabled(settings=None):
	"""Switched on, and on this site.

	A copy of the site, for tests or a rehearsal, brings the switch and the secret along.
	It must not write into the calendars of real people.
	"""
	settings = settings or frappe.get_cached_doc(SETTINGS)
	return bool(cint(settings.get("outlook_enabled"))) and settings.get("outlook_site") == frappe.local.site
