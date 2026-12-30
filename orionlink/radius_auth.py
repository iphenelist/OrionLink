# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""One-time RADIUS logins for MikroTik and RADIUS sites. The flow:

1. The AP redirects a new client to /landing with its own parameters.
2. Once the customer has paid (or redeemed a voucher, or taken the free
   trial), :func:`issue_login` gives the transaction a one-time password
   valid for the package's duration. The username is the transaction ID.
3. The portal page submits that username and password to the AP's own
   login server, as described by :func:`login_form` and Hotspot RADIUS Settings.
4. The AP asks OrionLink's RADIUS server (orionlink.radius_server), which
   accepts the login with a Session-Timeout of the remaining paid time.
"""

import hmac
import json
import re

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime
from frappe.utils.password import get_decrypted_password, set_encrypted_password

from orionlink.utils import RADIUS_CONTROLLER_TYPES, normalize_mac

PASSWORD_LENGTH = 24
LOGIN_FIELDS = ["name", "status", "site", "client_mac", "authorized_until", "package_name"]


def uses_radius(site):
	"""True for any controller type that authenticates clients via RADIUS.
	``site`` is a Hotspot Site doc or dict."""
	return (site.get("controller_type") or "Omada") in RADIUS_CONTROLLER_TYPES


def radius_settings(controller_type):
	"""The owner's settings page for a device type. Each has its own switch."""
	return frappe.get_cached_doc(
		"Hotspot MikroTik Settings" if controller_type == "MikroTik" else "Hotspot RADIUS Settings"
	)


def issue_login(txn):
	"""Give a Paid transaction its one-time RADIUS password, accepted until
	the package's time runs out. Idempotent: a login already issued keeps
	its password and expiry, so a retried authorization doesn't change the
	credentials a portal page may already be submitting."""
	if txn.get("authorized_until") and get_decrypted_password(
		"Hotspot Transaction", txn.name, "radius_password", raise_exception=False
	):
		return

	password = frappe.generate_hash(length=PASSWORD_LENGTH)
	set_encrypted_password("Hotspot Transaction", txn.name, password, "radius_password")
	until = add_to_date(now_datetime(), minutes=max(int(txn.duration_minutes or 0), 1))
	txn.db_set({"radius_password": "*" * PASSWORD_LENGTH, "authorized_until": until})


def login_form(txn, success_url, login_url=None, controller_type=None):
	"""What the portal page submits to the AC's login server for this
	transaction: {action, method, fields}. {username}, {password} and
	{success_url} are filled in here; {user_ip}, {user_mac}, {nas_id},
	{nas_ip}, {ap_mac}, {ssid} and {url} come from the AC's redirect and are
	filled in by the portal page (public/js/wifi_portal/login.js).

	``login_url`` is the site's own address, used instead of the one in
	Hotspot RADIUS Settings."""
	password = get_decrypted_password("Hotspot Transaction", txn.name, "radius_password")

	if controller_type == "MikroTik":
		# The router's own address reaches the portal page with each customer
		# (link-login-only). A link, not a form: browsers warn before sending
		# a form from our https page to the router's http one.
		fields = {"username": txn.name, "password": password}
		if success_url:
			fields["dst"] = success_url
		return {"action": login_url or "", "method": "GET", "fields": fields}

	settings = frappe.get_cached_doc("Hotspot RADIUS Settings")

	fields = {
		(settings.username_field or "username"): "{username}",
		(settings.password_field or "password"): "{password}",
	}
	if settings.extra_fields and settings.extra_fields.strip():
		fields.update({str(k): str(v) for k, v in json.loads(settings.extra_fields).items()})

	known = {"{username}": txn.name, "{password}": password, "{success_url}": success_url or ""}

	def fill(value):
		for placeholder, real in known.items():
			value = value.replace(placeholder, real)
		return value

	return {
		"action": fill(login_url or settings.login_url or "http://1.1.1.1:8082/login"),
		"method": (settings.login_method or "POST").upper(),
		"fields": {name: fill(value) for name, value in fields.items()},
	}


def check_login(username, password, calling_station_id=None, allow_mac_relogin=True, site=None):
	"""The remaining seconds of paid time to grant, or None to reject."""
	return find_login(username, password, calling_station_id, allow_mac_relogin, site)[1]


def find_login(username, password, calling_station_id=None, allow_mac_relogin=True, site=None):
	"""The RADIUS server's decision for one Access-Request: the transaction
	that pays for the login and its remaining seconds, or (None, None) to
	reject. ``site`` is the site the asking device proved to be; it can only
	log in that site's customers.

	- ``username`` is a transaction ID and ``password`` its one-time
	  password: accepted while the transaction is Paid, its time hasn't run
	  out and its site is an active RADIUS site. When the AC sends the
	  client's MAC (Calling-Station-Id), it must be the transaction's, so a
	  login read off another customer's portal can't be used elsewhere.
	- ``username`` is a MAC address (the AC's dot1x-mab re-login): accepted
	  while that device has unexpired paid time on a RADIUS site, if
	  ``allow_mac_relogin``.
	"""
	username = (username or "").strip()
	if not username:
		return None, None

	if frappe.db.exists("Hotspot Transaction", username):
		txn = frappe.db.get_value(
			"Hotspot Transaction",
			username,
			LOGIN_FIELDS,
			as_dict=True,
		)
		if site and txn.site != site:
			return None, None
		stored = get_decrypted_password(
			"Hotspot Transaction", txn.name, "radius_password", raise_exception=False
		)
		if not (stored and password and hmac.compare_digest(stored, password)):
			return None, None
		if calling_station_id and txn.client_mac:
			if normalize_mac(calling_station_id) != normalize_mac(txn.client_mac):
				return None, None
		remaining = _remaining_seconds(txn)
		return (txn, remaining) if remaining else (None, None)

	mac = _as_mac(username)
	if allow_mac_relogin and mac:
		if calling_station_id and normalize_mac(calling_station_id) != mac:
			return None, None
		candidates = frappe.get_all(
			"Hotspot Transaction",
			filters={
				"status": "Paid",
				"authorized_until": [">", now_datetime()],
				**({"site": site} if site else {}),
			},
			fields=LOGIN_FIELDS,
			order_by="authorized_until desc",
			limit_page_length=500,
		)
		for txn in candidates:
			if normalize_mac(txn.client_mac) == mac:
				remaining = _remaining_seconds(txn)
				if remaining:
					return txn, remaining
	return None, None


def _as_mac(value):
	"""``value`` as 12 lowercase hex digits if it is a MAC address written
	with or without ':', '-' or '.' separators, else None."""
	digits = re.sub(r"[-:.]", "", value or "")
	return digits.lower() if re.fullmatch(r"[0-9A-Fa-f]{12}", digits) else None


def _remaining_seconds(txn):
	if txn.status != "Paid" or not txn.authorized_until:
		return None
	site = frappe.db.get_value("Hotspot Site", txn.site, ["is_active", "controller_type"], as_dict=True)
	if not site or not site.is_active or not uses_radius(site):
		return None
	remaining = int((get_datetime(txn.authorized_until) - now_datetime()).total_seconds())
	return remaining if remaining > 0 else None


def rate_limit(txn):
	"""The package's speed as MikroTik wants it, "upload/download", or None
	for other devices, unlimited packages, and sites that don't limit speed."""
	site = frappe.db.get_value(
		"Hotspot Site", txn.site, ["controller_type", "enforce_bandwidth_limits"], as_dict=True
	)
	if not site or site.controller_type != "MikroTik" or not site.enforce_bandwidth_limits:
		return None
	speed = frappe.db.get_value(
		"Hotspot Package Item",
		{"parent": txn.site, "parenttype": "Hotspot Site", "package_name": txn.package_name},
		["bandwidth_up_kbps", "bandwidth_down_kbps"],
		as_dict=True,
	)
	if not speed or not (speed.bandwidth_up_kbps or speed.bandwidth_down_kbps):
		return None
	return "/".join(
		f"{int(kbps)}k" if kbps else "0" for kbps in (speed.bandwidth_up_kbps, speed.bandwidth_down_kbps)
	)
