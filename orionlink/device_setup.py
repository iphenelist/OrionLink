# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""What the vendor's Devices page does: choose one of three device types and
connect it, with OrionLink doing as much of the work as the device allows.

- Omada: OrionLink sets the site up on the shared controller; the vendor
  points the access point at it and enters its MAC address.
- MikroTik: one command (orionlink.mikrotik).
- RADIUS: any other brand, set up by hand from the details shown.
"""

from urllib.parse import quote, urlsplit

import frappe
from frappe import _
from frappe.utils import get_url

from orionlink import mikrotik, security
from orionlink.omada_openapi import OmadaApiError
from orionlink.orionlink.doctype.hotspot_site.hotspot_site import open_api_configured
from orionlink.radius_auth import radius_settings, uses_radius
from orionlink.utils import DEVICE_TYPES, normalize_mac


def is_connected(site):
	"""Whether customers can get online here, judged from real contact."""
	if uses_radius(site):
		return bool(site.router_last_seen)
	return bool(site.omada_site_id) and (bool(site.devices) or _has_paid_customer(site.name))


def _has_paid_customer(site_name):
	return bool(frappe.db.exists("Hotspot Transaction", {"site": site_name, "status": "Paid"}))


def controller_address():
	"""The address to enter as an access point's Inform URL. TP-Link's cloud
	controllers don't use one."""
	host = urlsplit(frappe.db.get_single_value("Hotspot Omada Settings", "controller_url") or "").hostname
	return None if not host or host.endswith("tplinkcloud.com") else host


def page_details(site):
	"""What www/devices.html shows for the site's device type."""
	details = {"type": site.controller_type or "Omada", "connected": is_connected(site)}
	if details["type"] == "Omada":
		details.update(
			automatic=open_api_configured(),
			ready=bool(site.omada_site_id),
			address=controller_address(),
		)
		return details
	settings = radius_settings(details["type"])
	details["available"] = bool(settings.enabled)
	if details["type"] == "RADIUS":
		details.update(
			server=mikrotik.radius_server(),
			ports=f"{settings.auth_port or 1812}, {settings.acct_port or 1813}",
			nas_identifier=site.nas_identifier,
			portal_url=get_url(f"/landing?nas_id={quote(site.nas_identifier or '')}"),
			has_secret=bool(mikrotik.get_radius_secret(site.name)),
		)
	return details


@frappe.whitelist(methods=["POST"])
def set_device_type(site: str, controller_type: str):
	"""Change what the hotspot runs on. The new device starts unconnected."""
	site_doc = security.get_site_for_write(site)
	if controller_type not in DEVICE_TYPES:
		frappe.throw(_("Choose Omada, MikroTik or RADIUS."))
	if site_doc.controller_type != controller_type:
		site_doc.controller_type = controller_type
		site_doc.router_last_seen = None
		site_doc.save(ignore_permissions=True)
		if uses_radius(site_doc):
			mikrotik.ensure_radius_secret(site_doc.name)
	return {"controller_type": controller_type}


@frappe.whitelist()
def get_connection(site: str):
	"""Polled by the Devices page while the vendor sets the device up."""
	return {"connected": is_connected(security.get_site_for_write(site))}


@frappe.whitelist(methods=["POST"])
def get_router_command(site: str):
	site_doc = security.get_site_for_write(site)
	if site_doc.controller_type != "MikroTik":
		frappe.throw(_("Choose MikroTik as your device first."))
	if not radius_settings("MikroTik").enabled:
		frappe.throw(_("MikroTik is not switched on yet. Message us on WhatsApp."))
	return {"command": mikrotik.setup_command(site_doc.name), "days": mikrotik.link_days()}


@frappe.whitelist(methods=["POST"])
def get_radius_secret(site: str):
	"""The site's own secret."""
	site_doc = security.get_site_for_write(site)
	if not uses_radius(site_doc):
		frappe.throw(_("This hotspot does not use RADIUS."))
	return {"secret": mikrotik.ensure_radius_secret(site_doc.name)}


@frappe.whitelist(methods=["POST"])
def save_login_url(site: str, login_url: str | None = ""):
	"""Where a RADIUS device takes the customer's username and password."""
	site_doc = security.get_site_for_write(site)
	site_doc.radius_login_url = (login_url or "").strip()
	site_doc.save(ignore_permissions=True)  # refuses anything but http(s)


@frappe.whitelist(methods=["POST"])
def set_up_omada(site: str):
	"""Create the vendor's site, Wi-Fi network and portal on the controller."""
	from orionlink.omada_provisioning import provision_site

	site_doc = _omada_site(site)
	security.limit("omada-setup", site_doc.name, 10, 3600)
	steps = provision_site(site_doc.name, link_existing=False)
	failed = next((step for step in steps if not step["ok"]), None)
	if failed:
		# The reason names controller settings only OrionLink can change.
		frappe.log_error(
			title=f"OrionLink Omada setup stopped: {site_doc.name}", message=frappe.as_json(steps)
		)
		return {
			"ok": False,
			"message": _("We could not finish the setup. Message us on WhatsApp and we will."),
		}
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def connect_access_point(site: str, ap_mac: str, label: str | int | None = ""):
	"""Adopt a new access point into the vendor's controller site."""
	from orionlink.omada_provisioning import adopt_device, list_pending_devices

	site_doc = _omada_site(site)
	security.limit("omada-adopt", site_doc.name, 30, 3600)
	security.check_mac(ap_mac)
	mac = normalize_mac(ap_mac)
	owners = frappe.get_all("Hotspot Site Device", {"parentfield": "devices"}, ["parent", "ap_mac"])
	if any(normalize_mac(row.ap_mac) == mac for row in owners):
		frappe.throw(_("This access point is already registered."))
	try:
		if not any(normalize_mac(device["mac"]) == mac for device in list_pending_devices(site_doc.name)):
			frappe.throw(
				_(
					"We can't see this access point yet. Check that it has internet and that the "
					"address above is saved in it, wait two minutes, then try again."
				)
			)
		result = adopt_device(site_doc.name, ap_mac)
	except OmadaApiError as e:
		frappe.throw(_("The access point could not be connected: {0}").format(str(e)))
	if (label or "").strip():
		site_doc.reload()
		row = next(row for row in site_doc.devices if normalize_mac(row.ap_mac) == mac)
		row.label = label.strip()
		site_doc.save(ignore_permissions=True)
	return result


def _omada_site(site):
	site_doc = security.get_site_for_write(site)
	if uses_radius(site_doc):
		frappe.throw(_("Choose Omada as your device first."))
	if not open_api_configured():
		frappe.throw(_("Message us on WhatsApp and we will connect your access point."))
	return site_doc
