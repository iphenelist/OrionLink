app_name = "orionlink"
app_title = "OrionLink"
app_publisher = "Innocent P M"
app_description = "Paid Wi-Fi hotspots on TP-Link Omada, MikroTik and RADIUS devices: mobile money, vouchers and vendor dashboards."
app_email = "innocentphenelist@gmail.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

app_logo_url = "/assets/orionlink/images/orionlink-logo.svg"

# No "route": a bare `/desk/orionlink` is only a page while the OrionLink Workspace
# exists, so let the desk pick the landing page (the workspace, or the Dock's
# first sidebar item on newer v16 builds).
add_to_apps_screen = [{"name": "orionlink", "logo": app_logo_url, "title": "OrionLink"}]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/orionlink/css/orionlink.css"
# app_include_js = "/assets/orionlink/js/orionlink.js"

# include js, css files in header of web template
# web_include_css = "/assets/orionlink/css/orionlink.css"
# web_include_js = "/assets/orionlink/js/orionlink.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "orionlink/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# The Hotspot Site form's live per-tab tables (vouchers, transactions, chat...)
doctype_js = {"Hotspot Site": "public/js/hotspot_site_panels.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "orionlink/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
home_page = "orionlink"

# website user home page (by Role)
role_home_page = {
	"System Manager": "app",
}

# Website Route Rules
# --------------------
# Maps friendly public URLs to the underlying www page controllers.

website_route_rules = [
	{"from_route": "/landing", "to_route": "landing"},
	{"from_route": "/wifi_login", "to_route": "landing"},
	{"from_route": "/vendor-dashboard", "to_route": "vendor_dashboard"},
]

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
jinja = {"methods": ["orionlink.support.orionlink_asset"]}

# jinja = {
# 	"methods": "orionlink.utils.jinja_methods",
# 	"filters": "orionlink.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "orionlink.install.before_install"
after_install = "orionlink.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "orionlink.uninstall.before_uninstall"
# after_uninstall = "orionlink.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "orionlink.utils.before_app_install"
# after_app_install = "orionlink.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "orionlink.utils.before_app_uninstall"
# after_app_uninstall = "orionlink.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "orionlink.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "orionlink.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# Vendors see only their own site's records, everywhere: Desk, REST API, reports.
permission_query_conditions = {
	"Hotspot Site": "orionlink.orionlink.doctype.hotspot_site.hotspot_site.get_permission_query_conditions",
	"Hotspot Ad": "orionlink.security.site_query_conditions",
	"Hotspot Ad View Log": "orionlink.security.site_query_conditions",
	"Hotspot Chat Message": "orionlink.security.site_query_conditions",
	"Hotspot Staff Voucher": "orionlink.security.site_query_conditions",
	"Hotspot Transaction": "orionlink.security.site_query_conditions",
	"Hotspot Voucher": "orionlink.security.site_query_conditions",
	"Hotspot Voucher Batch": "orionlink.security.site_query_conditions",
	"Hotspot Withdrawal": "orionlink.security.site_query_conditions",
	"Hotspot Subscription Payment": "orionlink.security.site_query_conditions",
}

has_permission = {
	"Hotspot Site": "orionlink.orionlink.doctype.hotspot_site.hotspot_site.has_permission",
	"Hotspot Ad": "orionlink.security.has_site_permission",
	"Hotspot Ad View Log": "orionlink.security.has_site_permission",
	"Hotspot Chat Message": "orionlink.security.has_site_permission",
	"Hotspot Staff Voucher": "orionlink.security.has_site_permission",
	"Hotspot Transaction": "orionlink.security.has_site_permission",
	"Hotspot Voucher": "orionlink.security.has_site_permission",
	"Hotspot Voucher Batch": "orionlink.security.has_site_permission",
	"Hotspot Withdrawal": "orionlink.security.has_site_permission",
	"Hotspot Subscription Payment": "orionlink.security.has_site_permission",
}

# Document Events
# ---------------
# Hook on document methods and events

# Instant alerts for the OrionLink Monitor mobile app (see orionlink.realtime) --
# delivered over Frappe's realtime socket the moment a voucher is redeemed
# or a Mobile Money payment completes.
doc_events = {
	"Hotspot Voucher": {"on_update": "orionlink.realtime.notify_voucher_used"},
	"Hotspot Transaction": {"on_update": "orionlink.realtime.notify_transaction_paid"},
	"Hotspot Chat Message": {"after_insert": "orionlink.realtime.notify_new_chat_message"},
}

# Scheduled Tasks
# ---------------

scheduler_events = {
	"daily": ["orionlink.subscriptions.send_reminders"],
	"cron": {
		"*/5 * * * *": ["orionlink.api.sync_pending_payments"],
	},
}

# scheduler_events = {
# 	"all": [
# 		"orionlink.tasks.all"
# 	],
# 	"daily": [
# 		"orionlink.tasks.daily"
# 	],
# 	"hourly": [
# 		"orionlink.tasks.hourly"
# 	],
# 	"weekly": [
# 		"orionlink.tasks.weekly"
# 	],
# 	"monthly": [
# 		"orionlink.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "orionlink.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "orionlink.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "orionlink.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "orionlink.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# Non-System Manager users (vendors) must never reach the Desk backend;
# bounce them to their web portal dashboard instead.
before_request = ["orionlink.api.restrict_desk_access"]
# after_request = ["orionlink.utils.after_request"]

# Job Events
# ----------
# before_job = ["orionlink.utils.before_job"]
# after_job = ["orionlink.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"orionlink.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []
