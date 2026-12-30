# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""Shared dashboard math used by both the web /vendor-dashboard page and the
mobile monitoring app's REST API, so the two never drift apart.
"""

import frappe
from frappe.query_builder.functions import Count, CurDate, Date, Sum, UnixTimestamp
from frappe.utils import add_days, add_months, flt, get_first_day, getdate, now_datetime, nowdate
from pypika.terms import Interval

from orionlink.radius_auth import uses_radius

# Phone Number values of transactions that aren't mobile money. The vendor was
# paid in cash for vouchers, so only the rest is held by the platform.
NOT_MOBILE_MONEY = ("Voucher", "Staff", "Free Trial")


def get_balance(site_name):
	"""A vendor's money: what customers paid online, what they paid the vendor
	in cash for vouchers, and what is left to withdraw. A pending request
	already reserves its amount."""
	t = frappe.qb.DocType("Hotspot Transaction")
	paid = frappe.qb.from_(t).select(Sum(t.amount)).where((t.site == site_name) & (t.status == "Paid"))
	online = flt(paid.where(t.phone_number.notin(NOT_MOBILE_MONEY)).run()[0][0])
	vouchers = flt(paid.where(t.phone_number == "Voucher").run()[0][0])

	w = frappe.qb.DocType("Hotspot Withdrawal")
	totals = dict(
		frappe.qb.from_(w).select(w.status, Sum(w.amount)).where(w.site == site_name).groupby(w.status).run()
	)
	withdrawn, pending = flt(totals.get("Approved")), flt(totals.get("Pending"))
	return {
		"online": online,
		"vouchers": vouchers,
		"withdrawn": withdrawn,
		"pending": pending,
		"available": online - withdrawn - pending,
	}


def get_dashboard(site_name):
	"""Every figure on /vendor-dashboard, all read from the site's own sales."""
	today = getdate(nowdate())
	month_start = getdate(get_first_day(today))
	days = _daily_sales(site_name, 30)
	month = flt(get_revenue(site_name, month_start, today))
	last_month = flt(get_revenue(site_name, add_months(month_start, -1), add_months(today, -1)))
	return {
		"days": days,
		"today": days[-1]["mobile"] + days[-1]["voucher"],
		"yesterday": days[-2]["mobile"] + days[-2]["voucher"],
		"month": month,
		"last_month": last_month,
		"month_change": round((month - last_month) / last_month * 100) if last_month else None,
		"balance": get_balance(site_name),
		"paid_time_left": _customers_with_time_left(site_name),
		"unused_vouchers": frappe.db.count("Hotspot Voucher", {"site": site_name, "status": "Unused"}),
		"best_packages": _best_packages(site_name, add_days(today, -29)),
		"recent": frappe.get_all(
			"Hotspot Transaction",
			filters={"site": site_name, "status": "Paid"},
			fields=["phone_number", "package_name", "amount", "creation"],
			order_by="creation desc",
			limit_page_length=8,
		),
	}


def _daily_sales(site_name, count):
	"""The last ``count`` days, oldest first: mobile money and vouchers."""
	today = getdate(nowdate())
	first = add_days(today, 1 - count)
	t = frappe.qb.DocType("Hotspot Transaction")
	rows = (
		frappe.qb.from_(t)
		.select(Date(t.creation), t.phone_number == "Voucher", Sum(t.amount))
		.where((t.site == site_name) & (t.status == "Paid") & (t.creation >= first))
		.groupby(Date(t.creation), t.phone_number == "Voucher")
	).run()
	totals = {(getdate(day), bool(is_voucher)): flt(amount) for day, is_voucher, amount in rows}
	dates = [getdate(add_days(first, n)) for n in range(count)]
	return [
		{
			"date": day.isoformat(),
			"mobile": totals.get((day, False), 0),
			"voucher": totals.get((day, True), 0),
		}
		for day in dates
	]


def _customers_with_time_left(site_name):
	t = frappe.qb.DocType("Hotspot Transaction")
	return (
		frappe.qb.from_(t)
		.select(Count(t.client_mac).distinct())
		.where(
			(t.site == site_name)
			& (t.status == "Paid")
			& (UnixTimestamp(t.creation) + t.duration_minutes * 60 > UnixTimestamp(str(now_datetime())))
		)
	).run()[0][0]


def _best_packages(site_name, since):
	t = frappe.qb.DocType("Hotspot Transaction")
	total = Sum(t.amount).as_("total")
	return (
		frappe.qb.from_(t)
		.select(t.package_name, Count("*").as_("sold"), total)
		.where((t.site == site_name) & (t.status == "Paid") & (t.creation >= since) & (t.amount > 0))
		.groupby(t.package_name)
		.orderby(Sum(t.amount), order=frappe.qb.desc)
		.limit(5)
	).run(as_dict=True)


def get_revenue(site_name, start_date, end_date):
	t = frappe.qb.DocType("Hotspot Transaction")
	result = (
		frappe.qb.from_(t)
		.select(Sum(t.amount).as_("total"))
		.where((t.site == site_name) & (t.status == "Paid") & Date(t.creation).between(start_date, end_date))
	).run()
	return result[0][0] if result and result[0][0] else 0


def get_revenue_trend(site_name, days=7):
	"""Daily Paid revenue totals for the last `days` days (oldest first),
	including days with zero revenue, for the app's trend chart.
	"""
	t = frappe.qb.DocType("Hotspot Transaction")
	rows = (
		frappe.qb.from_(t)
		.select(Date(t.creation).as_("day"), Sum(t.amount).as_("total"))
		.where(
			(t.site == site_name)
			& (t.status == "Paid")
			& Date(t.creation).between(CurDate() - Interval(days=days - 1), CurDate())
		)
		.groupby(Date(t.creation))
	).run(as_dict=True)
	by_day = {frappe.utils.getdate(row.day).isoformat(): row.total or 0 for row in rows}

	trend = []
	for offset in range(days - 1, -1, -1):
		day = frappe.utils.add_to_date(frappe.utils.nowdate(), days=-offset, as_string=False)
		day_key = frappe.utils.getdate(day).isoformat()
		trend.append({"date": day_key, "amount": by_day.get(day_key, 0)})

	return trend


def get_omada_live_stats(site):
	"""Controller status and live client count / bandwidth usage.

	Fails soft: dashboard should still render if the controller is
	unreachable, just marked as disconnected. `site` needs at least `name`.
	"""
	from orionlink import omada_auth as omada_service

	stats = {"connected": False, "client_count": 0, "tx_rate": 0, "rx_rate": 0, "error": None}

	hotspot_site = frappe.get_doc("Hotspot Site", site.name)
	if uses_radius(hotspot_site):
		stats["error"] = f"Live client numbers are not available for {hotspot_site.controller_type} sites."
		return stats
	try:
		stats = omada_service.get_live_stats(**omada_service.site_controller(hotspot_site))
	except Exception as e:
		stats["error"] = str(e)
		frappe.log_error(title="OrionLink Omada Live Stats Fetch Failed", message=frappe.get_traceback())

	return stats
