"""Built-in intelligence modules. Each is an independent plugin and can be disabled or replaced."""

from teleint.modules.digital_footprint import DigitalFootprintPlugin
from teleint.modules.profile_monitor import ProfileMonitorPlugin
from teleint.modules.public_groups import PublicGroupsPlugin
from teleint.modules.public_messages import PublicMessagesPlugin
from teleint.modules.telegram_user import TelegramUserPlugin
from teleint.modules.username_intel import UsernameIntelPlugin

BUILTIN_PLUGINS = [
    TelegramUserPlugin,
    UsernameIntelPlugin,
    PublicGroupsPlugin,
    PublicMessagesPlugin,
    ProfileMonitorPlugin,
    DigitalFootprintPlugin,
]

__all__ = ["BUILTIN_PLUGINS"]
