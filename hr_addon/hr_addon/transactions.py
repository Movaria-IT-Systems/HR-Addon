# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""Commits from code that also runs inside a document hook."""

import frappe


def commit_unless_in_hook():
	"""Commit now where Frappe allows it. Returns whether it did.

	Up to Frappe 15 this always commits. Frappe 16 does not let a `doc_events`
	handler end the transaction: a commit there is ignored with a warning, and
	the request or job commits everything at its end. What was queued with
	`frappe.db.after_commit`, such as the overtime balance rebuild of
	`schedule_chain_rebuild`, then runs at that later commit.
	"""
	if getattr(frappe.db, "_disable_transaction_control", 0):
		return False
	frappe.db.commit()
	return True
