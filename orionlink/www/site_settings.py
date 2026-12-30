from orionlink.manager_pages import open_page

no_cache = 1


def get_context(context):
	open_page(context, "/site_settings", "Settings")
	return context
