from orionlink.manager_pages import open_page, setup_steps

no_cache = 1


def get_context(context):
	site = open_page(context, "/onboarding", "Setup")
	context.steps = setup_steps(site)
	context.steps_done = sum(step["done"] for step in context.steps)
	return context
