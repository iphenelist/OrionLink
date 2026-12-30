# The RADIUS server, and Ruijie controllers

The RADIUS server lets customers online on **MikroTik** and **RADIUS** hotspots ([devices.md](devices.md)). You run one server; every vendor's hotspot uses it. This page also shows how to set up a Ruijie controller, as an example of a RADIUS device.

## How it works

MikroTik routers and other brands let a customer online through RADIUS:

1. A phone joins the hotspot. The device sends it to `/landing` with its NAS Identifier and the customer's MAC and IP address.
2. OrionLink finds the Hotspot Site with that **NAS Identifier**. If there is none, the portal says the network isn't registered and shows the identifier it received.
3. When the customer has paid, redeemed a voucher or taken the free trial, OrionLink issues a **one-time login** for that transaction: the username is the transaction ID and the password is random. It is valid until the package's time runs out.
4. The portal page submits that login to the device's own login page.
5. The device sends an Access-Request to **OrionLink's RADIUS server**. It answers Access-Accept with a `Session-Timeout` of the remaining paid time.
6. If the device sends the client's MAC (`Calling-Station-Id`), it must be the paying device's, so a login seen on someone else's screen can't be used elsewhere.
7. With **Allow MAC Re-login** on, a device that reconnects while its time is still running is accepted without going through the portal again.

## 1. Run the RADIUS server

The RADIUS server is a separate long-running process on the OrionLink server. It needs `pyrad`, which `bench get-app` and `bench setup requirements` install from `pyproject.toml`.

Run it with supervisor, for example `/etc/supervisor/conf.d/orionlink-radius.conf`:

```ini
[program:orionlink-radius]
command=bench --site <site> execute orionlink.radius_server.start
directory=/home/frappe/frappe-bench
user=frappe
autostart=true
autorestart=true
stdout_logfile=/home/frappe/frappe-bench/logs/orionlink-radius.log
redirect_stderr=true
```

Then `sudo supervisorctl reread && sudo supervisorctl update`. On a development bench, add the same command to the `Procfile` instead.

Open **UDP 1812** (authentication) and **UDP 1813** (accounting) on the server's firewall. If the server is behind a cloud firewall or security group, open them there too.

## 2. The settings pages

OrionLink's settings are the owner's alone: only System Manager can open them, and vendors never see them. Vendors' hotspots use them automatically. Changes reach the running server within seconds.

**Hotspot RADIUS Settings**: the server, and hotspots with the RADIUS device type.

| Field | What it is for |
| --- | --- |
| Enabled | While off, RADIUS hotspots can't log anyone in. MikroTik has its own switch. |
| Server Address | The server's public IP or hostname, shown to vendors. Blank uses the website's address, which is wrong behind a proxy such as Cloudflare. |
| Shared Secret | Optional, for devices that can't send a NAS Identifier. Every hotspot otherwise has its own secret, made automatically. |
| Allow MAC Re-login | Let a device back in by its MAC address while its paid time is running. On by default. |
| Listen IP, Authentication Port, Accounting Port | Default `0.0.0.0`, `1812`, `1813`. They apply to MikroTik too. Restart the server after changing them. |
| Login Submit URL, Login Method, Username Field, Password Field, Extra Fields | How the portal sends the one-time login to the device. A hotspot's own **AP Login URL** replaces the first. |

The Login Submit URL and the fields can use these placeholders: `{username}`, `{password}`, `{user_ip}`, `{user_mac}`, `{nas_id}`, `{nas_ip}`, `{ap_mac}`, `{ssid}`, `{url}` (where the customer was going) and `{success_url}` (the site's success redirect).

**Hotspot MikroTik Settings**: hotspots with the MikroTik device type.

| Field | What it is for |
| --- | --- |
| Enabled | While off, vendors can't get the setup command and MikroTik hotspots can't log anyone in. |
| Allow MAC Re-login | As above, for MikroTik only. |
| Server Address | Blank uses the one in Hotspot RADIUS Settings. |
| Setup Command Lasts (Days) | Default 7. |

## 3. Hotspot Site

Create one Hotspot Site per device with **Device Type** RADIUS. Its NAS Identifier and RADIUS Secret are made when it is saved; the vendor sees both on `/devices`. **Check Connection** on the Access Points tab shows when the device last reached OrionLink, whether its device type is switched on, and when the latest login was issued.

## 4. Example: a Ruijie controller (AC)

Replace `<ORIONLINK_IP>` with the OrionLink server's public IP, `<ORIONLINK_DOMAIN>` with its domain, `<SECRET>` with the site's RADIUS Secret, `<NAS_IDENTIFIER>` with its NAS Identifier, and `<WLAN_ID>` with the hotspot WLAN's ID. The commands follow a published RG-series external-portal configuration ([Octopus Wi-Fi: Ruijie](https://octopuswifi.atlassian.net/wiki/spaces/WIKIEN/pages/2583199745/Ruijie)) with only the names and addresses changed. Check them against your AC's RGOS release; the same settings are also in the AC's web interface under Authentication.

Name the AC after the site's NAS Identifier:

```
AC# configure terminal
AC(config)# hostname <NAS_IDENTIFIER>
```

RADIUS server and AAA:

```
AC(config)# radius-server host <ORIONLINK_IP> key <SECRET>
AC(config)# aaa new-model
AC(config)# aaa groupserver radius orionlink_radius
AC(config-gs-radius)# server <ORIONLINK_IP>
AC(config-gs-radius)# exit
AC(config)# aaa authentication cpweb orionlink group orionlink_radius
AC(config)# aaa accounting network orionlink start-stop group orionlink_radius
AC(config)# aaa authentication dot1x orionlink group orionlink_radius
AC(config)# wr
```

The AC's local login server, which the portal page submits the one-time login to (HTTP only, and exactly this address and port):

```
AC(config)# web-auth auth-server ip 1.1.1.1
AC(config)# web-auth auth-server http
AC(config)# web-auth auth-server submit-url http://1.1.1.1:8082/login
AC(config)# wr
```

The portal template. The `fmt custom` line sets the parameter names OrionLink reads, so keep it exactly as shown:

```
AC(config)# web-auth template cpweb
AC(config.tmplt.cpweb)# ip <ORIONLINK_IP>
AC(config.tmplt.cpweb)# url http://<ORIONLINK_DOMAIN>/landing
AC(config.tmplt.cpweb)# fmt custom encry none ac-name wlanacname ap-mac wlanapmac mac-format none ap-name wlanapname nas-ip wlannasip ssid ssid url url user-ip wlanuserip user-mac mac mac-format none
AC(config.tmplt.cpweb)# end
AC(config)# wr
```

Turn it on for the hotspot WLAN. `dot1x-mab` enables the MAC re-login:

```
AC(config)# wlansec <WLAN_ID>
AC(config-wlansec)# dot1x-mab
AC(config-wlansec)# dot1x authentication orionlink
AC(config-wlansec)# dot1x accounting orionlink
AC(config-wlansec)# web-auth accounting cpweb orionlink
AC(config-wlansec)# web-auth authentication cpweb orionlink
AC(config-wlansec)# web-auth portal cpweb
AC(config-wlansec)# webauth
AC(config-wlansec)# exit
AC(config)# wr
```

Allow the portal before login: in the AC's web interface, under Authentication → Web Auth → Advanced Settings, enable **Whitelisted URL** and add your OrionLink domain. The customer's payment is an STK push to their phone, so no payment-provider domains are needed.

Session time comes from OrionLink's `Session-Timeout`. For bandwidth, set per-user rate limits on the AC; OrionLink's package bandwidth limits apply to Omada and MikroTik only.

## 5. First test

Do this once on a new AC model or firmware:

- [ ] Join the SSID with a phone. The portal opens and shows the site's packages. If it says the network isn't registered, check that the AC's hostname is the site's NAS Identifier.
- [ ] Redeem a voucher. The phone should get online within a few seconds.
- [ ] If the AC shows a login error instead: check the RADIUS log (`logs/orionlink-radius.log`) and Error Log. No Access-Request at all means the AC rejected the form: check the field names your firmware's login server expects and set Username Field, Password Field and Extra Fields.
- [ ] Turn Wi-Fi off and on again. With Allow MAC Re-login, the phone reconnects without the portal until its time runs out.
- [ ] Wait for a short package (or a 15-minute free trial) to end. The AC should disconnect the phone.

If the portal page is HTTPS, some phones warn when it submits the login to the AC's HTTP address. If that happens, use an `http://` portal URL in the template.

## Code

| File | Role |
| --- | --- |
| `orionlink/radius_auth.py` | One-time logins: `issue_login`, `login_form`, and `check_login`, the RADIUS server's decision. |
| `orionlink/radius_server.py` | The RADIUS server process (`pyrad`). |
| `orionlink/radius_dictionary.txt` | The RADIUS attributes it reads and sends. |
| `orionlink/api.py` | `_authorize_transaction` sends MikroTik and RADIUS sites to `issue_login` and Omada sites to the controller. |
| `orionlink/public/js/wifi_portal/login.js` | `submitLogin` fills in the AC's values and submits the login form. |
