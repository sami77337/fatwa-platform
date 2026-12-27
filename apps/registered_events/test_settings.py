"""Opt-in isolated native PostgreSQL tests without changing common profiles."""
from config.settings.campaign_review import *  # noqa: F403

INSTALLED_APPS = [*INSTALLED_APPS, "apps.registered_events.apps.RegisteredEventsConfig"]  # noqa: F405
FATWA_REGISTERED_EVENT_LEDGER_ENABLED = False
FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY = None
