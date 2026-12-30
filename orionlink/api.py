# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

import hashlib
import hmac
import json
import time
from datetime import date

import frappe
import requests
from frappe import _
from frappe.utils import (
	add_days,
	add_to_date,
	cint,
	flt,
	get_datetime_str,
	get_url,
	getdate,
	now_datetime,
	nowdate,
	strip_html,
	validate_email_address,
)
from werkzeug.exceptions import abort
from werkzeug.utils import redirect

from orionlink import security, subscriptions
from orionlink.dashboard_utils import get_balance, get_omada_live_stats
from orionlink.omada_auth import authorize_client, site_controller
from orionlink.omada_openapi import set_client_rate_limit
from orionlink.radius_auth import uses_radius
from orionlink.utils import (
	DEVICE_TYPES,
	find_site,
	has_used_free_trial,
	is_admin_user,
	is_sabbath_now,
	normalize_mac,
)

DEFAULT_SUCCESS_REDIRECT_URL = "https://www.youtube.com"
PAYMENT_POLL_GRACE_SECONDS = 90  # give the webhook this long to arrive before polling
PAYMENT_POLL_MAX_AGE_MINUTES = 60  # transactions still Pending after this are given up on
CHAT_MESSAGE_MAX_LENGTH = 500
DEFAULT_GATEWAY_BASE_URL = "https://abliner.net/api/v1"
WEBHOOK_MAX_AGE_SECONDS = 300  # Abliner: reject webhook timestamps older than 5 minutes
SABBATH_MESSAGE = (
	"Ni Sabato — hatupokei malipo wala vocha hadi Jumamosi saa 12 jioni. "
	"/ It is the Sabbath — payments and vouchers resume Saturday 18:00."
)


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def initiate_payment(
	phone: str | int,
	package_idx: int | float | str,
	client_mac: str,
	ap_mac: str | None = None,
	ssid_name: str | None = None,
	radio_id: int | float | str | None = None,
	omada_site: str | None = None,
	nas_id: str | None = None,
):
	"""Create a Pending Hotspot Transaction and kick off the STK push.

	Called by the captive portal (wifi_login.html) once a customer picks a
	plan and enters their Mobile Money number.
	"""
	if not (phone and package_idx and client_mac and (ap_mac or omada_site or nas_id)):
		frappe.throw(_("Missing required parameters."))

	security.check_mac(client_mac)
	phone = security.clean_phone(phone)
	# Each attempt makes someone's phone ring with a payment prompt.
	security.limit("pay-phone", phone, 4, 600)
	security.limit("pay-device", normalize_mac(client_mac), 8, 600)
	security.limit("pay-ip", security.client_ip(), 120, 600)

	found = find_site(omada_site, ap_mac, nas_id=nas_id)
	if not found:
		frappe.throw(_("This access point is not registered or is currently inactive."))

	site = frappe.get_doc("Hotspot Site", found.name)
	_require_ap_mac(site, ap_mac)

	if not site.enable_online_payment:
		frappe.throw(_("Mfumo wa kulipa kwa pesa upo katika matengenezo."))

	subscriptions.check_not_paused(site.name)

	if is_sabbath_now(site):
		frappe.throw(_(SABBATH_MESSAGE))

	package = None
	for row in site.packages:
		if str(row.idx) == str(package_idx) or row.name == package_idx:
			package = row
			break

	if not package:
		frappe.throw(_("The selected package could not be found."))

	txn = frappe.get_doc(
		{
			"doctype": "Hotspot Transaction",
			"site": site.name,
			"phone_number": phone,
			"client_mac": client_mac,
			"ap_mac": ap_mac,
			"ssid_name": ssid_name,
			"radio_id": radio_id,
			"package_name": package.package_name,
			"amount": package.price,
			"duration_minutes": package.duration_minutes,
			"status": "Pending",
		}
	)
	txn.insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep

	try:
		stk_result = trigger_stk_push(phone=phone, amount=package.price, transaction_id=txn.name)
	except Exception:
		frappe.log_error(title=f"OrionLink STK Push Failed: {txn.name}", message=frappe.get_traceback())
		txn.db_set("status", "Failed", commit=True)
		frappe.throw(_("Could not reach the payment gateway. Please try again in a moment."))

	if stk_result.get("reference_id"):
		txn.db_set("reference_id", stk_result.get("reference_id"), commit=True)

	return {
		"transaction_id": txn.name,
		"status_token": security.transaction_token(txn.name),
		"status": txn.status,
		"message": stk_result.get(
			"message", _("STK push sent. Please check your phone to complete the payment.")
		),
	}


def trigger_stk_push(phone, amount, transaction_id):
	"""Trigger a Mobile Money STK push via the configured payment gateway.

	Reads gateway credentials from the ``Hotspot Payment Settings`` single.
	While the gateway is disabled (or unconfigured) this raises, except in
	developer mode, where it only logs so the portal can be tried out.
	Returns a dict with ``reference_id`` (the gateway's tracking id, stored
	on the transaction) and ``message`` (shown to the customer).
	"""
	settings = frappe.get_single("Hotspot Payment Settings")
	api_key = (settings.get_password("api_key") or "").strip() if settings.enabled else ""

	if not settings.enabled or not api_key:
		if not frappe.conf.developer_mode:
			raise Exception("Mobile payments are not set up in Hotspot Payment Settings.")
		frappe.logger("orionlink").info(
			f"Payment gateway disabled/unconfigured; STK push stub for {phone} "
			f"amount={amount} txn={transaction_id}"
		)
		return {
			"reference_id": None,
			"message": _("STK push sent. Please check your phone to complete the payment."),
		}

	base_url = _gateway_base_url(settings)
	timeout = max(5, min(int(settings.request_timeout or 30), 120))
	currency = (settings.default_currency or "TZS").strip().upper()

	# Abliner echoes `reference` back as `customer_reference` on the deposit,
	# the webhook and the transactions lookup — that's how we find the txn.
	body = json.dumps(
		{
			"amount": round(amount),
			"method": "mobile",
			"currency": currency,
			"phone": phone,
			"reference": transaction_id,
			"callback_url": get_url("/api/method/orionlink.api.payment_callback"),
		},
		separators=(",", ":"),
	)
	headers = {
		"Authorization": f"Bearer {api_key}",
		"Content-Type": "application/json",
		"Idempotency-Key": transaction_id,
	}

	# API keys created from 5 Oct 2026 must sign deposits with the whsec_
	# secret: HMAC-SHA256 of "<timestamp>.<raw body>".
	signing_secret = (settings.get_password("webhook_secret", raise_exception=False) or "").strip()
	if signing_secret:
		timestamp = str(int(time.time()))
		headers["x-abliner-timestamp"] = timestamp
		headers["x-abliner-signature"] = hmac.new(
			signing_secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256
		).hexdigest()

	response = requests.post(f"{base_url}/deposits", headers=headers, data=body, timeout=timeout)
	try:
		result = response.json() or {}
	except ValueError:
		result = {}

	if not response.ok or result.get("status") == "error":
		raise Exception(
			f"Abliner deposit failed (HTTP {response.status_code}): "
			f"{result.get('code') or ''} {result.get('message') or response.text[:500]}"
		)

	data = result.get("data") or {}
	reference = data.get("id")

	return {
		"reference_id": reference,
		"message": _("STK push sent. Please check your phone to complete the payment."),
	}


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def payment_callback():
	"""Webhook invoked by the payment gateway when a payment resolves.

	Verifies the HMAC signature (no webhook secret means nothing can be
	verified, so everything is refused), then moves the matching Hotspot Transaction to Paid/Failed and, on success,
	automatically enqueues Omada MAC authorization. Idempotent: a duplicate
	delivery of an already-processed event is a no-op.
	"""
	settings = frappe.get_single("Hotspot Payment Settings")
	raw_body = frappe.request.get_data(as_text=True) or ""

	webhook_secret = (settings.get_password("webhook_secret", raise_exception=False) or "").strip()
	if not (webhook_secret and _verify_webhook_signature(webhook_secret, raw_body)):
		frappe.local.response["http_status_code"] = 401
		return {"status": "error", "message": "Invalid webhook signature"}

	try:
		payload = json.loads(raw_body) if raw_body else dict(frappe.local.form_dict)
	except json.JSONDecodeError:
		frappe.local.response["http_status_code"] = 400
		return {"status": "error", "message": "Invalid JSON payload"}

	# Abliner events: transaction.completed / transaction.failed (deposits).
	event_type = str(payload.get("event") or "").strip().lower()
	data = payload.get("data") or {}

	transaction_id = str(data.get("customer_reference") or "").strip()
	reference_id = str(data.get("id") or "").strip()
	gateway_status = str(data.get("status") or "").strip().lower() or event_type.removeprefix("transaction.")

	# A vendor's own subscription goes through the same gateway account.
	payment = transaction_id and frappe.db.exists(subscriptions.PAYMENT, transaction_id)
	if payment:
		if gateway_status in ("completed", "failed"):
			subscriptions.settle_payment(payment, gateway_status == "completed", reference_id)
		return {"status": "ok"}

	txn_name = None
	if transaction_id and frappe.db.exists("Hotspot Transaction", transaction_id):
		txn_name = transaction_id
	elif reference_id:
		txn_name = frappe.db.get_value("Hotspot Transaction", {"reference_id": reference_id})

	if not txn_name:
		frappe.log_error(
			title="OrionLink Payment Callback: Transaction Not Found", message=frappe.as_json(payload)
		)
		frappe.local.response["http_status_code"] = 404
		return {"status": "error", "message": "Transaction not found"}

	# Locked, so the fallback poller can't process the same payment meanwhile.
	txn = frappe.get_doc("Hotspot Transaction", txn_name, for_update=True)

	if txn.status != "Pending":
		# Already processed by an earlier delivery of this event, or by the
		# fallback poller — avoid double-authorizing the client.
		return {"status": "ok", "message": "Already processed"}

	if event_type == "transaction.completed" or gateway_status == "completed":
		_mark_transaction_paid(txn, reference_id, settings)
		return {"status": "success"}

	if event_type == "transaction.failed" or gateway_status == "failed":
		txn.status = "Failed"
		txn.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		return {"status": "failed"}

	return {"status": "pending"}


def _mark_transaction_paid(txn, reference_id, settings):
	txn.status = "Paid"
	if reference_id:
		txn.reference_id = reference_id

	txn.save(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep

	if settings.auto_authorize_on_payment:
		frappe.enqueue(
			"orionlink.api.authorize_mac_on_omada",
			queue="short",
			enqueue_after_commit=True,
			transaction_id=txn.name,
		)


def _success_redirect_url(site_url):
	"""Where to send a connected customer: the site's own URL, else the
	default from Hotspot Omada Settings."""
	return (
		site_url
		or frappe.db.get_single_value("Hotspot Omada Settings", "default_success_redirect_url")
		or DEFAULT_SUCCESS_REDIRECT_URL
	)


def _gateway_base_url(settings):
	return (settings.base_url or DEFAULT_GATEWAY_BASE_URL).strip().rstrip("/")


def _verify_webhook_signature(webhook_secret, raw_body):
	"""Abliner signs webhooks as hex HMAC-SHA256 of "<timestamp>.<raw body>"."""
	signature = (frappe.get_request_header("X-Webhook-Signature") or "").strip()
	timestamp = (frappe.get_request_header("X-Webhook-Timestamp") or "").strip()
	if not (signature and timestamp.isdigit()):
		return False

	if abs(time.time() - int(timestamp)) > WEBHOOK_MAX_AGE_SECONDS:
		return False

	signed_payload = f"{timestamp}.{raw_body}".encode()
	expected = hmac.new(webhook_secret.encode(), signed_payload, hashlib.sha256).hexdigest()
	return hmac.compare_digest(expected, signature)


def sync_pending_payments():
	"""Fallback poller: check the gateway for transactions the webhook missed.

	Runs every 5 minutes (see hooks.py scheduler_events). Skips gateways
	that are disabled, and skips brand-new transactions to give the webhook
	a chance to arrive first. Transactions still Pending well past
	PAYMENT_POLL_MAX_AGE_MINUTES are given up on and marked Failed.
	"""
	settings = frappe.get_single("Hotspot Payment Settings")
	api_key = (settings.get_password("api_key") or "").strip() if settings.enabled else ""
	if not settings.enabled or not settings.poll_pending_payments or not api_key:
		return

	cutoff_recent = add_to_date(now_datetime(), seconds=-PAYMENT_POLL_GRACE_SECONDS)
	cutoff_old = add_to_date(now_datetime(), minutes=-PAYMENT_POLL_MAX_AGE_MINUTES)

	pending = [
		row.update(doctype=doctype) or row
		for doctype in ("Hotspot Transaction", subscriptions.PAYMENT)
		for row in frappe.get_all(
			doctype,
			filters={"status": "Pending", "creation": ["<=", cutoff_recent]},
			fields=["name", "reference_id", "creation"],
			limit_page_length=200,
		)
	]

	base_url = _gateway_base_url(settings)
	timeout = max(5, min(int(settings.request_timeout or 30), 120))

	for row in pending:
		# Look up by Abliner's id when we have it, otherwise by the reference
		# we sent (the txn name) — covers a deposit whose response was lost.
		params = {"id": row.reference_id} if row.reference_id else {"customer_reference": row.name}
		try:
			response = requests.get(
				f"{base_url}/transactions",
				headers={"Authorization": f"Bearer {api_key}"},
				params=params,
				timeout=timeout,
			)
			response.raise_for_status()
			matches = (response.json() or {}).get("data") or []
			match = matches[0] if matches else {}
			gateway_status = str(match.get("status") or "").strip().lower()
			reference_id = row.reference_id or str(match.get("id") or "")
		except Exception:
			frappe.log_error(
				title=f"OrionLink Payment Poll Failed: {row.name}", message=frappe.get_traceback()
			)
			continue

		if row.doctype == subscriptions.PAYMENT:
			if gateway_status == "completed":
				subscriptions.settle_payment(row.name, True, reference_id)
			elif gateway_status == "failed" or row.creation <= cutoff_old:
				subscriptions.settle_payment(row.name, False, reference_id)
			frappe.db.commit()  # nosemgrep
		elif gateway_status == "completed":
			txn = frappe.get_doc("Hotspot Transaction", row.name, for_update=True)
			if txn.status == "Pending":
				_mark_transaction_paid(txn, reference_id, settings)
		elif gateway_status == "failed":
			frappe.db.set_value("Hotspot Transaction", row.name, "status", "Failed")
		elif row.creation <= cutoff_old:
			frappe.db.set_value("Hotspot Transaction", row.name, "status", "Failed")

	frappe.db.commit()  # nosemgrep


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def redeem_voucher(
	voucher_code: str | int,
	client_mac: str,
	ap_mac: str | None = None,
	ssid_name: str | None = None,
	radio_id: int | float | str | None = None,
	omada_site: str | None = None,
	nas_id: str | None = None,
):
	"""Redeem a pre-generated Hotspot Voucher in place of an STK Push payment."""
	if not (voucher_code and client_mac and (ap_mac or omada_site or nas_id)):
		frappe.throw(_("Missing required parameters."))

	found = find_site(omada_site, ap_mac, nas_id=nas_id, fields=["name", "controller_type"])
	if not found:
		frappe.throw(_("This access point is not registered or is currently inactive."))
	_require_ap_mac(found, ap_mac)
	site_name = found.name

	security.check_mac(client_mac)
	voucher_code = str(voucher_code).strip().upper()
	_check_code_guesses(client_mac)

	if frappe.db.exists("Hotspot Staff Voucher", voucher_code):
		return _redeem_staff_voucher(voucher_code, site_name, client_mac, ap_mac, ssid_name, radio_id)

	# Staff vouchers (free access) stay usable; customer vouchers wait
	# until the Sabbath ends and remain Unused meanwhile.
	if is_sabbath_now(site_name):
		frappe.throw(_(SABBATH_MESSAGE))

	if not frappe.db.exists("Hotspot Voucher", voucher_code):
		_count_code_guess(client_mac)
		frappe.throw(_("Invalid voucher code."))

	# Locked, so two devices entering the code together can't both use it.
	voucher = frappe.get_doc("Hotspot Voucher", voucher_code, for_update=True)

	if voucher.site != site_name:
		_count_code_guess(client_mac)
		frappe.throw(_("This voucher is not valid for this access point."))

	if voucher.status != "Unused":
		frappe.throw(_("This voucher has already been {0}.").format(voucher.status.lower()))

	if voucher.expires_on and getdate(voucher.expires_on) < getdate(nowdate()):
		voucher.db_set("status", "Expired", commit=True)
		frappe.throw(_("This voucher has expired."))

	txn = frappe.get_doc(
		{
			"doctype": "Hotspot Transaction",
			"site": site_name,
			"phone_number": "Voucher",
			"client_mac": client_mac,
			"ap_mac": ap_mac,
			"ssid_name": ssid_name,
			"radio_id": radio_id,
			"package_name": voucher.package_name,
			"amount": voucher.price,
			"duration_minutes": voucher.duration_minutes,
			"status": "Paid",
			"reference_id": f"VOUCHER:{voucher.name}",
		}
	)
	txn.insert(ignore_permissions=True)

	voucher.status = "Used"
	voucher.used_on = now_datetime()
	voucher.used_by_mac = client_mac
	voucher.ap_mac = ap_mac
	voucher.transaction = txn.name
	voucher.save(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep

	result = {
		"transaction_id": txn.name,
		"status_token": security.transaction_token(txn.name),
		"status": "Paid",
		"message": _("Voucher accepted. You are now being connected."),
	}

	# Voucher redemption is already a synchronous, immediate-response
	# flow (unlike payment, which waits on a webhook) -- authorize now so
	# we can hand the portal page a redirect_url in this same response.
	# On failure, fall back to the async retry queue instead of leaving
	# an already-consumed voucher stuck with no authorization attempt.
	site = frappe.get_doc("Hotspot Site", site_name)
	try:
		_authorize_transaction(txn, site)
		result.update(_connect_details(txn, site))
	except Exception:
		frappe.log_error(
			title=f"OrionLink Omada Authorization Failed: {txn.name}",
			message=frappe.get_traceback(),
		)
		frappe.enqueue(
			"orionlink.api.authorize_mac_on_omada",
			queue="short",
			enqueue_after_commit=True,
			transaction_id=txn.name,
		)

	return result


def _check_code_guesses(client_mac):
	security.refuse_if_over("code-device", normalize_mac(client_mac), 10)
	security.refuse_if_over("code-ip", security.client_ip(), 40)


def _count_code_guess(client_mac):
	"""Wrong codes are counted; correct ones never are, so a busy hotspot
	isn't slowed down."""
	security.limit("code-device", normalize_mac(client_mac), 10, 600)
	security.limit("code-ip", security.client_ip(), 40, 600)


def _redeem_staff_voucher(voucher_code, site_name, client_mac, ap_mac, ssid_name=None, radio_id=None):
	"""Free, reusable staff access: unlike a customer Hotspot Voucher the code
	is never consumed -- each redemption logs the device in for the staff
	voucher's ``session_minutes`` at zero cost, up to ``max_devices``
	distinct devices. The zero-amount Hotspot Transaction
	(phone_number="Staff") is what Omada authorizes against."""
	staff_voucher = frappe.get_doc("Hotspot Staff Voucher", voucher_code, for_update=True)

	if staff_voucher.site != site_name:
		_count_code_guess(client_mac)
		frappe.throw(_("This voucher is not valid for this access point."))

	device = staff_voucher.check_can_connect(client_mac)
	site = frappe.get_doc("Hotspot Site", site_name)

	txn = frappe.get_doc(
		{
			"doctype": "Hotspot Transaction",
			"site": site_name,
			"phone_number": "Staff",
			"client_mac": client_mac,
			"ap_mac": ap_mac,
			"ssid_name": ssid_name,
			"radio_id": radio_id,
			"package_name": "Staff Access",
			"amount": 0,
			"duration_minutes": cint(staff_voucher.session_minutes),
			"status": "Paid",
			"reference_id": f"STAFF:{staff_voucher.name}",
		}
	)
	txn.insert(ignore_permissions=True)

	now = now_datetime()
	if not device:
		device = staff_voucher.append("devices", {"client_mac": client_mac, "first_used_on": now})
	device.last_used_on = now
	staff_voucher.last_used_on = now
	staff_voucher.use_count = cint(staff_voucher.use_count) + 1
	staff_voucher.save(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep

	result = {
		"transaction_id": txn.name,
		"status_token": security.transaction_token(txn.name),
		"status": "Paid",
		"message": _("Welcome {0}. You are now being connected.").format(staff_voucher.staff_name),
	}

	# Same synchronous-authorize-now shortcut redeem_voucher uses.
	try:
		_authorize_transaction(txn, site)
		result.update(_connect_details(txn, site))
	except Exception:
		frappe.log_error(
			title=f"OrionLink Staff Omada Authorization Failed: {txn.name}",
			message=frappe.get_traceback(),
		)
		frappe.enqueue(
			"orionlink.api.authorize_mac_on_omada",
			queue="short",
			enqueue_after_commit=True,
			transaction_id=txn.name,
		)

	return result


FREE_TRIAL_AD_SECONDS = 5
# How long a watched ad stays valid for claiming the free trial.
FREE_TRIAL_AD_WINDOW_MINUTES = 15


def _watched_free_trial_ad(site_name, client_mac):
	"""True when the site has no full-screen ads, or this device's portal
	logged a view of one at least FREE_TRIAL_AD_SECONDS ago (the portal
	logs the view when the ad appears and claims when its countdown ends)."""
	from orionlink.www.landing import free_trial_ads, get_active_ads

	ads = [ad.name for ad in free_trial_ads(get_active_ads(site_name))]
	if not ads:
		return True
	now = now_datetime()
	return bool(
		frappe.db.exists(
			"Hotspot Ad View Log",
			{
				"ad": ["in", ads],
				"client_mac": client_mac,
				# 1 s slack for the gap between the browser's timer and the
				# log row's own timestamp.
				"viewed_on": [
					"between",
					[
						add_to_date(now, minutes=-FREE_TRIAL_AD_WINDOW_MINUTES),
						add_to_date(now, seconds=-(FREE_TRIAL_AD_SECONDS - 1)),
					],
				],
			},
		)
	)


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def claim_free_trial(
	ap_mac: str | None = None,
	client_mac: str | None = None,
	ssid_name: str | None = None,
	radio_id: int | float | str | None = None,
	omada_site: str | None = None,
	nas_id: str | None = None,
):
	"""One-time free-trial connection: authorizes a brand-new device for
	``Hotspot Site.free_trial_minutes`` (default 15), same as a paid voucher
	but at zero cost and with no code to enter. The resulting Hotspot
	Transaction (phone_number="Free Trial") doubles as the device's
	registration -- :func:`orionlink.utils.has_used_free_trial` checks it to
	block a second claim from the same MAC, and the portal itself won't
	render the button again once that check fails.
	"""
	if not (client_mac and (ap_mac or omada_site or nas_id)):
		frappe.throw(_("Missing required parameters."))

	found = find_site(omada_site, ap_mac, nas_id=nas_id)
	if not found:
		frappe.throw(_("This access point is not registered or is currently inactive."))

	security.check_mac(client_mac)
	security.limit("trial-ip", security.client_ip(), 60, 600)

	# Locked, so repeated taps can't claim the one-time trial twice.
	site = frappe.get_doc("Hotspot Site", found.name, for_update=True)
	_require_ap_mac(site, ap_mac)

	if not site.enable_free_trial:
		frappe.throw(_("Free trial is not available on this network."))
	subscriptions.check_not_paused(site.name)

	if has_used_free_trial(site.name, client_mac):
		frappe.throw(_("This device has already used its free trial on this network."))

	if not _watched_free_trial_ad(site.name, client_mac):
		frappe.throw(_("Please watch the short ad to get your free internet."))

	duration_minutes = cint(site.free_trial_minutes) or 15

	txn = frappe.get_doc(
		{
			"doctype": "Hotspot Transaction",
			"site": site.name,
			"phone_number": "Free Trial",
			"client_mac": client_mac,
			"ap_mac": ap_mac,
			"ssid_name": ssid_name,
			"radio_id": radio_id,
			"package_name": "Free Trial",
			"amount": 0,
			"duration_minutes": duration_minutes,
			"status": "Paid",
			"reference_id": f"FREE_TRIAL:{client_mac}",
		}
	)
	txn.insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep

	result = {
		"transaction_id": txn.name,
		"status_token": security.transaction_token(txn.name),
		"status": "Paid",
		"duration_minutes": duration_minutes,
		"message": _("Free trial activated. You are now being connected."),
	}

	# Same synchronous-authorize-now shortcut redeem_voucher uses: this
	# is an immediate-response flow, not a payment waiting on a webhook,
	# so authorize right away and hand back a redirect_url directly.
	try:
		_authorize_transaction(txn, site)
		result.update(_connect_details(txn, site))
	except Exception:
		frappe.log_error(
			title=f"OrionLink Free Trial Omada Authorization Failed: {txn.name}",
			message=frappe.get_traceback(),
		)
		frappe.enqueue(
			"orionlink.api.authorize_mac_on_omada",
			queue="short",
			enqueue_after_commit=True,
			transaction_id=txn.name,
		)

	return result


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def log_ad_view(
	ad: str,
	ap_mac: str | None = None,
	client_mac: str | None = None,
	omada_site: str | None = None,
	nas_id: str | None = None,
):
	"""Record an ad impression on the captive portal and bump its view count."""
	if not ad or not frappe.db.exists("Hotspot Ad", ad):
		return {"ok": False}
	security.limit("ad-ip", security.client_ip(), 300, 300)

	site_name = None
	if ap_mac or omada_site or nas_id:
		found = find_site(omada_site, ap_mac, active_only=False, nas_id=nas_id)
		site_name = found.name if found else None

	frappe.get_doc(
		{
			"doctype": "Hotspot Ad View Log",
			"ad": ad,
			"site": site_name,
			"ap_mac": ap_mac,
			"client_mac": client_mac,
		}
	).insert(ignore_permissions=True)

	frappe.db.set_value("Hotspot Ad", ad, "views_count", frappe.db.count("Hotspot Ad View Log", {"ad": ad}))
	frappe.db.commit()  # nosemgrep

	return {"ok": True}


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def send_chat_message(
	ap_mac: str | None = None,
	client_mac: str | None = None,
	message: str | int | None = None,
	omada_site: str | None = None,
	nas_id: str | None = None,
):
	"""Guest sends a chat message to the site's admin from the captive portal.

	Guests are anonymous -- the thread is keyed on (site, client_mac), the
	same identity every other guest-facing record in this app uses.
	"""
	if not (client_mac and message and (ap_mac or omada_site or nas_id)):
		frappe.throw(_("Missing required parameters."))

	security.check_mac(client_mac)
	security.limit("chat-device", normalize_mac(client_mac), 20, 300)
	security.limit("chat-ip", security.client_ip(), 100, 300)

	message = str(message).strip()
	if not message:
		frappe.throw(_("Message cannot be empty."))
	message = message[:CHAT_MESSAGE_MAX_LENGTH]

	found = find_site(omada_site, ap_mac, active_only=False, nas_id=nas_id)
	if not found:
		frappe.throw(_("This access point is not registered or is currently inactive."))

	doc = frappe.get_doc(
		{
			"doctype": "Hotspot Chat Message",
			"site": found.name,
			"client_mac": client_mac,
			"direction": "Guest",
			"message": message,
		}
	)
	doc.insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep

	return {"name": doc.name, "creation": get_datetime_str(doc.creation)}


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def get_chat_messages(
	ap_mac: str | None = None,
	client_mac: str | None = None,
	after: str | date | None = None,
	omada_site: str | None = None,
	nas_id: str | None = None,
):
	"""Guest polls this to load/refresh their chat thread with the admin.

	``after`` (a previously-seen message's name) limits the response to
	messages created strictly after it, for cheap incremental polling once
	the initial history has been loaded.
	"""
	if not (client_mac and (ap_mac or omada_site or nas_id)):
		frappe.throw(_("Missing required parameters."))

	found = find_site(omada_site, ap_mac, active_only=False, nas_id=nas_id)
	if not found:
		return {"messages": []}

	filters = {"site": found.name, "client_mac": client_mac}
	if after and frappe.db.exists("Hotspot Chat Message", after):
		filters["creation"] = [">", frappe.db.get_value("Hotspot Chat Message", after, "creation")]

	rows = frappe.get_all(
		"Hotspot Chat Message",
		filters=filters,
		fields=["name", "direction", "message", "creation"],
		order_by="creation asc",
		limit_page_length=200,
	)
	for row in rows:
		row["creation"] = get_datetime_str(row["creation"])

	return {"messages": rows}


def _require_ap_mac(site, ap_mac):
	"""The Omada Controller authorizes a client on a given AP. RADIUS
	devices (MikroTik, RADIUS) log the client in themselves."""
	from orionlink.radius_auth import uses_radius

	if not ap_mac and not uses_radius(site):
		frappe.throw(_("Missing required parameters."))


def _authorize_transaction(txn, site):
	"""Let this Paid transaction's device online, then flag the transaction
	so the portal page's status poll (see get_omada_connection_status) knows
	it can move on.

	Omada sites: authorize the client's MAC on the Omada Controller.
	MikroTik and RADIUS sites:
	  issue a one-time RADIUS password and record authorized_until; the portal
	  page then POSTs those credentials to the device's own login page.
	"""
	from orionlink.radius_auth import RADIUS_CONTROLLER_TYPES, issue_login

	if site.get("controller_type") in RADIUS_CONTROLLER_TYPES:
		issue_login(txn)
		until = add_to_date(now_datetime(), minutes=max(int(txn.duration_minutes or 0), 1))
		txn.db_set({"authorized_until": until, "omada_authorized": 1}, commit=True)
		return

	_authorize_on_omada(txn, site)
	txn.db_set("omada_authorized", 1, commit=True)
	_apply_package_bandwidth(txn, site)


def _connect_details(txn, site):
	"""What the portal page needs to finish connecting an authorized device.

	Omada: a redirect URL — the browser is sent there once the MAC is authorized.
	MikroTik and RADIUS: a login form the portal page
	  POSTs to the device's own login page, which checks credentials with OrionLink's
	  RADIUS server and then grants the client access.
	"""
	from orionlink.radius_auth import login_form, uses_radius

	success_url = _success_redirect_url(site.get("success_redirect_url"))
	if uses_radius(site):
		login = login_form(
			txn,
			success_url,
			login_url=site.get("radius_login_url"),
			controller_type=site.get("controller_type"),
		)
		return {"login": login}
	return {"redirect_url": success_url}


def _authorize_on_omada(txn, site):
	"""Call omada_service.authorize_client for this transaction/site."""
	controller = site_controller(site)
	authorize_client(
		omada_host=controller["omada_host"],
		controller_id=controller["controller_id"],
		operator_username=controller["operator_username"],
		operator_password=controller["operator_password"],
		client_mac=txn.client_mac,
		ap_mac=txn.ap_mac,
		ssid_name=txn.ssid_name,
		site_name=controller["site_id"],
		duration_minutes=txn.duration_minutes,
		radio_id=txn.radio_id,
	)


def _apply_package_bandwidth(txn, site):
	"""When the site enforces package bandwidth, caps the client on Omada to
	its package's Download/Upload Kbps (found by package name; Free Trial,
	Staff Access etc. have no package row, so any earlier cap is removed).
	Never fails the authorization -- the customer is already online."""
	if not (site.get("enforce_bandwidth_limits") and site.omada_site_id):
		return
	# Rate limits are set through the Open API; without its keys there is
	# nothing to call (and every authorization would log an error).
	if not frappe.db.get_single_value("Hotspot Omada Settings", "client_id"):
		return
	package = next((p for p in site.packages if p.package_name == txn.package_name), None)
	digits = normalize_mac(txn.client_mac).upper()
	try:
		set_client_rate_limit(
			site.omada_site_id,
			"-".join(digits[i : i + 2] for i in range(0, 12, 2)),
			package.bandwidth_down_kbps if package else 0,
			package.bandwidth_up_kbps if package else 0,
		)
	except Exception:
		frappe.log_error(
			title=f"OrionLink bandwidth limit failed: {txn.name}", message=frappe.get_traceback()
		)


def authorize_mac_on_omada(transaction_id):
	"""Get a paying client online: authorize its MAC on the Omada controller
	(Omada sites) or issue a one-time login (MikroTik and RADIUS sites).

	Enqueued from :func:`payment_callback`/:func:`sync_pending_payments` once
	a transaction is marked Paid, and as a retry fallback when the
	synchronous attempt in :func:`redeem_voucher` fails. Endpoints/payload
	per TP-Link's official "API and Code Sample for External Portal Server
	(Omada Controller 5.0.15 or above)":
	https://support.omadanetworks.com/us/document/13080/
	"""
	txn = frappe.get_doc("Hotspot Transaction", transaction_id)
	site = frappe.get_doc("Hotspot Site", txn.site)

	try:
		_authorize_transaction(txn, site)
		frappe.logger("orionlink").info(f"Authorized {txn.client_mac} on {site.name} ({transaction_id})")
	except Exception:
		frappe.log_error(
			title=f"OrionLink Omada Authorization Failed: {transaction_id}",
			message=frappe.get_traceback(),
		)


@frappe.whitelist(allow_guest=True)  # nosemgrep -- public by design
def get_omada_connection_status(transaction_id: str, client_mac: str | None = None, token: str | None = None):
	"""Polled by the portal page: reports whether authorize_mac_on_omada
	has completed for this transaction yet and, once it has, the redirect URL
	to send the browser to. ``token`` is the ``status_token`` returned when
	the transaction was created: the answer can hold the customer's login.
	"""
	if not security.is_transaction_token(transaction_id, token):
		frappe.throw(_("Transaction not found."))

	txn = frappe.db.get_value(
		"Hotspot Transaction",
		transaction_id,
		["name", "status", "omada_authorized", "site", "client_mac"],
		as_dict=True,
	)
	if not txn or normalize_mac(txn.client_mac) != normalize_mac(client_mac):
		frappe.throw(_("Transaction not found."))

	if txn.status == "Failed":
		return {"ready": False, "failed": True}

	if not txn.omada_authorized:
		return {"ready": False}

	site = frappe.db.get_value(
		"Hotspot Site",
		txn.site,
		["controller_type", "success_redirect_url", "radius_login_url"],
		as_dict=True,
	)
	return {"ready": True, **_connect_details(txn, site)}


def restrict_desk_access():
	"""before_request hook: send vendors who open the Desk to their dashboard.

	Vendors are Website Users, whom Frappe already keeps out of the Desk; this
	only replaces its error page. System Users (admins and the staff of other
	apps on the site) are left alone."""
	request = getattr(frappe.local, "request", None)
	if not request or request.path.strip("/").split("/")[0] not in ("app", "desk"):
		return

	user = frappe.session.user
	if user == "Guest" or frappe.get_cached_value("User", user, "user_type") == "System User":
		return

	if security.VENDOR_ROLE in frappe.get_roles(user):
		# frappe.Redirect only works while a web page is being rendered.
		abort(redirect("/vendor-dashboard"))


# --- Vendor web pages (/vendor-dashboard and the pages beside it) ------------
# Vendors have no write permission on any DocType. Every change goes through
# one of these, and get_site_for_write lets a vendor reach only their own site.


@frappe.whitelist(methods=["POST"])
def update_site_settings(
	site: str,
	site_name: str | None = None,
	phone_number: str | int | None = None,
	portal_tagline: str | None = None,
	mobile_money_account: str | int | None = None,
	enable_online_payment: int | float | str | None = 0,
	enable_free_trial: int | float | str | None = 0,
	free_trial_minutes: int | float | str | None = 10,
	sms_notifications_enabled: int | float | str | None = 0,
):
	"""Update basic site settings from the /site_settings web page."""
	site_doc = security.get_site_for_write(site)

	if site_name:
		site_doc.site_name = site_name.strip()
	if phone_number is not None:
		site_doc.phone_number = phone_number
	if portal_tagline is not None:
		site_doc.portal_tagline = portal_tagline
	if mobile_money_account is not None:
		site_doc.mobile_money_account = mobile_money_account
	site_doc.enable_online_payment = cint(bool(cint(enable_online_payment)))
	site_doc.enable_free_trial = cint(bool(cint(enable_free_trial)))
	site_doc.free_trial_minutes = min(max(cint(free_trial_minutes) or 10, 1), 1440)
	site_doc.sms_notifications_enabled = cint(bool(cint(sms_notifications_enabled)))
	site_doc.save(ignore_permissions=True)
	return {"updated": site}


PACKAGE_VALUE_FIELDS = (
	"package_type",
	"price",
	"duration_minutes",
	"bandwidth_down_kbps",
	"bandwidth_up_kbps",
	"device_limit",
	"data_limit_mb",
)


@frappe.whitelist(methods=["POST"])
def add_package(
	site: str,
	package_name: str,
	package_type: str,
	price: int | float | str,
	duration_minutes: int | float | str,
	bandwidth_down_kbps: int | float | str | None = 0,
	bandwidth_up_kbps: int | float | str | None = 0,
	device_limit: int | float | str | None = 0,
	data_limit_mb: int | float | str | None = 0,
):
	"""Add a package to the site's list.

	Hotspot Packages are shared by every vendor, so one that already exists
	is never changed here: it is reused if it is identical, and otherwise the
	vendor must pick another name."""
	site_doc = security.get_site_for_write(site)

	package_name = (package_name or "").strip()
	values = {
		"package_type": package_type,
		"price": flt(price),
		"duration_minutes": cint(duration_minutes),
		"bandwidth_down_kbps": cint(bandwidth_down_kbps),
		"bandwidth_up_kbps": cint(bandwidth_up_kbps),
		"device_limit": cint(device_limit),
		"data_limit_mb": cint(data_limit_mb),
	}
	if not package_name or values["price"] <= 0 or values["duration_minutes"] <= 0:
		frappe.throw(_("A package needs a name, a price and a duration greater than zero."))
	if any(row.package_name == package_name for row in site_doc.packages):
		frappe.throw(_("{0} is already one of your packages.").format(package_name))

	existing = frappe.db.get_value("Hotspot Package", package_name, PACKAGE_VALUE_FIELDS, as_dict=True)
	if existing:
		if any((existing[field] or 0) != (values[field] or 0) for field in PACKAGE_VALUE_FIELDS):
			frappe.throw(
				_("The name {0} is taken by a package with a different price or limits. Try {1}.").format(
					package_name, f"{package_name} {site_doc.site_name}"
				)
			)
		name = package_name
	else:
		package = frappe.get_doc({"doctype": "Hotspot Package", "package_name": package_name, **values})
		name = package.insert(ignore_permissions=True).name

	site_doc.append("packages", {"package_name": name, **values})
	site_doc.save(ignore_permissions=True)
	return {"package": name}


@frappe.whitelist(methods=["POST"])
def remove_package(site: str, package_name: str):
	"""Remove a package from the site's packages list."""
	site_doc = security.get_site_for_write(site)

	site_doc.packages = [p for p in site_doc.packages if p.package_name != package_name]
	if not site_doc.packages:
		frappe.throw(_("Cannot remove the last package. A site must have at least one package."))
	site_doc.save(ignore_permissions=True)
	return {"removed": package_name}


@frappe.whitelist(methods=["POST"])
def add_device(site: str, ap_mac: str, label: str | int | None = ""):
	"""Add an Access Point to the site's devices child table."""
	site_doc = security.get_site_for_write(site)

	ap_mac = (ap_mac or "").strip().upper()
	if not ap_mac:
		frappe.throw(_("AP MAC Address is required."))
	security.check_mac(ap_mac)

	site_doc.append("devices", {"ap_mac": ap_mac, "label": (label or "").strip(), "is_active": 1})
	site_doc.save(ignore_permissions=True)  # refuses a MAC that is already registered
	return {"added": ap_mac}


@frappe.whitelist(methods=["POST"])
def remove_device(site: str, ap_mac: str):
	"""Remove an Access Point from the site's devices child table."""
	site_doc = security.get_site_for_write(site)

	target = normalize_mac(ap_mac)
	site_doc.devices = [row for row in site_doc.devices if normalize_mac(row.ap_mac) != target]
	site_doc.save(ignore_permissions=True)
	return {"removed": ap_mac}


@frappe.whitelist(methods=["POST"])
def toggle_device(site: str, ap_mac: str, is_active: int | float | str):
	"""Toggle active/inactive status of an Access Point."""
	site_doc = security.get_site_for_write(site)

	target = normalize_mac(ap_mac)
	is_active = cint(bool(cint(is_active)))
	for row in site_doc.devices:
		if normalize_mac(row.ap_mac) == target:
			row.is_active = is_active
	site_doc.save(ignore_permissions=True)
	return {"toggled": ap_mac, "is_active": is_active}


@frappe.whitelist(methods=["POST"])
def create_voucher_batch(site: str, package_name: str, quantity: int | float | str):
	"""Create a Hotspot Voucher Batch and its vouchers, from /vouchers."""
	site_doc = security.get_site_for_write(site)

	quantity = cint(quantity)
	if not 1 <= quantity <= 500:
		frappe.throw(_("Quantity must be between 1 and 500."))
	if not any(row.package_name == package_name for row in site_doc.packages):
		frappe.throw(_("Please choose one of your own packages."))

	batch = frappe.get_doc(
		{
			"doctype": "Hotspot Voucher Batch",
			"site": site,
			"package_name": package_name,
			"quantity": quantity,
		}
	).insert(ignore_permissions=True)
	return {"batch": batch.name, "count": batch.generate_vouchers()}


@frappe.whitelist()
def get_batch_vouchers(site: str, batch: str):
	"""Return individual vouchers for a batch (for single-voucher editing in /vouchers)."""
	security.get_site_for_write(site)

	vouchers = frappe.get_all(
		"Hotspot Voucher",
		filters={"site": site, "batch": batch},
		fields=["name", "voucher_code", "status", "expires_on", "used_on", "used_by_mac"],
		order_by="name asc",
	)
	for v in vouchers:
		v["expires_on"] = str(v["expires_on"]) if v.get("expires_on") else ""
		v["used_on"] = str(v["used_on"]) if v.get("used_on") else ""
	return vouchers


@frappe.whitelist(methods=["POST"])
def update_voucher(
	site: str, voucher_code: str | int, status: str | None = None, expires_on: str | date | None = None
):
	"""Block, unblock or re-date a single voucher, from the /vouchers page."""
	security.get_site_for_write(site)

	voucher = frappe.get_doc("Hotspot Voucher", voucher_code)
	if voucher.site != site:
		frappe.throw(_("Voucher does not belong to this site."), frappe.PermissionError)
	if voucher.status == "Used":
		frappe.throw(_("This voucher has already been used, so it can't be changed."))

	if status in ("Unused", "Blocked"):
		voucher.status = status
	if expires_on is not None:
		voucher.expires_on = expires_on or None
	voucher.save(ignore_permissions=True)
	return {
		"status": voucher.status,
		"expires_on": str(voucher.expires_on) if voucher.expires_on else "",
	}


@frappe.whitelist()
def get_live_status(site: str):
	"""The dashboard's live tile. Loaded after the page, because a controller
	that is switched off takes seconds to answer."""
	site_doc = security.get_site_for_write(site)
	if uses_radius(site_doc):
		return {"available": False}
	stats = get_omada_live_stats(site_doc)
	return {"available": True, "connected": stats["connected"], "clients": stats["client_count"] or 0}


# --- Signup ------------------------------------------------------------------


def _create_trial_site(site_name, user, phone=None, controller_type="Omada"):
	"""A new vendor's Hotspot Site, on trial, with one starter package."""
	platform = frappe.get_single("Hotspot Platform Settings")
	package_name = (platform.default_pkg_name or "1 Hour").strip()
	if not frappe.db.exists("Hotspot Package", package_name):
		frappe.get_doc(
			{
				"doctype": "Hotspot Package",
				"package_name": package_name,
				"package_type": "Unlimited",
				"price": platform.default_pkg_price or 500,
				"duration_minutes": platform.default_pkg_duration or 60,
				"bandwidth_down_kbps": platform.default_pkg_bandwidth_down or 0,
				"bandwidth_up_kbps": platform.default_pkg_bandwidth_up or 0,
			}
		).insert(ignore_permissions=True)

	return frappe.get_doc(
		{
			"doctype": "Hotspot Site",
			"site_name": site_name,
			"vendor_user": user,
			"phone_number": phone,
			"controller_type": controller_type,
			"is_active": 1,
			"subscription_status": "Trial",
			"trial_expires_on": add_days(nowdate(), cint(platform.trial_days) or 7),
			"packages": [{"package_name": package_name}],  # the rest is fetched from the package
		}
	).insert(ignore_permissions=True)


def _check_new_site_name(site_name):
	site_name = (site_name or "").strip()
	if not site_name:
		frappe.throw(_("Site name is required."))
	if frappe.db.exists("Hotspot Site", {"site_name": site_name}):
		frappe.throw(_("A hotspot with that name already exists. Please choose a different name."))
	return site_name


@frappe.whitelist(methods=["POST"])
def create_site_for_user(site_name: str, controller_type: str | None = "Omada"):
	"""Create a Hotspot Site for a signed-in vendor who has none yet."""
	user = frappe.session.user
	if security.VENDOR_ROLE not in frappe.get_roles(user) and not is_admin_user(user):
		frappe.throw(_("Not permitted."), frappe.PermissionError)

	if frappe.db.exists("Hotspot Site", {"vendor_user": user}):
		frappe.throw(_("You already have a Hotspot Site linked to your account."))

	if controller_type not in DEVICE_TYPES:
		frappe.throw(_("Choose Omada, MikroTik or RADIUS."))
	site = _create_trial_site(_check_new_site_name(site_name), user, controller_type=controller_type)
	return {"site": site.name}


@frappe.whitelist(allow_guest=True, methods=["POST"])  # nosemgrep -- public by design
def register_manager(full_name: str, email: str, password: str | int, phone: str | int, site_name: str):
	"""Public signup: create a vendor's User and Hotspot Site, log them in,
	and return where to go next."""
	security.limit("signup-ip", security.client_ip(), 10, 3600)

	email = (email or "").strip().lower()
	full_name = strip_html(full_name or "").strip()
	if not (email and full_name and password and (site_name or "").strip()):
		frappe.throw(_("All fields are required."))
	validate_email_address(email, throw=True)
	phone = security.clean_phone(phone)
	site_name = _check_new_site_name(site_name)

	if len(password) < 8:
		frappe.throw(_("Password must be at least 8 characters."))
	if frappe.db.exists("User", email):
		frappe.throw(_("An account with this email already exists."))
	if frappe.db.exists("User", {"mobile_no": phone}):
		frappe.throw(_("An account with this phone number already exists."))

	first_name, _space, last_name = full_name.partition(" ")
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": first_name,
			"last_name": last_name,
			"mobile_no": phone,
			"send_welcome_email": 0,
			"new_password": password,  # checked against the site's password policy
			"roles": [{"role": security.VENDOR_ROLE}],
		}
	)
	user.flags.ignore_permissions = True
	user.insert(ignore_permissions=True)
	_create_trial_site(site_name, email, phone=phone)

	frappe.local.login_manager.login_as(email)
	return {"redirect": "/onboarding"}


@frappe.whitelist(methods=["POST"])
def request_withdrawal(site: str, amount: int | float | str, phone_number: str | int, network: str):
	"""Ask for a payout of money collected through mobile payments."""
	security.get_site_for_write(site)
	phone_number = security.clean_phone(phone_number)

	amount = flt(amount, 2)
	if amount <= 0:
		frappe.throw(_("Amount must be greater than zero"))

	# Locked, so two requests sent together can't both spend the balance.
	frappe.db.get_value("Hotspot Site", site, "name", for_update=True)
	available = get_balance(site)["available"]
	if amount > available:
		frappe.throw(_("Amount exceeds your available balance of TZS {0}.").format(f"{available:,.0f}"))

	doc = frappe.get_doc(
		{
			"doctype": "Hotspot Withdrawal",
			"site": site,
			"amount": amount,
			"phone_number": phone_number,
			"network": network,
			"status": "Pending",
			"requested_on": now_datetime(),
		}
	).insert(ignore_permissions=True)
	return doc.name


@frappe.whitelist()
def get_omada_sites_for_picker():
	"""Return a list of {name, siteId} from the Omada Controller so the
	Hotspot Site form can show a picker instead of asking the user to find
	the 24-character site ID manually.

	Tries the Open API first (needs client_id/client_secret); if not configured,
	falls back to the operator login and the hotspot sites endpoint."""
	frappe.only_for("System Manager")
	settings = frappe.get_cached_doc("Hotspot Omada Settings")
	if not settings.controller_url:
		frappe.throw(_("Set the Controller URL in Hotspot Omada Settings first."))

	# Try Open API (richer — works when client_id is configured)
	if settings.client_id:
		from orionlink.omada_openapi import OmadaApiError, list_sites

		try:
			sites = list_sites()
			return [{"name": s.get("name"), "siteId": s.get("siteId")} for s in sites if s.get("siteId")]
		except OmadaApiError as e:
			frappe.throw(_("Omada Open API error: {0}").format(str(e)), title=_("Omada Sites"))
		except Exception as e:
			frappe.throw(_("Error fetching sites from Omada: {0}").format(str(e)), title=_("Omada Sites"))

	# Fall back to operator login — Omada exposes a /hotspot/sites endpoint
	# for the operator to see which sites they have access to.
	from orionlink.omada_auth import _new_session, _operator_login
	from orionlink.omada_auth import _settings as _auth_settings
	from orionlink.omada_openapi import OmadaApiError, controller_info

	password = settings.get_password("operator_password", raise_exception=False)
	if not (settings.operator_name and password):
		frappe.throw(_("Set the Operator Name and Password in Hotspot Omada Settings first."))

	try:
		info = controller_info(settings.controller_url)
	except OmadaApiError as e:
		frappe.throw(str(e))

	omadac_id = info.get("omadacId") or settings.omadac_id
	if not omadac_id:
		frappe.throw(_("Could not get the Controller ID. Run Test Connection in Hotspot Omada Settings."))

	base_url = f"{settings.controller_url.rstrip('/')}/{omadac_id}"
	timeout, _verify = _auth_settings()
	session, token = _operator_login(base_url, settings.operator_name, password, timeout)

	try:
		resp = session.get(
			f"{base_url}/api/v2/hotspot/sites",
			headers={"Csrf-Token": token},
			timeout=timeout,
		)
		data = resp.json()
		if data.get("errorCode") == 0:
			rows = data.get("result") or []
			if isinstance(rows, dict):
				rows = rows.get("data") or []
			return [{"name": r.get("name"), "siteId": r.get("siteId")} for r in rows if r.get("siteId")]
	except Exception:
		pass

	frappe.throw(
		_(
			"Could not fetch sites from the Omada Controller. "
			"To enable automatic lookup, add Open API credentials in Hotspot Omada Settings "
			"(Omada → Settings → Platform Integration → Open API → Add New App)."
		)
	)
