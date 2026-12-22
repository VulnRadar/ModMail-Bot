import os
import tomllib
from pathlib import Path
from typing import cast

_PROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"
_VERSION = cast(
    "str",
    tomllib.loads(_PROJECT.read_text(encoding="utf-8"))["project"]["version"],
)


class BotData:
    """
    Contains metadata and dynamic properties related to the bot.

    Attributes
    ----------
    VERSION : str
        The current version of the bot, as written in pyproject.toml.
    SUPPORT_SERVER : str
        Link to the support server.
    AVATAR_URL : str or None
        Optional URL for the bot's avatar.
    """

    VERSION: str = _VERSION
    SUPPORT_SERVER: str = "https://discord.gg/are5EbWwUj"
    AVATAR_URL: str | None = None


# Ownership and Permissions
OWNER_IDS: set[int] = {
    418941954252996609,  # RejectModders
    705580703818973244,  # ModderSlays
    655344094478073856,  # Wolf
}

FOOTER_TEXT: str = (
    "VulnRadar ModMail | Made by RejectModders | Operated by WSLATL LLC"
)
MAIN_COLOR: int = 0x5865F2  # Discord blurple
SUCCESS_COLOR: int = 0x00FF00  # Green
ERROR_COLOR: int = 0xFF0000  # Red
NOTE_COLOR: int = 0xF0B232  # Amber, for staff notes

# Cog Configuration
COG_DIR: str = "cogs"  # The base directory of the cogs to be loaded
ALL_COGS: list[str] = []  # A list of all the cogs that have been loaded
IGNORED_COGS: list[str] = [
    "Owner Commands",
]

# Logging Configuration
# launcher.py sets MODMAIL_HOME to the server folder, because a release runs
# from a folder of its own. Without it, logs stay in the working folder.
_HOME: str = os.getenv("MODMAIL_HOME", "")
LOG_DIR: str = str(Path(_HOME, "logs"))  # Where old logs are stored
LOG_FILE: str = str(Path(_HOME, "bot.log"))  # The current log file
MAX_LOGS: int = 10  # The maximum number of logs to store
MAX_LOG_SIZE: int = 5 * 1024 * 1024  # Maximum log file size (5 MB)
LOG_LEVEL: str = "INFO"  # The logging level for the application | Allowed Levels: DEBUG, INFO, WARNING, ERROR, CRITICAL
LOG_DEBUG: bool = False  # A flag to enable or disable debug mode

# Server Configuration
SYNC_GUILD_ID: int = 1472073730934050891
BLACKLIST_LOG_CHANNEL: int = 1472497217343324181
LOG_CHANNEL: int = 1472497299107348693
RELOAD_CHANNEL: int = 1472497358708281424

# Modmail Configuration
MODMAIL_SERVER_ID: int = 1472073730934050891
MODMAIL_CATEGORY_NAME: str = "ModMail Tickets"
MODMAIL_STAFF_PING: int = 1472159474486874257
# Roles that may close tickets. Administrators can always close them.
MODMAIL_STAFF_ROLE_IDS: set[int] = {MODMAIL_STAFF_PING}
MODMAIL_DASHBOARD_URL: str = "https://modmail.vulnradar.dev"


APPEAL_URL: str = (
    "https://vulnradar.dev/contact"  # The link to submit an appeal
)

# Release updates (docs/updating.md). Releases run with their own copy of this
# file, so change these in the repository, not only on the server.

# Public keys that may sign a release, one "ssh-ed25519 AAAA..." line each.
# Public keys only. List a second one to change keys. Empty turns updating off.
UPDATE_SIGNERS: tuple[str, ...] = ()
# Users who may run /owner update install and rollback.
UPDATE_OWNER_IDS: set[int] = {
    418941954252996609,  # RejectModders
}
# Post to LOG_CHANNEL at start when a newer release exists. Never installs.
UPDATE_CHECK_ON_START: bool = False
