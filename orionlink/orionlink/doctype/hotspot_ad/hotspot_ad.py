# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

from frappe import _
from frappe.model.document import Document

from orionlink.security import check_url


class HotspotAd(Document):
	def validate(self):
		if self.has_value_changed("target_url"):
			check_url(self.target_url, _("Target URL"), ("http", "https", "tel", "mailto"))
