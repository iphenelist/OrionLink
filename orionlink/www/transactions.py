import frappe
from frappe.utils import add_months, get_first_day, get_last_day, getdate, nowdate

from orionlink.dashboard_utils import NOT_MOBILE_MONEY, get_revenue
from orionlink.manager_pages import open_page
from orionlink.www.landing import format_duration_en

no_cache = 1
LIMIT = 1000


def get_context(context):
	site = open_page(context, "/transactions", "Sales")

	this_month = get_first_day(nowdate())
	context.months = [add_months(this_month, -n) for n in range(12)]
	start = next(
		(m for m in context.months if f"{m:%Y-%m}" == str(frappe.form_dict.get("month") or "")), this_month
	)
	start, end = getdate(start), getdate(get_last_day(start))
	context.month = start

	filters = {"site": site.name, "status": "Paid", "creation": ["between", [start, end]]}
	context.sales = frappe.get_all(
		"Hotspot Transaction",
		filters=filters,
		fields=["phone_number", "package_name", "amount", "duration_minutes", "reference_id", "creation"],
		order_by="creation desc",
		limit_page_length=LIMIT,
	)
	for sale in context.sales:
		sale.duration = format_duration_en(sale.duration_minutes)
		sale.is_mobile_money = sale.phone_number not in NOT_MOBILE_MONEY

	context.count = frappe.db.count("Hotspot Transaction", filters)
	context.total = get_revenue(site.name, start, end)
	context.limit = LIMIT
	return context
