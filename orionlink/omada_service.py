# Compatibility shim — this module was renamed to orionlink.omada_auth.
# Import from orionlink.omada_auth in new code.
from orionlink.omada_auth import (
	OmadaAuthError,
	_new_session,
	_operator_login,
	_settings,
	authorize_client,
	diagnose,
	get_live_stats,
	site_controller,
)
