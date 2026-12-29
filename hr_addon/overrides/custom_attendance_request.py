# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import getdate
from hrms.hr.doctype.attendance_request.attendance_request import AttendanceRequest
from hrms.hr.utils import validate_date_range_length

from hr_addon.hr_addon.leave_days import home_office_days, is_zero_hour_day
from hr_addon.hr_addon.planned_days import (
	approved_leave,
	dates_text,
	refresh_workdays,
	restore_leave_attendance,
	waiting_vacation,
)


class HrAddonAttendanceRequest(AttendanceRequest):
	"""Home office requests follow the weekly working hours, like leave does."""

	def validate(self):
		if self._is_home_office():
			self._validate_home_office_days()
		super().validate()

	def _is_home_office(self):
		return self.reason == "Work From Home"

	def _validate_home_office_days(self):
		if not (self.employee and self.from_date and self.to_date):
			return
		if getdate(self.to_date) < getdate(self.from_date):
			return
		validate_date_range_length(self.from_date, self.to_date)

		days = home_office_days(
			self.employee,
			self.from_date,
			self.to_date,
			self.half_day,
			self.half_day_date,
			include_holidays=bool(self.include_holidays),
		)
		if not days:
			if self.include_holidays:
				return
			frappe.throw(_("There is no working day in this period, so there is nothing to request."))

		leave = approved_leave(self.employee, self.from_date, self.to_date)
		if self.docstatus == 0:
			waiting = waiting_vacation(self.employee, self.from_date, self.to_date)
			taken = [
				day
				for day, part in days.items()
				if waiting.get(day) and part + waiting[day] + leave.get(day, 0) > 1
			]
			if taken:
				frappe.throw(
					_("Vacation is already requested for {0}. Change or withdraw it first.").format(
						dates_text(taken)
					)
				)

		if all(part + leave.get(day, 0) > 1 for day, part in days.items()):
			frappe.throw(_("Leave is already approved for {0}.").format(dates_text(days)))

	def should_mark_attendance(self, attendance_date):
		if (
			self._is_home_office()
			and not self.include_holidays
			and is_zero_hour_day(self.employee, attendance_date)
		):
			return False
		return super().should_mark_attendance(attendance_date)

	def status_unchanged(self, attendance_date):
		"""Half a day of leave leaves the other half for this request."""
		if not super().status_unchanged(attendance_date):
			return False
		attendance = self.get_attendance_doc(attendance_date)
		return not (
			attendance.status == "Half Day"
			and attendance.leave_application
			and attendance.attendance_request != self.name
		)

	def on_cancel(self):
		super().on_cancel()
		restore_leave_attendance(self.employee, self.from_date, self.to_date)
		refresh_workdays(self.employee, self.from_date, self.to_date)
