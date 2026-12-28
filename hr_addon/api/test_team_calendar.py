# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from erpnext.setup.doctype.employee.test_employee import make_employee
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from hr_addon.api.team_calendar import (
	_for_viewer,
	clear_team_today_cache,
	get_team_today,
	team_cell,
	team_today_rows,
)


def _day(status, **extra):
	return {"date": "2026-09-14", "status": status, "actual_working_hours": 0, **extra}


class TestTeamCell(FrappeTestCase):
	def test_worked_day(self):
		cell = team_cell(_day("Present", actual_working_hours=8.5))
		self.assertEqual(cell["kind"], "work")
		self.assertEqual(cell["hours"], 8.5)

	def test_illness_is_its_own_kind(self):
		leave = {"illness": True, "docstatus": 1, "leave_type": "Sick Leave"}
		cell = team_cell(_day("On Leave", leave=leave))
		self.assertEqual((cell["kind"], cell["pending"], cell["leave_type"]), ("sick", False, "Sick Leave"))

	def test_pending_vacation(self):
		leave = {"illness": False, "docstatus": 0, "leave_type": "Privilege Leave"}
		cell = team_cell(_day("Pending Leave", leave=leave))
		self.assertEqual((cell["kind"], cell["pending"]), ("leave", True))

	def test_home_office_wins_over_worked(self):
		cell = team_cell(_day("Present", home_office={"docstatus": 1, "half_day": False}))
		self.assertEqual(cell["kind"], "home")

	def test_holiday_wins_over_home_office(self):
		cell = team_cell(_day("Holiday", home_office={"docstatus": 1}))
		self.assertEqual(cell["kind"], "holiday")

	def test_own_cells_carry_the_request(self):
		leave = {"illness": False, "docstatus": 0, "leave_type": "Privilege Leave", "name": "HR-LAP-1"}
		self.assertIsNone(team_cell(_day("Pending Leave", leave=leave))["request"])
		own = team_cell(_day("Pending Leave", leave=leave), own=True)
		self.assertEqual(own["request"], {"kind": "leave", "name": "HR-LAP-1"})

	def test_missing_open_and_free(self):
		self.assertEqual(team_cell(_day("Missing"))["kind"], "missing")
		self.assertEqual(team_cell(_day("Open"))["kind"], "open")
		self.assertEqual(team_cell(_day("Off"))["kind"], "free")
		self.assertEqual(team_cell(_day("Not Workday"))["kind"], "free")

	def test_colleague_sees_sick_leave_only_as_absent(self):
		leave = {"illness": True, "docstatus": 1, "leave_type": "Sick Leave"}
		cell = team_cell(_day("On Leave", leave=leave), leave_detail=False)
		self.assertEqual((cell["kind"], cell["leave_type"]), ("absent", None))

	def test_colleague_vacation_looks_the_same_as_sickness(self):
		leave = {"illness": False, "docstatus": 0, "leave_type": "Privilege Leave"}
		cell = team_cell(_day("Pending Leave", leave=leave), leave_detail=False)
		self.assertEqual((cell["kind"], cell["leave_type"], cell["pending"]), ("absent", None, True))

	def test_colleague_hours_are_hidden(self):
		cell = team_cell(_day("Present", actual_working_hours=8.5), hours=False)
		self.assertEqual((cell["kind"], cell["hours"]), ("work", 0))

	def test_colleague_cannot_tell_a_forgotten_checkin(self):
		worked = team_cell(_day("Present", actual_working_hours=8.5), leave_detail=False, hours=False)
		missing = team_cell(_day("Missing"), leave_detail=False, hours=False)
		self.assertEqual(worked, missing)


class TestTeamToday(FrappeTestCase):
	def test_viewer_without_detail_gets_absent(self):
		row = {"employee": "HR-EMP-2", "employee_name": "B", "kind": "sick", "pending": False}
		self.assertEqual(_for_viewer(row, "HR-EMP-1", set())["kind"], "absent")

	def test_own_row_and_approver_keep_the_kind(self):
		row = {"employee": "HR-EMP-2", "employee_name": "B", "kind": "sick", "pending": False}
		self.assertEqual(_for_viewer(row, "HR-EMP-2", set())["kind"], "sick")
		self.assertTrue(_for_viewer(row, "HR-EMP-2", set())["is_me"])
		self.assertEqual(_for_viewer(row, "HR-EMP-1", {"HR-EMP-2"})["kind"], "sick")
		self.assertEqual(_for_viewer(row, "HR-EMP-1", None)["kind"], "sick")

	def test_home_office_is_shown_to_everyone(self):
		row = {"employee": "HR-EMP-2", "employee_name": "B", "kind": "home", "pending": False}
		self.assertEqual(_for_viewer(row, "HR-EMP-1", set())["kind"], "home")

	@patch("hr_addon.api.team_calendar.leave_detail_scope", return_value=set())
	@patch("hr_addon.api.team_calendar.team_today_rows")
	@patch("hr_addon.api.team_calendar._current_employee", return_value="HR-EMP-1")
	def test_rows_are_cached_per_company_and_day(self, _me, rows, _scope):
		rows.return_value = {
			"away": [{"employee": "HR-EMP-2", "employee_name": "B", "kind": "sick", "pending": False}],
			"upcoming": [],
		}
		clear_team_today_cache()
		with patch("hr_addon.api.team_calendar.frappe.db.get_value", return_value="Movaria"):
			first = get_team_today()
			second = get_team_today()
		clear_team_today_cache()
		self.assertEqual(rows.call_count, 1)
		self.assertEqual(first["away"][0]["kind"], "absent")
		self.assertEqual(first, second)

	def test_rows_query_runs_on_real_data(self):
		frappe.flags.in_import = True
		try:
			make_employee("team_today_rows@test.local", company="_Test Company")
		finally:
			frappe.flags.in_import = False
		data = team_today_rows("_Test Company", getdate())
		self.assertLessEqual(len(data["upcoming"]), 5)
		for row in data["away"]:
			self.assertIn(row["kind"], ("leave", "sick", "home"))
