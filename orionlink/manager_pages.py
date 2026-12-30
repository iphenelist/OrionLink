# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""What every vendor web page (/vendor-dashboard and the pages beside it)
shares: who may open it, which site it shows, and the token its saves need."""

import frappe
from frappe.sessions import get_csrf_token

from orionlink.device_setup import is_connected
from orionlink.subscriptions import get_subscription
from orionlink.support import support_contact
from orionlink.utils import get_vendor_site_name


def redirect(path):
	frappe.local.flags.redirect_location = path
	# 302, not the default 301: browsers remember a permanent redirect, and would
	# keep sending a vendor to the login page after they had logged in.
	raise frappe.Redirect(302)


def open_page(context, path, title):
	"""Fill the context templates/manager/base.html needs and return the
	vendor's own Hotspot Site. Sends guests to the login page, and vendors
	without a site to /create-site."""
	context.no_cache = 1
	if frappe.session.user == "Guest":
		redirect(f"/login?redirect-to={path}")
	site_name = get_vendor_site_name()
	if not site_name:
		redirect("/create-site")

	site = frappe.get_doc("Hotspot Site", site_name)
	context.site = site
	context.page_path = path
	context.page_title = title
	context.subscription = get_subscription(site)
	context.support = support_contact()
	context.csrf_token = get_csrf_token()
	return site


def setup_steps(site):
	"""The setup checklist, each step judged from real data."""
	return [
		{
			"title": "Create your account and hotspot",
			"done": True,
			"text": "Your account and hotspot are ready.",
		},
		{
			"title": "Connect your device",
			"done": is_connected(site),
			"text": "Choose Omada, MikroTik or RADIUS and follow the steps.",
			"url": "/devices",
		},
		{
			"title": "Set your packages",
			"done": bool(site.packages),
			"text": "Choose how long customers stay online and what they pay.",
			"url": "/packages",
		},
		{
			"title": "Turn on mobile money",
			"done": bool(site.enable_online_payment),
			"text": "Let customers pay from their phone.",
			"url": "/site_settings",
		},
	]
