# Copyright (c) 2026, Innocent P M and Contributors
# See license.txt

"""What keeps vendors apart, their money right, and their subscriptions
reminded."""

import hashlib
import hmac
import json
import os
import time
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_months, getdate, nowdate

from orionlink import api, subscriptions
from orionlink.dashboard_utils import get_balance
from orionlink.orionlink.doctype.hotspot_site.test_hotspot_site import SiteTestCase, random_mac


class TestVendorAccounts(SiteTestCase):
	def sale(self, site, amount=1000, phone="0712000000", status="Paid"):
		return frappe.get_doc(
			{
				"doctype": "Hotspot Transaction",
				"site": site.name,
				"status": status,
				"phone_number": phone,
				"package_name": "Masaa 6",
				"amount": amount,
				"duration_minutes": 360,
				"client_mac": random_mac(),
			}
		).insert(ignore_permissions=True)

	# --- Vendors are kept apart ---

	def test_vendor_lists_and_reads_only_their_own_records(self):
		mine, other = self.site(), self.site()
		my_sale, other_sale = self.sale(mine), self.sale(other)
		frappe.set_user(mine.vendor_user)
		self.assertEqual(frappe.get_list("Hotspot Transaction", pluck="name"), [my_sale.name])
		self.assertEqual(frappe.get_list("Hotspot Site", pluck="name"), [mine.name])
		self.assertFalse(frappe.has_permission("Hotspot Transaction", "read", other_sale.name))
		self.assertFalse(frappe.has_permission("Hotspot Site", "read", other.name))

	def test_vendor_cannot_write_money_records_directly(self):
		mine = self.site()
		sale = self.sale(mine)
		frappe.set_user(mine.vendor_user)
		for doctype in ("Hotspot Transaction", "Hotspot Voucher", "Hotspot Withdrawal", "Hotspot Site"):
			for action in ("create", "write", "delete"):
				self.assertFalse(frappe.has_permission(doctype, action), f"{action} {doctype}")
		sale = frappe.get_doc("Hotspot Transaction", sale.name)  # without the insert's flags
		sale.amount = 999999
		with self.assertRaises(frappe.PermissionError):
			sale.save()

	def test_vendor_cannot_change_another_site(self):
		mine, other = self.site(), self.site()
		frappe.set_user(mine.vendor_user)
		for method, args in (
			(api.add_device, [random_mac()]),
			(api.remove_package, ["Masaa 6"]),
			(api.create_voucher_batch, ["Masaa 6", 1]),
			(api.request_withdrawal, [100, "0712000000", "M-Pesa"]),
			(subscriptions.pay_subscription, ["0712000000"]),
		):
			with self.assertRaises(frappe.PermissionError, msg=method.__name__):
				method(other.name, *args)

	def test_vendor_pages_escape_what_they_show(self):
		folder = frappe.get_app_path("orionlink", "www")
		pages = [name for name in os.listdir(folder) if name.endswith(".html")]
		self.assertGreater(len(pages), 10)
		for name in pages:
			with open(os.path.join(folder, name)) as page:
				text = page.read()
			if name != "landing.html":  # the portal hands its data over as JSON
				self.assertIn("{% autoescape true %}", text, name)
			self.assertNotIn("| safe", text, name)

	# --- Signing up ---

	def test_signup_refuses_used_details(self):
		tag = frappe.generate_hash(length=6)
		phone = f"07{int(time.time()) % 10**8:08d}"
		details = {
			"full_name": "New <b>Vendor</b>",
			"email": f"vendor-{tag}@example.com",
			"password": f"Str0ng-{tag}-pass",
			"phone": phone,
			"site_name": f"Shop {tag}",
		}
		login = SimpleNamespace(login_as=lambda user: None)
		with patch.object(frappe.local, "login_manager", login, create=True):
			frappe.set_user("Guest")
			api.register_manager(**details)
			frappe.set_user("Administrator")
			site = frappe.get_doc("Hotspot Site", {"site_name": details["site_name"]})
			self.sites.append(site.name)
			user = frappe.get_doc("User", details["email"])
			self.assertEqual(user.user_type, "Website User")
			self.assertEqual(user.first_name, "New")
			self.assertEqual({row.role for row in user.roles} - {"All", "Guest"}, {"OrionLink Manager"})
			self.assertEqual(site.subscription_status, "Trial")

			for change in (
				{},
				{"email": f"vendor-2{tag}@example.com"},
				{"email": f"vendor-2{tag}@example.com", "phone": "0712999998"},
				{"email": "not-an-email", "phone": "0712999998", "site_name": f"B {tag}"},
				{"email": f"vendor-2{tag}@example.com", "phone": "12", "site_name": f"B {tag}"},
			):
				with self.assertRaises(frappe.ValidationError, msg=str(change)):
					api.register_manager(**{**details, **change})

	# --- Money ---

	def test_withdrawals_cannot_exceed_mobile_payments(self):
		site = self.site()
		self.sale(site, 5000)
		self.sale(site, 90000, phone="Voucher")  # already paid to the vendor in cash
		self.sale(site, 90000, status="Pending")
		frappe.set_user(site.vendor_user)
		available = get_balance(site.name)["available"]
		self.assertTrue(0 < available <= 5000)
		api.request_withdrawal(site.name, available, "0712000000", "M-Pesa")
		for amount in (1, -5, 0):
			with self.assertRaises(frappe.ValidationError):
				api.request_withdrawal(site.name, amount, "0712000000", "M-Pesa")

	def test_voucher_batch(self):
		site = self.site()
		frappe.set_user(site.vendor_user)
		result = api.create_voucher_batch(site.name, "Masaa 6", 5)
		self.assertEqual(result["count"], 5)
		codes = frappe.get_all("Hotspot Voucher", {"batch": result["batch"]}, pluck="voucher_code")
		self.assertEqual(len(set(codes)), 5)
		self.assertTrue(all(len(code) >= 8 for code in codes))
		for quantity in (0, 501):
			with self.assertRaises(frappe.ValidationError):
				api.create_voucher_batch(site.name, "Masaa 6", quantity)

	def webhook(self, body, secret, signed_with=None, age=0):
		raw, timestamp = json.dumps(body), str(int(time.time()) - age)
		signature = hmac.new(
			(signed_with or secret or "x").encode(), f"{timestamp}.{raw}".encode(), hashlib.sha256
		).hexdigest()
		headers = {"X-Webhook-Signature": signature, "X-Webhook-Timestamp": timestamp}
		settings = SimpleNamespace(get_password=lambda *args, **kwargs: secret, auto_authorize_on_payment=0)
		real_get_single = frappe.get_single
		with (
			patch("frappe.get_single", lambda name: settings if "Payment" in name else real_get_single(name)),
			patch("frappe.get_request_header", lambda name, default=None: headers.get(name, default)),
			patch.object(frappe.local, "request", SimpleNamespace(get_data=lambda as_text: raw), create=True),
		):
			return api.payment_callback()

	def test_webhook_needs_a_valid_signature(self):
		sale = self.sale(self.site(), status="Pending")
		body = {
			"event": "transaction.completed",
			"data": {"customer_reference": sale.name, "id": "GW1", "status": "completed"},
		}
		for kwargs in (
			{"secret": None},
			{"secret": "right", "signed_with": "wrong"},
			{"secret": "right", "age": 3600},
		):
			self.assertEqual(self.webhook(body, **kwargs)["status"], "error")
			self.assertEqual(sale.reload().status, "Pending")
		self.assertEqual(self.webhook(body, "right")["status"], "success")
		self.assertEqual(sale.reload().status, "Paid")

	# --- Subscriptions ---

	def test_payment_adds_one_month_once(self):
		site = self.site(trial_expires_on=add_days(nowdate(), 3))
		payment = frappe.get_doc(
			{
				"doctype": "Hotspot Subscription Payment",
				"site": site.name,
				"amount": 15000,
				"phone_number": "0712000000",
				"status": "Pending",
			}
		).insert(ignore_permissions=True)
		body = {"event": "transaction.completed", "data": {"customer_reference": payment.name, "id": "GW2"}}
		self.webhook(body, "right")
		self.webhook(body, "right")
		site.reload()
		self.assertEqual(getdate(site.paid_until), getdate(add_months(add_days(nowdate(), 3), 1)))
		self.assertEqual(site.subscription_status, "Active")

	def remind(self, site):
		with patch("orionlink.sms.send_sms") as send_sms, patch("frappe.sendmail"):
			subscriptions.send_reminders()
		return [call.args[1] for call in send_sms.call_args_list if call.args[0] == site.phone_number]

	def test_reminders_are_sent_once_per_step(self):
		site = self.site(phone_number="0799111222")
		for days, expected in ((10, 0), (7, 1), (6, 0), (3, 1), (1, 1), (0, 1), (-1, 1), (-5, 0)):
			site.db_set("paid_until", add_days(nowdate(), days))
			# The end date moves only in this test, so keep the step it had.
			last = site.reload().last_reminder
			if last:
				site.db_set("last_reminder", f"{getdate(site.paid_until)}:{last.split(':')[1]}")
			self.assertEqual(len(self.remind(site)), expected, f"{days} days left")
			self.assertEqual(len(self.remind(site)), 0, "sent twice")

	def test_new_trial_is_not_reminded_on_its_first_day(self):
		site = self.site(phone_number="0799111333", trial_expires_on=add_days(nowdate(), 7))
		self.assertEqual(self.remind(site), [])
		site.db_set("trial_expires_on", add_days(nowdate(), 3))
		self.assertEqual(len(self.remind(site)), 1)

	def test_unpaid_site_is_paused_only_when_turned_on(self):
		site = self.site(trial_expires_on=add_days(nowdate(), -10))
		settings = frappe.get_doc("Hotspot Platform Settings")
		for pause in (0, 1):
			settings.pause_unpaid_sites, settings.grace_days = pause, 3
			with patch("orionlink.subscriptions.frappe.get_cached_doc", return_value=settings):
				if pause:
					with self.assertRaises(frappe.ValidationError):
						subscriptions.check_not_paused(site.name)
				else:
					subscriptions.check_not_paused(site.name)
