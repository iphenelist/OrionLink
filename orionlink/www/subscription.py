import frappe

from orionlink.manager_pages import open_page
from orionlink.subscriptions import PAYMENT

no_cache = 1


def get_context(context):
	site = open_page(context, "/subscription", "Subscription")
	context.payments = frappe.get_all(
		PAYMENT,
		filters={"site": site.name},
		fields=["creation", "amount", "status", "period_from", "period_to"],
		order_by="creation desc",
		limit_page_length=24,
	)
	return context
