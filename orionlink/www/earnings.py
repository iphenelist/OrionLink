import frappe

from orionlink.dashboard_utils import get_balance
from orionlink.manager_pages import open_page

no_cache = 1


def get_context(context):
	site = open_page(context, "/earnings", "Earnings")
	context.balance = get_balance(site.name)
	context.networks = frappe.get_meta("Hotspot Withdrawal").get_field("network").options.split("\n")
	context.withdrawals = frappe.get_all(
		"Hotspot Withdrawal",
		filters={"site": site.name},
		fields=["amount", "phone_number", "network", "status", "requested_on", "notes"],
		order_by="requested_on desc",
		limit_page_length=50,
	)
	return context
