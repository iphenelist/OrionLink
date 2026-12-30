# Connecting a device

A hotspot runs on one of three devices, chosen by the vendor on `/devices`:

| Device | What the vendor does | How customers get online |
| --- | --- | --- |
| **Omada** | Enters the access point's MAC address. OrionLink does the rest when the Open API is set up; otherwise the vendor messages support. | The controller authorizes the phone. See [sites-and-omada.md](sites-and-omada.md). |
| **MikroTik** | Pastes one command into the router's Terminal. | RADIUS |
| **RADIUS** | Any other brand: enters the server, ports, NAS identifier, login page and secret shown on the page. | RADIUS |

Each type has its own settings page, which only the owner (System Manager) can open: **Hotspot Omada Settings**, **Hotspot MikroTik Settings** and **Hotspot RADIUS Settings**. Vendors' hotspots use the owner's Omada Controller and RADIUS server automatically.

## Before MikroTik or RADIUS can work

1. Run the RADIUS server and open UDP 1812 and 1813: see [ruijie.md](radius.md#1-run-the-radius-server).
2. Tick **Enabled** in **Hotspot MikroTik Settings**, **Hotspot RADIUS Settings** or both. Until then vendors see that the type isn't ready yet.
3. In **Hotspot RADIUS Settings**, set **Server Address** to the server's public IP or hostname. When blank, routers use the address of the OrionLink website, which is wrong if that sits behind a proxy such as Cloudflare.

## MikroTik

The router needs RouterOS 7, internet, and a bridge with an IP address (Quick Set makes one). The command downloads a script that:

- sets the router's identity to the site's NAS Identifier;
- adds OrionLink as a RADIUS server for HotSpot, with the site's own secret;
- turns on a HotSpot on the first bridge with an address, or uses the HotSpots already there;
- lets customers open the OrionLink page before they pay;
- installs a `login.html` that sends customers to the portal;
- tells OrionLink it has finished, which turns the page to **Connected**.

It is safe to run again. Everyone on that network then sees the portal before they get internet, including the vendor's own computer; WinBox still connects by MAC address.

The command holds a signed link that works for 7 days (see Hotspot MikroTik Settings) and can only set up that one site. The link gives access to the site's RADIUS secret, so it should not be shared.

**Package speeds** are sent to the router when **Enforce Package Bandwidth** is on for the site. RouterOS's FastTrack rule skips these limits; if customers aren't limited, turn it off under IP → Firewall.

Removing it from a router: delete the `orionlink` HotSpot under IP → Hotspot, and the entries marked `OrionLink` under RADIUS and Walled Garden.

## Each site has its own secret

The RADIUS server recognises a site by its NAS Identifier and checks the request with that site's secret. A router can log in only its own site's customers. **Router Last Seen** on the Hotspot Site shows when it last finished setup or sent a correctly signed request.

## Code

| File | Role |
| --- | --- |
| `orionlink/device_setup.py` | The `/devices` page: choosing a type, Omada setup and adoption, RADIUS details. |
| `orionlink/mikrotik.py` | The signed link, setup script, `login.html` and site secrets. |
| `orionlink/radius_auth.py`, `orionlink/radius_server.py` | One-time logins and the RADIUS server. |
