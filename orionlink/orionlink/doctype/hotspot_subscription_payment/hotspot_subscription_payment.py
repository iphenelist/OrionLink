# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt


class HotspotSubscriptionPayment(Document):
	def validate(self):
		if flt(self.amount) < 0 or cint(self.months) < 1:
			frappe.throw(_("Enter a valid amount and at least one month."))
		before = self.get_doc_before_save()
		if before and before.status == "Paid" and (self.status != "Paid" or self.months != before.months):
			frappe.throw(_("This payment has already been applied to the site and can't be changed."))
		if self.status == "Paid" and not (before and before.status == "Paid"):
			from orionlink.subscriptions import extend_site

			extend_site(self)
