import frappe
from frappe.sessions import get_csrf_token

from orionlink.manager_pages import redirect
from orionlink.support import support_contact
from orionlink.utils import get_vendor_site_name

no_cache = 1


def get_context(context):
	context.no_cache = 1
	if frappe.session.user == "Guest":
		redirect("/login?redirect-to=/create-site")
	if get_vendor_site_name():
		redirect("/vendor-dashboard")
	context.support = support_contact()
	context.csrf_token = get_csrf_token()
	return context
