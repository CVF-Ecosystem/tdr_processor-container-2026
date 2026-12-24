"""New desktop window for TDR reports. Presentation only: no import, schedule, mail or store logic here."""
from .main_view import HIDE_NOTICE, MainView, card, close_plan, mount, next_run_text
from .settings_view import open_settings

__all__ = ["HIDE_NOTICE", "MainView", "card", "close_plan", "mount", "next_run_text", "open_settings"]
