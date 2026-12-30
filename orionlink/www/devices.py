from orionlink.device_setup import page_details
from orionlink.manager_pages import open_page

no_cache = 1


def get_context(context):
	context.setup = page_details(open_page(context, "/devices", "Devices"))
	return context
