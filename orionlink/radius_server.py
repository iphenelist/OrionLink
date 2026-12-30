# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

"""OrionLink's RADIUS server for RADIUS-based sites (see orionlink.radius_auth).

A MikroTik router, or any other device that uses RADIUS, sends the one-time login the portal page submitted to it (or,
for a returning device, its MAC) as an Access-Request. This server asks
:func:`orionlink.radius_auth.check_login` and answers Access-Accept with a
Session-Timeout of the remaining paid time, or Access-Reject. Omada (API)
sites never use it.

It is a separate long-running process. Run it next to the bench, e.g. as a
supervisor program or a Procfile line:

    radius: bench --site <site> execute orionlink.radius_server.start

and open UDP 1812 (and 1813 for accounting) to the controllers. Settings
live in Hotspot RADIUS Settings (the server, and RADIUS sites) and Hotspot
MikroTik Settings (MikroTik sites); changes are picked up within seconds.

Devices are admitted by secret, not by IP: sites behind mobile-network NAT
have changing, shared addresses. A site is recognised by its NAS-Identifier
and its own secret (Hotspot Site > RADIUS Secret), and can only log in its own
customers. Devices that can't send a NAS-Identifier use the optional shared
secret in Hotspot RADIUS Settings, and only for RADIUS sites.
"""

import os
import time

import frappe
from frappe.utils.password import get_decrypted_password
from pyrad import packet
from pyrad.dictionary import Dictionary
from pyrad.server import RemoteHost, Server

from orionlink.mikrotik import router_seen
from orionlink.radius_auth import find_login, rate_limit

DICTIONARY_PATH = os.path.join(os.path.dirname(__file__), "radius_dictionary.txt")
REFRESH_SECONDS = 10
SEEN_EVERY_SECONDS = 300
ANY_HOST = "0.0.0.0"


class OrionLinkRadiusServer(Server):
	def __init__(self, site, *args, **kwargs):
		self.site = site
		self.settings = {}  # device type: its owner's settings page
		self._last_refresh = 0
		self.sites = {}  # NAS-Identifier: (site name, device type, its own secret or None)
		self._seen = {}
		super().__init__(*args, **kwargs)
		self.refresh()

	def refresh(self):
		"""Reload the settings pages, so toggling them in the Desk takes
		effect without restarting this process."""
		self._fresh_transaction()
		self.settings = {
			"MikroTik": frappe.get_doc("Hotspot MikroTik Settings"),
			"RADIUS": frappe.get_doc("Hotspot RADIUS Settings"),
		}
		secret = self.settings["RADIUS"].get_password("shared_secret", raise_exception=False)
		self.sites = {
			site.nas_identifier: (
				site.name,
				site.controller_type,
				get_decrypted_password("Hotspot Site", site.name, "radius_secret", raise_exception=False),
			)
			for site in frappe.get_all(
				"Hotspot Site",
				{"nas_identifier": ["is", "set"], "controller_type": ["in", list(self.settings)]},
				["name", "nas_identifier", "controller_type"],
			)
		}
		# Without a secret there is no way to read the password or sign the
		# reply, so packets are dropped (pyrad: "unknown host").
		self.hosts = {ANY_HOST: RemoteHost(ANY_HOST, secret.encode(), "shared")} if secret else {}
		self._last_refresh = time.monotonic()

	def _fresh_transaction(self):
		"""Each request must see the latest payments: end the previous
		database transaction (REPEATABLE READ would otherwise keep showing
		the snapshot from when it began), reconnecting if the connection
		was dropped while idle."""
		try:
			frappe.db.rollback()
			frappe.qb.from_("DocType").select("name").limit(1).run()
		except Exception:
			frappe.destroy()
			frappe.init(site=self.site)
			frappe.connect()

	def _ProcessInput(self, fd):
		if time.monotonic() - self._last_refresh > REFRESH_SECONDS:
			try:
				self.refresh()
			except Exception:
				frappe.logger("orionlink").exception("RADIUS: could not reload settings")
		super()._ProcessInput(fd)

	def _AddSecret(self, pkt):
		pkt.site, pkt.device, secret = self.sites.get(_first(pkt, "NAS-Identifier"), (None, "RADIUS", None))
		if secret:
			pkt.secret = secret.encode()
		else:
			super()._AddSecret(pkt)

	def _record_seen(self, site):
		"""Show the vendor that the router reaches us, without a database
		write for every packet."""
		now = time.monotonic()
		if site and now - self._seen.get(site, -SEEN_EVERY_SECONDS) >= SEEN_EVERY_SECONDS:
			self._seen[site] = now
			router_seen(site)
			frappe.db.commit()  # nosemgrep -- there is no request cycle to do it

	def _is_radius_site(self, site):
		"""The shared secret must not admit a MikroTik site's customers."""
		return frappe.db.get_value("Hotspot Site", site, "controller_type") == "RADIUS"

	def HandleAuthPacket(self, pkt):
		reply = self.CreateReplyPacket(pkt)
		reply.code = packet.AccessReject

		settings = self.settings[pkt.device]
		if settings.enabled:
			try:
				self._fresh_transaction()
				username = _first(pkt, "User-Name")
				password = pkt.PwDecrypt(pkt["User-Password"][0]) if "User-Password" in pkt else ""
				nas_id = _first(pkt, "NAS-Identifier")
				if nas_id:
					frappe.logger("orionlink").debug(
						f"RADIUS: NAS-Identifier={nas_id!r} User-Name={username!r}"
					)
				txn, remaining = find_login(
					username,
					password,
					calling_station_id=_first(pkt, "Calling-Station-Id"),
					allow_mac_relogin=bool(settings.allow_mac_relogin),
					site=pkt.site,
				)
				if remaining and not pkt.site and not self._is_radius_site(txn.site):
					txn, remaining = None, None
				# pyrad has already refused a wrong Message-Authenticator, so
				# one that is present proves the device has the right secret.
				if remaining or "Message-Authenticator" in pkt:
					self._record_seen(pkt.site)
				if remaining:
					reply.code = packet.AccessAccept
					reply.AddAttribute("Session-Timeout", remaining)
					speed = rate_limit(txn)
					if speed:
						reply.AddAttribute("Mikrotik-Rate-Limit", speed)
			except Exception:
				reply.code = packet.AccessReject
				frappe.log_error(title="OrionLink RADIUS: Auth Packet Error", message=frappe.get_traceback())
				frappe.db.commit()  # nosemgrep -- persist the error log; there is no request cycle to do it

		self.SendReplyPacket(pkt.fd, reply)

	def HandleAcctPacket(self, pkt):
		# Sessions are timed by Session-Timeout; accounting is acknowledged
		# so the AC doesn't keep retrying.
		try:
			self._fresh_transaction()
			self._record_seen(pkt.site)
		except Exception:
			frappe.logger("orionlink").exception("RADIUS: could not record the router's contact")
		self.SendReplyPacket(pkt.fd, self.CreateReplyPacket(pkt))


def _first(pkt, attribute):
	values = pkt.get(attribute) or []
	value = values[0] if values else ""
	return value.decode(errors="replace") if isinstance(value, bytes) else str(value)


def start():
	"""Entrypoint for ``bench --site <site> execute orionlink.radius_server.start``."""
	settings = frappe.get_doc("Hotspot RADIUS Settings")
	bind_ip = settings.bind_ip or "0.0.0.0"
	auth_port = settings.auth_port or 1812
	acct_port = settings.acct_port or 1813

	server = OrionLinkRadiusServer(
		frappe.local.site,
		authport=auth_port,
		acctport=acct_port,
		dict=Dictionary(DICTIONARY_PATH),
	)
	server.BindToAddress(bind_ip)
	switches = ", ".join(
		f"{name} {'on' if page.enabled else 'off'}" for name, page in server.settings.items()
	)
	message = f"OrionLink RADIUS server listening on {bind_ip}:{auth_port}/{acct_port} ({switches})"
	frappe.logger("orionlink").info(message)
	print(message)
	server.Run()
