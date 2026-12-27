"""Isolated development test composition; no provider or grants activated."""
from config.settings.campaign_review import *  # noqa: F403

INSTALLED_APPS = [*INSTALLED_APPS]  # noqa: F405
if "apps.registered_events.apps.RegisteredEventsConfig" not in INSTALLED_APPS:
    INSTALLED_APPS.append("apps.registered_events.apps.RegisteredEventsConfig")
FATWA_REGISTERED_EVENT_LEDGER_ENABLED = False
FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY = None
