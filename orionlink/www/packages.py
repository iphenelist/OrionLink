import frappe

from orionlink.manager_pages import open_page
from orionlink.www.landing import format_duration_en

no_cache = 1


def get_context(context):
	site = open_page(context, "/packages", "Packages")
	context.packages = []
	for row in site.packages:
		limits = (
			frappe.db.get_value(
				"Hotspot Package", row.package_name, ["device_limit", "data_limit_mb"], as_dict=True
			)
			or frappe._dict()
		)
		context.packages.append(
			frappe._dict(
				name=row.package_name,
				type=row.package_type or "Unlimited",
				price=row.price or 0,
				duration=format_duration_en(row.duration_minutes),
				down=_speed(row.bandwidth_down_kbps),
				up=_speed(row.bandwidth_up_kbps),
				device_limit=limits.device_limit,
				data_limit_mb=limits.data_limit_mb,
			)
		)
	return context


def _speed(kbps):
	kbps = int(kbps or 0)
	if not kbps:
		return "No limit"
	return f"{kbps / 1024:g} Mbps" if kbps >= 1024 else f"{kbps} Kbps"
