# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""The vendor's own monthly subscription to OrionLink.

One plan with everything included. A site runs until its trial or paid month
ends; each payment adds a month. Vendors are reminded before that day, and
sites that stay unpaid are paused only if the admin turned that on in Hotspot
Platform Settings."""

import frappe
from frappe import _
from frappe.utils import (
	add_months,
	cint,
	date_diff,
	escape_html,
	flt,
	format_date,
	get_url,
	getdate,
	nowdate,
)

from orionlink import security

PAYMENT = "Hotspot Subscription Payment"
REMINDER_DAYS = (7, 3, 1, 0)  # before the end date
TRIAL_REMINDER_DAYS = 3  # a trial lasts about a week, so 7 would be its first day
SITE_FIELDS = ["name", "site_name", "vendor_user", "phone_number", "trial_expires_on", "paid_until"]


def end_date(site):
	"""The last day the site is covered, or None if it was never given one
	(such sites are not reminded or paused)."""
	date = site.get("paid_until") or site.get("trial_expires_on")
	return getdate(date) if date else None


def get_subscription(site):
	"""Everything the dashboard shows about a site's subscription."""
	platform = frappe.get_cached_doc("Hotspot Platform Settings")
	end = end_date(site)
	days_left = date_diff(end, nowdate()) if end else None
	if days_left is not None and days_left < 0:
		status = "Expired"
	else:
		status = "Active" if site.get("paid_until") or not end else "Trial"
	return frappe._dict(
		status=status,
		ends_on=end,
		days_left=days_left,
		price=flt(platform.monthly_price),
		reminding=days_left is not None
		and days_left <= (REMINDER_DAYS[0] if site.get("paid_until") else TRIAL_REMINDER_DAYS),
		paused=bool(
			cint(platform.pause_unpaid_sites)
			and days_left is not None
			and days_left < -cint(platform.grace_days)
		),
	)


def check_not_paused(site_name):
	"""Stops new sales on a site whose subscription ran out. Vouchers already
	sold keep working: those customers have paid."""
	site = frappe.db.get_value("Hotspot Site", site_name, SITE_FIELDS, as_dict=True)
	if site and get_subscription(site).paused:
		frappe.throw(_("This hotspot is paused. Please contact its owner."))


# --- Paying ------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def pay_subscription(site: str, phone_number: str | int):
	"""Send the vendor a mobile money prompt for one month."""
	from orionlink.api import trigger_stk_push

	security.get_site_for_write(site)
	phone_number = security.clean_phone(phone_number)
	price = flt(frappe.db.get_single_value("Hotspot Platform Settings", "monthly_price"))
	if price <= 0:
		frappe.throw(_("The monthly price has not been set yet. Please contact support."))
	security.limit("subscription-phone", phone_number, 4, 600)

	payment = frappe.get_doc(
		{"doctype": PAYMENT, "site": site, "amount": price, "phone_number": phone_number, "status": "Pending"}
	).insert(ignore_permissions=True)
	# The gateway may call back before this request ends.
	frappe.db.commit()  # nosemgrep

	try:
		result = trigger_stk_push(phone=phone_number, amount=price, transaction_id=payment.name)
	except Exception:
		frappe.log_error(title=f"OrionLink subscription payment failed: {payment.name}")
		payment.db_set("status", "Failed", commit=True)
		frappe.throw(_("Could not reach the payment gateway. Please try again in a moment."))

	if result.get("reference_id"):
		payment.db_set("reference_id", result["reference_id"], commit=True)
	return {"payment": payment.name, "message": result["message"]}


@frappe.whitelist()
def get_payment_status(payment: str):
	"""Polled by the subscription page after pay_subscription."""
	row = frappe.db.get_value(PAYMENT, payment, ["site", "status"], as_dict=True)
	if not row:
		frappe.throw(_("Payment not found."))
	security.get_site_for_write(row.site)
	return row.status


def settle_payment(name, paid, reference_id=None):
	"""Record the gateway's answer. Safe to call twice: only a Pending
	payment changes, so one payment never adds two months."""
	payment = frappe.get_doc(PAYMENT, name, for_update=True)
	if payment.status != "Pending":
		return
	payment.status = "Paid" if paid else "Failed"
	payment.reference_id = reference_id or payment.reference_id
	payment.save(ignore_permissions=True)


def extend_site(payment):
	"""Add a month to the site: after the days it still has, or from today if
	it had already run out."""
	site = frappe.get_doc("Hotspot Site", payment.site, for_update=True)
	start = max(end_date(site) or getdate(nowdate()), getdate(nowdate()))
	end = getdate(add_months(start, cint(payment.months) or 1))
	site.db_set({"paid_until": end, "subscription_status": "Active", "last_reminder": None})
	payment.period_from, payment.period_to = start, end


# --- Reminders (daily) -------------------------------------------------------


def send_reminders():
	"""Daily: remind each vendor once at 7, 3, 1 and 0 days before the end and
	once after it. A day the scheduler missed is caught up on the next run."""
	for site in frappe.get_all(
		"Hotspot Site",
		filters={"is_active": 1},
		fields=[*SITE_FIELDS, "last_reminder", "subscription_status"],
	):
		subscription = get_subscription(site)
		if subscription.status != site.subscription_status:
			frappe.db.set_value("Hotspot Site", site.name, "subscription_status", subscription.status)
		if not subscription.reminding:
			continue

		left = subscription.days_left
		step = "ended" if left < 0 else min(day for day in REMINDER_DAYS if day >= left)
		reminder = f"{subscription.ends_on}:{step}"
		if reminder == site.last_reminder:
			continue
		try:
			_remind(site, subscription)
			frappe.db.set_value("Hotspot Site", site.name, "last_reminder", reminder)
		except Exception:
			frappe.log_error(title=f"OrionLink subscription reminder failed: {site.name}")
		frappe.db.commit()  # nosemgrep -- one vendor's failure must not repeat the others' reminders


def _remind(site, subscription):
	from orionlink.sms import send_sms

	left, ends_on = subscription.days_left, format_date(subscription.ends_on)
	if left < 0:
		subject = _("Your OrionLink subscription has ended")
		text = _("The OrionLink subscription for {0} ended on {1}.").format(site.site_name, ends_on)
	elif left == 0:
		subject = _("Your OrionLink subscription ends today")
		text = _("The OrionLink subscription for {0} ends today.").format(site.site_name)
	else:
		days = _("1 day") if left == 1 else _("{0} days").format(left)
		subject = _("Your OrionLink subscription ends in {0}").format(days)
		text = _("The OrionLink subscription for {0} ends in {1}, on {2}.").format(
			site.site_name, days, ends_on
		)
	if subscription.price:
		text += " " + _("One month is TZS {0}.").format(f"{subscription.price:,.0f}")

	url = get_url("/subscription")
	send_sms(site.phone_number, f"{text} {url}")
	if frappe.db.exists("Email Account", {"enable_outgoing": 1, "default_outgoing": 1}):
		frappe.sendmail(
			recipients=[site.vendor_user],
			subject=subject,
			message=f"<p>{escape_html(text)}</p><p><a href='{url}'>{_('Renew your subscription')}</a></p>",
		)
