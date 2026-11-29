from __future__ import annotations

import asyncio
from time import monotonic
from typing import cast

from discord import Interaction, Message
from discord.ext import commands

from backend.base_db import BaseData
from core.config import ALL_COGS, IGNORED_COGS
from core.ui.layouts import clip


async def is_blacklisted(interaction: Interaction) -> bool:
    """
    Check if a user is blacklisted from using the bot.

    Parameters
    ----------
    interaction : Interaction
        The interaction object containing the user information.

    Returns
    -------
    bool
        True if the user is blacklisted, False otherwise.

    Raises
    ------
    ValueError
        If the database connection is not initialized.
    """
    user_id = interaction.user.id

    if not BaseData.db_connection:
        raise ValueError("Database connection is not initialized.")

    blacklisted_user = await BaseData.db_connection.fetchrow(
        "SELECT * FROM perm_blacklist WHERE user_id = $1",
        user_id,
    )
    return blacklisted_user is not None


# Messages cost one lookup per user in this many seconds. Anyone can send a
# direct message, so each must not cost a query of its own.
_FRESH_SECONDS = 30.0
_REMEMBERED = 1000
_recent: dict[int, tuple[float, asyncio.Future[bool]]] = {}


async def _on_the_blacklist(user_id: int) -> bool:
    row = cast(
        "object",
        await BaseData.db_connection.fetchrow(
            "SELECT * FROM perm_blacklist WHERE user_id = $1",
            user_id,
        ),
    )
    return row is not None


def forget_blacklist_answer(user_id: int) -> None:
    """
    Make the next message of a user ask the database again.

    Parameters
    ----------
    user_id : int
        The user whose place on a blacklist changed.
    """
    _recent.pop(user_id, None)


async def is_blacklisted_message(message: Message) -> bool:
    """
    Check if the author of a message is blacklisted from using the bot.

    The answer is kept for a short while, so a change made outside the bot's
    commands takes that long to apply. Commands and buttons always ask the
    database, with `is_blacklisted`.

    Parameters
    ----------
    message : Message
        The Message object containing the user information.

    Returns
    -------
    bool
        True if the user is blacklisted, False otherwise.
    """
    user_id = message.author.id
    known = _recent.get(user_id)
    if known is None or known[0] <= monotonic():
        if len(_recent) >= _REMEMBERED:
            _recent.clear()
        lookup = asyncio.ensure_future(_on_the_blacklist(user_id))
        known = (monotonic() + _FRESH_SECONDS, lookup)
        _recent[user_id] = known
    try:
        # Shielded: one caller being cancelled must not cancel it for others.
        return await asyncio.shield(known[1])
    except BaseException:
        # A cancelled lookup must not stay either.
        if _recent.get(user_id) is known:
            del _recent[user_id]
        raise


# Five lists of this length still fit in one message.
_LIST_LIMIT = 650
_ALWAYS_LOADED = (
    "-# These cogs are always loaded and cannot be unloaded via the control "
    "panel.\n"
)


def _cog_list(title: str, cogs: list[str], start: str, joint: str) -> str:
    """Write one list of the control panel, or nothing when it is empty."""
    if not cogs:
        return ""
    names = clip(joint.join(cogs), _LIST_LIMIT)
    return f"\n**{title} (`{len(cogs)}`)**\n{start}{names}\n```"


def first_panel_text(bot: commands.AutoShardedBot) -> str:
    """
    List the cogs for a control panel that was just asked for.

    Parameters
    ----------
    bot : commands.AutoShardedBot
        The bot instance to retrieve the loaded and unloaded cogs.

    Returns
    -------
    str
        The text of the panel.
    """
    loaded = sorted(bot.cogs)
    unloaded = [cog for cog in ALL_COGS if cog not in loaded]
    return (
        "### Control Panel"
        + _cog_list("Loaded Cogs", loaded, "```diff\n+", "\n+")
        + _cog_list("Unloaded Cogs", unloaded, "```diff\n- ", "\n")
    )


def control_panel_text(bot: commands.AutoShardedBot) -> str:
    """
    List the cogs for a control panel after something changed.

    Parameters
    ----------
    bot : commands.AutoShardedBot
        The bot instance to retrieve the loaded and unloaded cogs.

    Returns
    -------
    str
        The text of the panel.
    """

    def managed(cogs: list[str], kind: str) -> list[str]:
        return sorted(
            cog
            for cog in cogs
            if cog.endswith(kind) and cog not in IGNORED_COGS
        )

    loaded = [cog for cog in bot.cogs if cog in ALL_COGS]
    unloaded = [cog for cog in ALL_COGS if cog not in bot.cogs]
    added, gone = "```diff\n+", "```diff\n-"
    return (
        "### Control Panel"
        + _cog_list(
            "Loaded Commands", managed(loaded, "Commands"), added, "\n+"
        )
        + _cog_list(
            "Loaded Handlers", managed(loaded, "Handler"), added, "\n+"
        )
        + _cog_list(
            "Unloaded Commands", managed(unloaded, "Commands"), gone, "\n-"
        )
        + _cog_list(
            "Unloaded Handlers", managed(unloaded, "Handler"), gone, "\n-"
        )
        + _cog_list(
            "Perm Loaded Cogs",
            sorted(cog for cog in bot.cogs if cog in IGNORED_COGS),
            f"{_ALWAYS_LOADED}```fix\n*",
            "\n*",
        )
    )
