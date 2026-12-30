import frappe
from frappe.query_builder.functions import Count

from orionlink.manager_pages import open_page
from orionlink.www.landing import format_duration_en

no_cache = 1


def get_context(context):
	site = open_page(context, "/vouchers", "Vouchers")

	voucher = frappe.qb.DocType("Hotspot Voucher")
	counts = {}
	for batch, status, count in (
		frappe.qb.from_(voucher)
		.select(voucher.batch, voucher.status, Count("*"))
		.where(voucher.site == site.name)
		.groupby(voucher.batch, voucher.status)
	).run():
		counts.setdefault(batch, {})[status] = count

	context.batches = frappe.get_all(
		"Hotspot Voucher Batch",
		filters={"site": site.name},
		fields=["name", "creation", "quantity", "package_name"],
		order_by="creation desc",
		limit_page_length=100,
	)
	for batch in context.batches:
		batch.used = counts.get(batch.name, {}).get("Used", 0)
		batch.unused = counts.get(batch.name, {}).get("Unused", 0)

	context.total = sum(sum(by_status.values()) for by_status in counts.values())
	context.used = sum(by_status.get("Used", 0) for by_status in counts.values())
	context.unused = sum(by_status.get("Unused", 0) for by_status in counts.values())
	context.packages = [
		{"name": p.package_name, "price": p.price or 0, "duration": format_duration_en(p.duration_minutes)}
		for p in site.packages
	]
	return context
