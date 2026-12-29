# Copyright (c) 2026, phamos.eu and contributors
# For license information, please see license.txt

"""The few Microsoft Graph calls the absence calendar needs, as an application.

The application may read every appointment of the mailboxes it is allowed to use. This
client reads back only the ID of entries it wrote itself, and never asks for the content
of an appointment. Errors carry the status and Microsoft's error code, never a response body.
"""

import base64
import json
import time
from urllib.parse import quote

import frappe
import requests

from hr_addon.outlook.config import client_secret

GRAPH_ROOT = "https://graph.microsoft.com/v1.0"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
TOKEN_SAFETY_SECONDS = 300
TIMEOUT = (10, 30)
MAX_RETRIES = 3
MAX_WAIT = 30
# Marks our entries, so one can be found again when Microsoft's answer got lost.
MARK = "String {6f1b7a52-0c1e-4c0f-9d0a-3f6f0b8f2d41} Name HRAddonAbsence"


class GraphError(Exception):
	"""`unreachable`: no answer from Microsoft, or no token. The next call would fail as well."""

	def __init__(self, message, status=None, code=None, unreachable=False):
		super().__init__(message)
		self.status = status
		self.code = code
		self.unreachable = unreachable


def _http(method, url, **kwargs):
	"""The only place that talks to the network, so tests can replace it."""
	try:
		return requests.request(method, url, timeout=TIMEOUT, **kwargs)
	except requests.RequestException as error:
		# The text of the exception can hold the address with the mailbox, so only its type is kept.
		raise GraphError(f"Microsoft could not be reached ({type(error).__name__})", unreachable=True) from None


def _error(response, what):
	code = None
	try:
		code = response.json()["error"]
		code = code.get("code") if isinstance(code, dict) else code
	except Exception:
		pass
	return GraphError(f"{what}: HTTP {response.status_code} ({code or 'no code'})", response.status_code, code)


def _is_gone(response):
	"""Only this one entry is gone. Graph answers 404 also for a mailbox that is switched off or renamed."""
	return response.status_code == 404 and _error(response, "").code == "ErrorItemNotFound"


def _roles(token):
	"""The Microsoft Graph permissions given in Entra. Rights given in Exchange are not in the token."""
	try:
		body = token.split(".")[1]
		return set(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))).get("roles") or [])
	except Exception:
		return set()


class GraphCalendar:
	def __init__(self, config):
		self.config = config

	# ------------------------------------------------------------ token and request

	def _cache_key(self):
		return f"hr_addon:outlook_token:{self.config.tenant_id}:{self.config.client_id}"

	def _token(self, fresh=False):
		if not fresh:
			token = frappe.cache.get_value(self._cache_key(), expires=True)
			if token:
				return token
		secret = client_secret()
		if not (self.config.tenant_id and self.config.client_id and secret):
			raise GraphError("The Microsoft access is not set up in HR Addon Settings", unreachable=True)
		response = _http(
			"POST",
			TOKEN_URL.format(tenant=quote(self.config.tenant_id, safe="")),
			data={
				"client_id": self.config.client_id,
				"client_secret": secret,
				"grant_type": "client_credentials",
				"scope": "https://graph.microsoft.com/.default",
			},
		)
		if response.status_code != 200:
			error = _error(response, "Sign-in at Microsoft failed")
			error.unreachable = True
			raise error
		payload = response.json()
		seconds = int(payload.get("expires_in") or 3600) - TOKEN_SAFETY_SECONDS
		if seconds > 0:
			frappe.cache.set_value(self._cache_key(), payload["access_token"], expires_in_sec=seconds)
		return payload["access_token"]

	def _request(self, method, path, params=None, body=None):
		"""429 means Microsoft did nothing, so every call may be repeated. After 503 or 504 it
		may have been done, so creating is not repeated: the next run looks for the entry first."""
		renewed = False
		attempt = 0
		while True:
			response = _http(
				method,
				f"{GRAPH_ROOT}{path}",
				params=params,
				json=body,
				headers={
					"Authorization": f"Bearer {self._token(fresh=renewed)}",
					"Prefer": 'IdType="ImmutableId"',
				},
			)
			if response.status_code == 401 and not renewed:
				renewed = True
				continue
			repeat = response.status_code == 429 or (response.status_code in (503, 504) and method != "POST")
			if not repeat or attempt >= MAX_RETRIES:
				return response
			attempt += 1
			try:
				wait = float(response.headers.get("Retry-After") or 2**attempt)
			except ValueError:
				wait = 2**attempt
			time.sleep(min(max(wait, 0), MAX_WAIT))

	@staticmethod
	def _user(mailbox):
		return f"/users/{quote(mailbox, safe='@')}"

	# ------------------------------------------------------------ calls

	def check_access(self, mailbox):
		"""Signs in with the saved secret, also when an older token is still valid.

		Returns the calendar permissions given in Entra. They hold for every mailbox."""
		roles = {role for role in _roles(self._token(fresh=True)) if role.startswith("Calendars.")}
		response = self._request("GET", f"{self._user(mailbox)}/calendar", params={"$select": "id"})
		if response.status_code != 200:
			raise _error(response, "Calendar")
		return roles

	def create(self, mailbox, payload, mark):
		"""`mark` is the name of our record. Microsoft also uses it to recognise a repeated call."""
		response = self._request(
			"POST",
			f"{self._user(mailbox)}/calendar/events",
			body={
				**payload,
				"transactionId": mark,
				"singleValueExtendedProperties": [{"id": MARK, "value": mark}],
			},
		)
		if response.status_code != 201:
			raise _error(response, "Create entry")
		return response.json()["id"]

	def find(self, mailbox, mark):
		"""ID of the entry with this mark, or None."""
		response = self._request(
			"GET",
			f"{self._user(mailbox)}/calendar/events",
			params={
				"$select": "id",
				"$filter": f"singleValueExtendedProperties/Any(ep: ep/id eq '{MARK}' and ep/value eq '{mark}')",
			},
		)
		if response.status_code != 200:
			raise _error(response, "Look for entry")
		found = response.json().get("value") or []
		return found[0]["id"] if found else None

	def update(self, mailbox, event_id, payload):
		"""False when the entry is gone."""
		response = self._request("PATCH", f"{self._user(mailbox)}/events/{quote(event_id, safe='')}", body=payload)
		if _is_gone(response):
			return False
		if response.status_code != 200:
			raise _error(response, "Change entry")
		return True

	def delete(self, mailbox, event_id):
		response = self._request("DELETE", f"{self._user(mailbox)}/events/{quote(event_id, safe='')}")
		if response.status_code != 204 and not _is_gone(response):
			raise _error(response, "Delete entry")
