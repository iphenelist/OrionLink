import frappe
from frappe.sessions import get_csrf_token
from frappe.utils import cint, flt

from orionlink.support import support_contact
from orionlink.www.landing import PAYMENT_PROVIDERS

no_cache = 1


def get_context(context):
	context.no_cache = 1
	platform = frappe.get_cached_doc("Hotspot Platform Settings")
	context.price = flt(platform.monthly_price)
	context.trial_days = cint(platform.trial_days) or 7
	context.support = support_contact()
	context.networks = [provider["name"] for provider in PAYMENT_PROVIDERS]
	# A visitor who is already signed in needs it for the signup form to post.
	context.csrf_token = "" if frappe.session.user == "Guest" else get_csrf_token()
	return context
