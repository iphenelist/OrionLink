# Copyright (c) 2026, OrionLink and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, now_datetime

from orionlink.dashboard_utils import get_balance


class HotspotWithdrawal(Document):
	def validate(self):
		if flt(self.amount) <= 0:
			frappe.throw(_("Amount must be greater than zero"))
		if self.has_value_changed("status") and self.status == "Approved":
			self.check_balance()
		if self.has_value_changed("status") and self.status in ("Approved", "Rejected"):
			self.processed_on = now_datetime()

	def check_balance(self):
		"""Never pay out more than customers paid online."""
		available = get_balance(self.site)["available"]
		if self.get_db_value("status") == "Pending":
			available += flt(self.get_db_value("amount"))  # already reserved by this request
		if flt(self.amount) > available:
			frappe.throw(_("This site has only TZS {0} to withdraw.").format(f"{available:,.0f}"))
