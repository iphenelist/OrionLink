# Copyright (c) 2026, Innocent P M and Contributors
# See license.txt

import re
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime
from pyrad.client import Client
from pyrad.dictionary import Dictionary
from pyrad.packet import AccessAccept, AccessReject, AccessRequest

from orionlink import device_setup, mikrotik
from orionlink.api import _authorize_transaction, _connect_details, create_site_for_user
from orionlink.orionlink.doctype.hotspot_site.test_hotspot_site import SiteTestCase, make_vendor, random_mac
from orionlink.radius_auth import check_login
from orionlink.radius_server import DICTIONARY_PATH, OrionLinkRadiusServer


class TestDeviceSetup(SiteTestCase):
	def paid(self, site, mac=None):
		txn = frappe.get_doc(
			{
				"doctype": "Hotspot Transaction",
				"site": site.name,
				"status": "Paid",
				"phone_number": "0712000000",
				"package_name": site.packages[0].package_name,
				"amount": 500,
				"duration_minutes": 60,
				"client_mac": mac or random_mac(),
			}
		).insert(ignore_permissions=True)
		_authorize_transaction(txn, site)
		return txn, _connect_details(txn, site)["login"]

	def as_vendor(self, site):
		frappe.set_user(site.vendor_user)

	def token(self, site):
		return mikrotik.router_token(site.name)

	# --- Choosing a device ---

	def test_only_three_types_can_be_chosen(self):
		site = self.site()
		self.as_vendor(site)
		for controller_type in ("MikroTik", "RADIUS", "Omada"):
			device_setup.set_device_type(site.name, controller_type)
		with self.assertRaises(frappe.ValidationError):
			device_setup.set_device_type(site.name, "Ruijie")
		vendor = make_vendor()
		self.addCleanup(frappe.delete_doc, "User", vendor, ignore_permissions=True, force=True)
		frappe.set_user(vendor)
		with self.assertRaises(frappe.ValidationError):
			create_site_for_user("Ruijie Wi-Fi", "Ruijie")

	def test_another_vendor_cannot_touch_the_device(self):
		site, other = self.site(controller_type="MikroTik"), self.site()
		self.as_vendor(other)
		for method, args in (
			(device_setup.set_device_type, ["Omada"]),
			(device_setup.get_connection, []),
			(device_setup.get_router_command, []),
			(device_setup.get_radius_secret, []),
			(device_setup.save_login_url, ["http://10.0.0.1"]),
			(device_setup.set_up_omada, []),
			(device_setup.connect_access_point, [random_mac()]),
		):
			with self.assertRaises(frappe.PermissionError, msg=method.__name__):
				method(site.name, *args)

	def test_login_url_must_be_a_web_address(self):
		site = self.site(controller_type="RADIUS")
		self.as_vendor(site)
		device_setup.save_login_url(site.name, "http://10.0.0.1/login")
		with self.assertRaises(frappe.ValidationError):
			device_setup.save_login_url(site.name, "javascript:alert(1)")

	# --- MikroTik ---

	def test_setup_script(self):
		site = self.site(controller_type="MikroTik")
		script = mikrotik.setup_script(self.token(site)).get_data(as_text=True)
		self.assertIn(mikrotik.get_radius_secret(site.name), script)
		self.assertIn(f'/system identity set name="{site.nas_identifier}"', script)
		self.assertFalse(re.findall(r"<\w+>", script), "a value was left out")
		self.assertNotIn("?", script.replace(r"\?", ""))

		page = mikrotik.login_page(self.token(site)).get_data(as_text=True)
		self.assertIn(f'value="{site.nas_identifier}"', page)
		self.assertIn('value="$(link-login-only)"', page)

	def test_router_ready_marks_the_site_connected(self):
		site = self.site(controller_type="MikroTik")
		self.as_vendor(site)
		self.assertFalse(device_setup.get_connection(site.name)["connected"])
		mikrotik.router_ready(self.token(site))
		self.assertTrue(device_setup.get_connection(site.name)["connected"])

	def test_setup_link_is_refused_when_forged_expired_or_for_another_device(self):
		site, other = self.site(controller_type="MikroTik"), self.site(controller_type="RADIUS")
		_name, expires, signature = self.token(site).split(".")
		with patch("orionlink.mikrotik.time.time", return_value=int(expires) - 30 * 86400):
			expired = self.token(site)
		for token in (
			None,
			"",
			"a.b.c",
			f"{other.name}.{expires}.{signature}",
			f"{site.name}.{int(expires) + 1}.{signature}",
			f"{site.name}.{expires}.é",
			expired,
			self.token(other),
		):
			with self.assertRaises(frappe.PermissionError, msg=str(token)):
				mikrotik.setup_script(token)

	def test_values_cannot_break_out_of_the_script(self):
		self.assertEqual(mikrotik._quote('a"; /system reset $x\n?'), r'"a\"; /system reset \$x \?"')

	def test_mikrotik_login_is_a_link(self):
		_txn, login = self.paid(self.site(controller_type="MikroTik"))
		self.assertEqual(login["method"], "GET")
		self.assertEqual(set(login["fields"]), {"username", "password", "dst"})

	# --- RADIUS server ---

	def ask(self, server, site, username, password, mac, secret=None, nas_id=None):
		"""One Access-Request through the server's own packet handling."""
		client = Client("127.0.0.1", secret=(secret or "wrong").encode(), dict=Dictionary(DICTIONARY_PATH))
		request = client.CreateAuthPacket(code=AccessRequest, User_Name=username)
		request["NAS-Identifier"] = nas_id or site.nas_identifier
		request["Calling-Station-Id"] = mac
		request["User-Password"] = request.PwCrypt(password)
		request.add_message_authenticator()
		packet = server.CreateAuthPacket(packet=request.RequestPacket())
		packet.source, packet.fd = ("127.0.0.1", 1), None
		replies = []
		with patch.object(server, "SendReplyPacket", lambda _fd, reply: replies.append(reply)):
			server._HandleAuthPacket(packet)
		return replies[0]

	def set_owner(self, page, field, value):
		"""Change an owner setting for this test only."""

		def save(new):
			frappe.db.set_single_value(page, field, new)
			frappe.db.commit()  # nosemgrep -- the server starts a new transaction for each packet

		self.addCleanup(save, frappe.db.get_single_value(page, field))
		save(value)

	def server(self, mikrotik_on=1, radius_on=1):
		self.set_owner("Hotspot MikroTik Settings", "enabled", mikrotik_on)
		self.set_owner("Hotspot RADIUS Settings", "enabled", radius_on)
		return OrionLinkRadiusServer(frappe.local.site, dict=Dictionary(DICTIONARY_PATH))

	def test_radius_server_uses_each_sites_own_secret(self):
		site = self.site(controller_type="MikroTik", enforce_bandwidth_limits=1)
		other = self.site(controller_type="MikroTik")
		row = site.packages[0]
		row.db_set({"bandwidth_up_kbps": 1024, "bandwidth_down_kbps": 4096})
		txn, login = self.paid(site)
		login = login["fields"]
		secrets_of = {doc.name: mikrotik.get_radius_secret(doc.name) for doc in (site, other)}
		self.assertNotEqual(*secrets_of.values())
		server = self.server()

		reply = self.ask(server, site, txn.name, login["password"], txn.client_mac, secrets_of[site.name])
		self.assertEqual(reply.code, AccessAccept)
		self.assertTrue(3500 < reply["Session-Timeout"][0] <= 3600)
		self.assertEqual(reply["Mikrotik-Rate-Limit"], ["1024k/4096k"])
		self.assertTrue(frappe.db.get_value("Hotspot Site", site.name, "router_last_seen"))

		# Another vendor's router can't log this customer in, nor pretend to be this one.
		reply = self.ask(server, other, txn.name, login["password"], txn.client_mac, secrets_of[other.name])
		self.assertEqual(reply.code, AccessReject)
		with self.assertRaises(Exception):
			self.ask(server, site, txn.name, login["password"], txn.client_mac, secrets_of[other.name])

	def test_each_settings_page_switches_only_its_own_devices(self):
		for on, off in (("MikroTik", "RADIUS"), ("RADIUS", "MikroTik")):
			server = self.server(mikrotik_on=on == "MikroTik", radius_on=on == "RADIUS")
			for controller_type in (on, off):
				site = self.site(controller_type=controller_type)
				frappe.db.commit()  # nosemgrep -- as above
				server.refresh()
				txn, login = self.paid(site)
				frappe.db.commit()  # nosemgrep -- as above
				reply = self.ask(
					server,
					site,
					txn.name,
					login["fields"]["password"],
					txn.client_mac,
					mikrotik.get_radius_secret(site.name),
				)
				self.assertEqual(reply.code, AccessAccept if controller_type == on else AccessReject)

	def test_vendor_uses_the_owners_server_but_cannot_open_the_settings(self):
		pages = [
			f"Hotspot {name} Settings" for name in ("Omada", "MikroTik", "RADIUS", "Platform", "Payment")
		]
		self.set_owner("Hotspot RADIUS Settings", "server_address", "203.0.113.5")
		self.set_owner("Hotspot MikroTik Settings", "server_address", None)
		self.set_owner("Hotspot MikroTik Settings", "enabled", 0)
		router = self.site(controller_type="MikroTik")
		self.as_vendor(router)
		self.assertFalse(device_setup.page_details(router)["available"])
		with self.assertRaises(frappe.ValidationError):
			device_setup.get_router_command(router.name)
		self.set_owner("Hotspot MikroTik Settings", "enabled", 1)
		self.assertIn("setup_script", device_setup.get_router_command(router.name)["command"])
		self.assertIn('"203.0.113.5"', mikrotik.setup_script(self.token(router)).get_data(as_text=True))
		self.set_owner("Hotspot MikroTik Settings", "server_address", "203.0.113.9")
		self.assertEqual(mikrotik.radius_server("MikroTik"), "203.0.113.9")
		self.assertEqual(mikrotik.radius_server("RADIUS"), "203.0.113.5")
		for page in pages:
			for action in ("read", "write"):
				self.assertFalse(frappe.has_permission(page, action), f"{action} {page}")

	def test_reconnecting_device_is_known_by_its_mac_on_its_own_site_only(self):
		site, other = self.site(controller_type="MikroTik"), self.site(controller_type="MikroTik")
		txn, _login = self.paid(site)
		self.assertTrue(check_login(txn.client_mac, "", site=site.name))
		self.assertIsNone(check_login(txn.client_mac, "", site=other.name))
		txn.db_set("authorized_until", add_to_date(now_datetime(), minutes=-1))
		self.assertIsNone(check_login(txn.client_mac, "", site=site.name))

	# --- Omada ---

	def test_vendor_setup_never_takes_over_a_controller_site(self):
		site = self.site()
		self.as_vendor(site)
		with (
			patch("orionlink.device_setup.open_api_configured", return_value=True),
			patch("orionlink.omada_provisioning.api.list_sites", return_value=[]),
			patch("orionlink.omada_provisioning.api.find_site", return_value={"siteId": "a" * 24}),
		):
			result = device_setup.set_up_omada(site.name)
		self.assertFalse(result["ok"])
		self.assertFalse(frappe.db.get_value("Hotspot Site", site.name, "omada_site_id"))

	def test_access_point_must_be_waiting_and_not_registered(self):
		mac = random_mac()
		self.site(ap_macs=[mac])
		site = self.site(omada_site_id="b" * 24)
		self.as_vendor(site)
		with (
			patch("orionlink.device_setup.open_api_configured", return_value=True),
			patch("orionlink.omada_provisioning.api.pending_devices", return_value=[]),
			patch("orionlink.omada_provisioning.api.start_adopt") as adopt,
		):
			for address in (mac, random_mac()):
				with self.assertRaises(frappe.ValidationError):
					device_setup.connect_access_point(site.name, address)
			adopt.assert_not_called()

	def test_page_details_for_every_type(self):
		for controller_type in ("Omada", "MikroTik", "RADIUS"):
			site = self.site(controller_type=controller_type)
			self.assertFalse(device_setup.page_details(site)["connected"])
		self.assertEqual(
			SimpleNamespace(**device_setup.page_details(site)).nas_identifier, site.nas_identifier
		)
