# Copyright (c) 2026, Innocent P M and contributors
# For license information, please see license.txt

from orionlink.dashboard_utils import get_dashboard
from orionlink.manager_pages import open_page, setup_steps

no_cache = 1


def get_context(context):
	site = open_page(context, "/vendor-dashboard", "Overview")
	context.update(get_dashboard(site.name))
	context.steps = setup_steps(site)
	context.steps_done = sum(step["done"] for step in context.steps)
	return context
