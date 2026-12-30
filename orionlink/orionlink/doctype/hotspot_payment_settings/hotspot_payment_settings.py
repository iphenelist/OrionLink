# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_url


class HotspotPaymentSettings(Document):
	def validate(self):
		if self.enabled and not self.get_password("webhook_secret", raise_exception=False):
			frappe.throw(
				_(
					"Enter the Webhook Secret before enabling payments. Without it, payment "
					"confirmations can't be told apart from forged ones and are all refused."
				)
			)
		self.webhook_url_preview = get_url("/api/method/orionlink.api.payment_callback")


def get_settings():
	return frappe.get_single("Hotspot Payment Settings")
