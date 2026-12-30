# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

import frappe

# (name, price, duration minutes, download Kbps, upload Kbps), sized so a
# 40 Mbps line serves ~25-35 customers and no package exceeds 20% of it.
DEFAULT_PACKAGES = [
	("Masaa 6", 300, 360, 2048, 1024),
	("Masaa 12", 500, 720, 3072, 1024),
	("Siku", 1000, 1440, 4096, 1024),
	("Siku 3", 1500, 4320, 5120, 2048),
	("Wiki", 5000, 10080, 6144, 2048),
	("Mwezi", 15000, 43200, 8192, 3072),
]


def after_install():
	setup_roles()
	create_default_packages()


def setup_roles():
	"""Vendors use the web dashboard, never the Desk. The role may already be
	here: syncing the doctypes creates it from their permissions, with Desk
	access on."""
	if frappe.db.exists("Role", "OrionLink Manager"):
		role = frappe.get_doc("Role", "OrionLink Manager")
	else:
		role = frappe.new_doc("Role", role_name="OrionLink Manager")
	role.desk_access = 0
	role.home_page = "/vendor-dashboard"
	role.save(ignore_permissions=True)


def create_default_packages():
	for name, price, minutes, down, up in DEFAULT_PACKAGES:
		if frappe.db.exists("Hotspot Package", name):
			continue
		frappe.get_doc(
			{
				"doctype": "Hotspot Package",
				"package_name": name,
				"package_type": "Unlimited",
				"price": price,
				"duration_minutes": minutes,
				"bandwidth_down_kbps": down,
				"bandwidth_up_kbps": up,
			}
		).insert(ignore_permissions=True)
