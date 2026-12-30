# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""Orion Digital's own contact number, shown as the floating WhatsApp and call
buttons on the captive portal and on the vendor pages."""

import os
import re

import frappe

DEFAULT_PHONE = "0786540517"


def support_contact():
	"""{phone, tel, whatsapp} from Hotspot Platform Settings > Support Phone."""
	phone = frappe.db.get_single_value("Hotspot Platform Settings", "support_phone") or DEFAULT_PHONE
	digits = re.sub(r"\D", "", phone)
	if digits.startswith("0"):
		digits = "255" + digits[1:]
	return {
		"phone": f"0{digits[3:6]} {digits[6:9]} {digits[9:]}" if digits.startswith("255") else phone,
		"tel": f"tel:+{digits}",
		"whatsapp": f"https://wa.me/{digits}",
	}


def orionlink_asset(path):
	"""Jinja: the address of a file in public/, changing whenever the file
	does, because servers tell browsers to keep /assets for a long time."""
	changed = int(os.path.getmtime(frappe.get_app_path("orionlink", "public", *path.split("/"))))
	return f"/assets/orionlink/{path}?v={changed}"
