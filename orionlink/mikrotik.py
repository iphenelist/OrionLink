# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""One-command setup for MikroTik routers.

The vendor copies one line from /devices into the router's Terminal. It
fetches :func:`setup_script`, which points the router's HotSpot at
OrionLink: RADIUS with the site's own secret, the login page
(:func:`login_page`) that sends customers to the captive portal, and the
walled garden that lets them open it before they have paid. The last step
calls :func:`router_ready`, which the vendor's page is waiting for.

The router has no OrionLink login, so its link carries a signed token that
names the site and stops working after the days set in Hotspot MikroTik
Settings.
"""

import hashlib
import hmac
import ipaddress
import re
import time
from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.utils import escape_html, get_url, now_datetime
from frappe.utils.password import get_encryption_key
from werkzeug.wrappers import Response

from orionlink import security

METHOD = "/api/method/orionlink.mikrotik."


# --- The router's signed link ------------------------------------------------


def _signature(site_name, expires):
	return hmac.new(
		get_encryption_key().encode(), f"router-setup:{site_name}:{expires}".encode(), hashlib.sha256
	).hexdigest()


def link_days():
	return frappe.db.get_single_value("Hotspot MikroTik Settings", "link_days") or 7


def router_token(site_name):
	expires = int(time.time()) + link_days() * 86400
	return f"{site_name}.{expires}.{_signature(site_name, expires)}"


def _site_of_token(token):
	security.limit("router-setup", security.client_ip(), 120, 3600)
	site_name, _dot, rest = str(token or "").partition(".")
	expires, _dot, signature = rest.partition(".")
	valid = expires.isdigit() and hmac.compare_digest(
		_signature(site_name, expires).encode(), signature.encode()
	)
	if not valid or int(expires) < time.time():
		frappe.throw(_("This setup link has expired. Copy a new one from OrionLink."), frappe.PermissionError)
	site = frappe.db.get_value(
		"Hotspot Site", site_name, ["name", "controller_type", "nas_identifier"], as_dict=True
	)
	if not site or site.controller_type != "MikroTik":
		frappe.throw(_("This hotspot is not set up for MikroTik."), frappe.PermissionError)
	return site


def setup_command(site_name):
	"""The line to paste into the router. ``?`` opens help in the MikroTik
	Terminal even inside quotes, so it is written as an escape code."""
	url = get_url(f"{METHOD}setup_script").replace("?", "") + rf"\3Ftoken={router_token(site_name)}"
	return (
		f'/tool fetch url="{url}" dst-path=orionlink.rsc; '
		"/import file-name=orionlink.rsc; /file remove orionlink.rsc"
	)


# --- What the router fetches -------------------------------------------------


def _quote(value):
	"""``value`` as a RouterOS string."""
	return '"' + re.sub(r'([\\"$?])', r"\\\1", re.sub(r"[\r\n]", " ", str(value))) + '"'


def _is_ip(host):
	try:
		return bool(ipaddress.ip_address(host))
	except ValueError:
		return False


SCRIPT = """# OrionLink setup. Safe to run again: it replaces its own settings only.
:local lan ""
:local lanAddress ""
:if ([:len [/ip hotspot find where disabled=no]] = 0) do={
  :foreach bridge in=[/interface bridge find where disabled=no] do={
    :local name [/interface bridge get $bridge name]
    :local found [/ip address find where interface=$name and disabled=no]
    :if ($lan = "" and [:len $found] > 0) do={
      :set lan $name
      :local address [/ip address get [:pick $found 0] address]
      :set lanAddress [:pick $address 0 [:find $address "/"]]
    }
  }
  :if ($lan = "") do={
    :error "OrionLink: no bridge with an IP address was found. Run the router's Quick Set first, then paste the command again."
  }
}

:local server <server>
/system identity set name=<nas>

/radius remove [find where comment="OrionLink"]
/radius add service=hotspot address=$server secret=<secret> timeout=3s comment="OrionLink"

:if ($lan != "") do={
  :if ([:len [/ip hotspot profile find where name="orionlink"]] = 0) do={
    /ip hotspot profile add name="orionlink"
  }
  /ip hotspot profile set [find where name="orionlink"] hotspot-address=$lanAddress
  /ip hotspot remove [find where name="orionlink"]
  /ip hotspot add name="orionlink" interface=$lan profile="orionlink" address-pool=none disabled=no
}

# RouterOS copies "walled-garden ip" rules into "walled-garden" and refuses
# to remove the copies; they go when the rule they come from goes.
:foreach rule in=[/ip hotspot walled-garden ip find where comment="OrionLink"] do={
  :do { /ip hotspot walled-garden ip remove $rule } on-error={}
}
:foreach rule in=[/ip hotspot walled-garden find where comment="OrionLink"] do={
  :do { /ip hotspot walled-garden remove $rule } on-error={}
}
<walled_garden>

:foreach hotspot in=[/ip hotspot find where disabled=no] do={
  :local profile [/ip hotspot profile find where name=[/ip hotspot get $hotspot profile]]
  /ip hotspot profile set $profile use-radius=yes login-by=mac,http-pap,mac-cookie
  :local folder [/ip hotspot profile get $profile html-directory]
  /tool fetch url=<login_url> dst-path=("$folder/login.html")
}

/tool fetch url=<ready_url> output=none
:put "OrionLink: this router is connected."
"""


def build_script(site, secret, server, portal_url, token):
	host = urlsplit(portal_url).hostname or ""
	if _is_ip(host):
		garden = f'/ip hotspot walled-garden ip add action=accept dst-address={host} comment="OrionLink"'
	else:
		garden = (
			f'/ip hotspot walled-garden add action=allow dst-host={_quote(host)} comment="OrionLink"\n'
			f'/ip hotspot walled-garden ip add action=accept dst-host={_quote(host)} comment="OrionLink"'
		)
	values = {
		# /radius takes an address, not a name.
		"server": _quote(server) if _is_ip(server) else f"[:resolve {_quote(server)}]",
		"nas": _quote(site.nas_identifier),
		"secret": _quote(secret),
		"walled_garden": garden,
		"login_url": _quote(f"{portal_url}{METHOD}login_page?token={token}"),
		"ready_url": _quote(f"{portal_url}{METHOD}router_ready?token={token}"),
	}
	return re.sub(r"<(\w+)>", lambda match: values[match.group(1)], SCRIPT)


def radius_server(controller_type="RADIUS"):
	"""The address devices send RADIUS requests to: the owner's server."""
	pages = ["Hotspot RADIUS Settings"]
	if controller_type == "MikroTik":
		pages.insert(0, "Hotspot MikroTik Settings")
	for page in pages:
		address = (frappe.db.get_single_value(page, "server_address") or "").strip()
		if address:
			return address
	return urlsplit(get_url()).hostname


@frappe.whitelist(allow_guest=True, methods=["GET"])  # nosemgrep -- public by design
def setup_script(token: str | None = None):
	site = _site_of_token(token)
	# Made only now: a router that already works with the shared secret must
	# not be cut off because somebody opened the setup page.
	secret = ensure_radius_secret(site.name)
	frappe.db.commit()  # nosemgrep -- GET requests are rolled back
	return Response(
		build_script(site, secret, radius_server("MikroTik"), get_url().rstrip("/"), token),
		mimetype="text/plain",
	)


@frappe.whitelist(allow_guest=True, methods=["GET"])  # nosemgrep -- public by design
def login_page(token: str | None = None):
	"""The router's login.html. The router fills in the $(...) parts for each
	customer; the form then opens the captive portal with them."""
	site = _site_of_token(token)
	fields = {
		"nas_id": escape_html(site.nas_identifier),
		"mac": "$(mac)",
		"ip": "$(ip)",
		"link-login-only": "$(link-login-only)",
		"link-orig": "$(link-orig)",
	}
	inputs = "\n".join(
		f'<input type="hidden" name="{name}" value="{value}">' for name, value in fields.items()
	)
	page = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Wi-Fi</title>
</head>
<body onload="document.forms[0].submit()">
<form method="get" action="{escape_html(get_url("/landing"))}">
{inputs}
<noscript><button type="submit">Continue</button></noscript>
</form>
</body>
</html>
"""
	return Response(page, mimetype="text/html")


@frappe.whitelist(allow_guest=True, methods=["GET"])  # nosemgrep -- public by design
def router_ready(token: str | None = None):
	site = _site_of_token(token)
	router_seen(site.name)
	frappe.db.commit()  # nosemgrep -- GET requests are rolled back
	return Response("OK", mimetype="text/plain")


# --- The site's own RADIUS secret --------------------------------------------


def get_radius_secret(site_name):
	return frappe.get_doc("Hotspot Site", site_name).get_password("radius_secret", raise_exception=False)


def ensure_radius_secret(site_name):
	"""The site's own RADIUS secret, created on first use."""
	secret = get_radius_secret(site_name)
	if not secret:
		from frappe.utils.password import set_encrypted_password

		secret = frappe.generate_hash(length=32)
		set_encrypted_password("Hotspot Site", site_name, secret, "radius_secret")
		frappe.db.set_value("Hotspot Site", site_name, "radius_secret", "*" * 32, update_modified=False)
	return secret


def router_seen(site_name):
	frappe.db.set_value("Hotspot Site", site_name, "router_last_seen", now_datetime(), update_modified=False)
