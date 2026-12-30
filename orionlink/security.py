# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""Access checks, input checks and rate limits shared by the guest portal,
the vendor web pages and the REST API."""

import hashlib
import hmac
import re
from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.utils.password import get_encryption_key
from redis.exceptions import RedisError

from orionlink.utils import is_admin_user, normalize_mac

VENDOR_ROLE = "OrionLink Manager"

MAC = re.compile(r"^[0-9a-f]{12}$")
TZ_PHONE = re.compile(r"^(?:\+?255|0)([67]\d{8})$")


# --- Who may see which site -------------------------------------------------


def get_site_for_write(site):
	"""The Hotspot Site doc, if the session user is its vendor or an admin."""
	vendor_user = frappe.db.get_value("Hotspot Site", site, "vendor_user") if site else None
	if frappe.session.user == "Guest" or not (is_admin_user() or vendor_user == frappe.session.user):
		frappe.throw(_("Not permitted."), frappe.PermissionError)
	return frappe.get_doc("Hotspot Site", site)


def site_query_conditions(user=None, doctype=None):
	"""permission_query_conditions for every DocType with a ``site`` link:
	a vendor's lists hold only their own site's records."""
	user = user or frappe.session.user
	if is_admin_user(user):
		return ""
	site = frappe.db.get_value("Hotspot Site", {"vendor_user": user}, "name")
	if not site:
		return "1=0"
	return f"`tab{doctype}`.`site` = {frappe.db.escape(site)}"


def has_site_permission(doc, ptype="read", user=None):
	"""has_permission for the same DocTypes. It can only take access away:
	the role's own permissions still apply."""
	user = user or frappe.session.user
	if is_admin_user(user):
		return True
	site = doc.get("site")
	return bool(site and frappe.db.get_value("Hotspot Site", site, "vendor_user") == user)


# --- Proof that a portal page started a transaction --------------------------


def transaction_token(transaction_id):
	"""Given only to the portal page that created the transaction. IDs are
	sequential and MAC addresses are visible to anyone on the same Wi-Fi, so
	neither proves whose payment it is."""
	return hmac.new(
		get_encryption_key().encode(), f"hotspot-transaction:{transaction_id}".encode(), hashlib.sha256
	).hexdigest()


def is_transaction_token(transaction_id, token):
	return bool(token) and hmac.compare_digest(transaction_token(transaction_id), str(token))


# --- Input checks ------------------------------------------------------------


def check_mac(mac):
	if not MAC.match(normalize_mac(mac)) or len(str(mac)) > 17:
		frappe.throw(_("Invalid device address."))


def clean_phone(phone):
	"""A Tanzanian mobile number as 0XXXXXXXXX, the form
	customers type and the payment gateway receives."""
	match = TZ_PHONE.match(re.sub(r"[\s\-()]", "", str(phone or "")))
	if not match:
		frappe.throw(_("Enter a valid mobile number, for example 0712345678."))
	return f"0{match.group(1)}"


def check_url(url, label, schemes=("http", "https")):
	"""Refuse links such as ``javascript:`` that would run as code."""
	if url and urlsplit(str(url).strip()).scheme.lower() not in schemes:
		frappe.throw(_("{0} must start with {1}://").format(label, f" {_('or')} ".join(schemes)))


def safe_http_url(url):
	"""``url`` if it is an ordinary web address, else an empty string."""
	return url if url and urlsplit(url).scheme.lower() in ("http", "https") else ""


# --- Rate limits -------------------------------------------------------------


def _count(name, add):
	key = frappe.cache.make_key(f"hotspot-limit:{name}")
	try:
		# nosemgrep -- make_key above adds the site's own prefix
		return int(frappe.cache.incrby(key, add)) if add else int(frappe.cache.get(key) or 0), key
	except RedisError:
		frappe.logger("orionlink").warning("Rate limits are off: the Redis cache is unreachable")
		return 0, None


def client_ip():
	"""None outside a web request, where limits by address don't apply."""
	return getattr(frappe.local, "request_ip", None) if getattr(frappe.local, "request", None) else None


def _refuse():
	frappe.throw(
		_("Too many attempts. Please wait a few minutes and try again."), frappe.RateLimitExceededError
	)


def limit(name, identity, maximum, seconds):
	"""Count one attempt by ``identity`` and refuse it above ``maximum`` in
	``seconds``. Everyone behind one hotspot shares an address, so limits by
	IP must be much higher than limits by device or phone."""
	if not identity:
		return
	used, key = _count(f"{name}:{identity}", 1)
	if used == 1 and key:
		frappe.cache.expire(key, seconds)
	if used > maximum:
		_refuse()


def refuse_if_over(name, identity, maximum):
	"""Refuse without counting, for limits that only count failures."""
	if identity and _count(f"{name}:{identity}", 0)[0] >= maximum:
		_refuse()
