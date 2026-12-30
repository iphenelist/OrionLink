# Dashboards, reports and the mobile app

Module: **OrionLink**. Sidebar: top-level **Network Dashboard**; **Reports → Hotspot Sales Report**.

## Who sees what

| User | Gets |
| --- | --- |
| System Manager / Administrator ("admin") | Desk, the Network Dashboard, every site in the mobile app. |
| Website User set as a site's **Vendor User** ("vendor") | `/vendor-dashboard` and the mobile app, limited to their one site. |

Vendors are Website Users, so Frappe keeps them out of the Desk; `orionlink.api.restrict_desk_access` (a `before_request` hook) sends them from `/app` and `/desk` to `/vendor-dashboard` instead of an error page. System Users, including the staff of other apps on the site, are left alone.

Vendors have read-only roles and see only their own site's records (`orionlink/security.py`). Every change goes through an API method that first checks the site is theirs.

## Revenue rules

Every revenue figure counts Hotspot Transactions with status **Paid**, grouped by the **date of creation**. `orionlink/dashboard_utils.py` holds the shared queries, so the web dashboard, the Desk page and the mobile app agree:

- `get_revenue(site, from, to)`: total Paid amount between two dates, inclusive.
- `get_revenue_trend(site, days)`: daily totals for the last *n* days, with zero for days without sales.

The Sales Report and the mobile app's report screen also exclude staff logins (`STAFF:` references).

## Vendor pages

| Page | What it does |
| --- | --- |
| `/orionlink` | Public page with the sign-up form. |
| `/create-site` | For a vendor who has an account but no hotspot. |
| `/onboarding` | Setup checklist, judged from real data. |
| `/vendor-dashboard` | Sales today and this month, customers with time left, money ready to withdraw, a 30-day chart and the best packages. |
| `/transactions` | Sales by month, search and CSV download. |
| `/earnings` | Balance and withdrawal requests. Cash from vouchers can't be withdrawn: the vendor already has it. |
| `/vouchers`, `/packages` | Voucher batches and prices. |
| `/devices` | Choosing and connecting the device: see [devices.md](devices.md). |
| `/site_settings` | Hotspot name, welcome message, payments, free trial. |
| `/subscription` | The vendor's own monthly payment: see [payments.md](payments.md). |

The layout is `orionlink/templates/manager/`, with `public/css/manager.css` and `public/js/manager.js`. **Frappe doesn't escape Jinja output by itself**, so every block of these pages must sit inside `{% autoescape true %}`; a test checks this.

## Network Dashboard (Desk page `network-dashboard`)

System Manager only. One row per site: AP MACs, active flag, revenue today and this month, Paid transactions today, and vouchers issued and redeemed. It also shows totals, and sorts sites by this month's revenue.

## Hotspot Sales Report (Script Report)

| Filter | |
| --- | --- |
| From Date, To Date | Required. |
| Site | Optional. |

There is one row per day and site: Vendor, Transactions, Mobile Money, Vouchers (`VOUCHER:` references) and Revenue, plus a TOTAL row. It also shows a daily revenue line chart and summary cards (total paid transactions, total revenue, average revenue per day over the whole range).

## Mobile app API (`orionlink/mobile_api.py`)

The OrionLink Monitor Flutter app uses session cookies: `mobile_login` returns the role and site in the same call. Every endpoint works out the caller's site itself; a vendor's `site` argument is ignored, and an admin may pass one or leave it out for all sites. Endpoints cover:

- the dashboard, transactions and manual reconciliation;
- vouchers, batches (with PDF cards), staff vouchers and packages;
- site settings, branding, access points (live status from Omada, reboot; Omada sites only) and Omada provisioning, adoption and SSIDs;
- ads, chat, the sales report (with revenue by package), and gateway and Omada settings (passwords are never returned).

## Realtime alerts (`orionlink/realtime.py`)

These go to every System Manager and to the site's Vendor User:

| Event | When |
| --- | --- |
| `foh_voucher_used` | A Hotspot Voucher goes from Unused to Used. |
| `foh_payment_received` | A mobile money Hotspot Transaction goes from Pending to Paid. |
| `foh_new_chat_message` | A Guest chat message is inserted. |

`mobile_api.get_activity(since)` returns the same payloads, for when the app has been offline.
