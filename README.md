### OrionLink

Paid Wi-Fi hotspots on TP-Link Omada access points, MikroTik routers and any other device that supports RADIUS. OrionLink is a Frappe v16 app that runs the customer captive portal, mobile money payments (Abliner), vouchers, ads and guest chat, and gives vendors and admins dashboards, a sales report and a mobile app API.

Requires Frappe `>=16.0.0,<17.0.0` and Python 3.14. It has no other app dependencies; MikroTik and RADIUS sites also use `pyrad`, installed with the app.

### Documentation

| Page | Covers |
| --- | --- |
| [Sites and the Omada Controller](docs/sites-and-omada.md) | Setting up a site (by hand or automatically), Hotspot Site, Omada Site ID, Hotspot Omada Settings, adoption and SSIDs |
| [Packages and vouchers](docs/packages-and-vouchers.md) | Hotspot Package, Pricing Packages, Voucher Batches, Vouchers, Staff Vouchers, print formats |
| [Payments](docs/payments.md) | Hotspot Transaction, Hotspot Payment Settings, the Abliner STK push, webhook and fallback poll |
| [Connecting a device](docs/devices.md) | The three device choices, the MikroTik command, RADIUS details |
| [The RADIUS server](docs/radius.md) | Running the RADIUS server for MikroTik and RADIUS hotspots, Hotspot MikroTik Settings, Hotspot RADIUS Settings, and a Ruijie example |
| [Captive portal, ads and chat](docs/captive-portal.md) | `/landing`, free trial, Sabbath mode, Hotspot Ad, Ad View Log, Chat Message |
| [Dashboards, reports and the mobile app](docs/dashboards-and-reports.md) | Vendor and admin access, `/vendor-dashboard`, Network Dashboard, Hotspot Sales Report, mobile API, realtime alerts |

In the v16 desk, OrionLink has its own tile on the apps screen and an **OrionLink** sidebar: Hotspot Site, Hotspot Transaction, Hotspot Voucher Batch and Network Dashboard first, then Packages & Vouchers, Ads & Chat, Reports and Settings. Each **Hotspot Site** form brings everything about that site together in tabs: details, dashboard, packages and payments, access points and Omada, portal and ads, vouchers, transactions and chat.

### Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch develop
bench --site <site> install-app orionlink
bench build --app orionlink
```

Installing creates six default packages (Masaa 6 to Mwezi).

### Setting up

1. **Hotspot Omada Settings**: set the Controller URL and the hotspot operator's name and password (create the operator in the controller's Hotspot Manager first). Then click **Test Connection**.
2. **Hotspot Payment Settings**: add the Abliner API key (`tsl_live_…`) and webhook secret (`whsec_…`). Register the webhook URL shown on the form with Abliner, then tick **Enabled**.
3. **Omada Controller**, for each location: create the site, an open SSID, and an External Portal Server portal pointing at `https://<your site>/landing`, and give the operator access to the site.
4. **Hotspot Site**: one per location. Add the vendor's Website User, the pricing packages and the site's 24-character **Omada Site ID**.
5. **Hotspot Platform Settings**: the monthly price, trial days, support phone and SMS details.
6. Optional: portal logo and tagline, and ads.

To have OrionLink do step 3 for you (useful when onboarding many vendors), fill in **Advanced: Open API** in Hotspot Omada Settings and use **Omada → Create on Omada** on each Hotspot Site. The Open API also enables AP adoption, live AP status and reboot, and package bandwidth limits. See [Sites and the Omada Controller](docs/sites-and-omada.md).

For MikroTik or another brand instead of Omada, follow [Connecting a device](docs/devices.md): it replaces step 3 and the Omada fields in step 4.

Payment network badges are read from `orionlink/public/images/payment_logos/` (`mixx_by_yas.png`, `airtel_money.png`, `halopesa.png`). A text badge replaces any file that is missing.

### Development

This app uses `pre-commit` for formatting and linting (ruff, prettier, eslint):

```bash
cd apps/orionlink
pre-commit install
```

All database access uses `frappe.qb` (query builder) or Frappe's document methods. Raw SQL is refused: the `no-raw-sql` hook fails the Pre-commit check on GitHub if `frappe.db.sql` or a similar call is added.

GitHub Actions run these workflows:

| Workflow | Runs |
| --- | --- |
| CI (`ci.yml`) | Installs the app on a fresh site and runs the tests. |
| Linters (`linter.yml`) | [Frappe Semgrep Rules](https://github.com/frappe/semgrep-rules) and `pip-audit`. |
| Pre-commit (`pre-commit.yml`) | The pre-commit hooks above, on every pull request. |
| Semantic Commits (`semantic-commits.yml`) | Checks that every commit message in a pull request follows [Conventional Commits](https://www.conventionalcommits.org/), e.g. `fix: …`, `feat: …`, `refactor: …`. |

#### Who can merge

Every pull request needs the owner's approval: [`.github/CODEOWNERS`](.github/CODEOWNERS) names the owner, and [`.github/rulesets/protect-branches.json`](.github/rulesets/protect-branches.json) is the GitHub rule that enforces it. The rule only works once it is imported: **Settings → Rules → Rulesets → New ruleset → Import a ruleset**. It protects `develop` and `main`: no direct or forced pushes, no deleting, all checks above must pass, and new commits cancel an earlier approval. Repository admins can merge their own pull requests, because GitHub doesn't let anyone approve their own; keep the Admin role to the owner.

### License

MIT
