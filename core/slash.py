"""Checks and suggestions for slash commands."""

import functools
import logging
from collections.abc import Callable, Coroutine
from typing import cast

import discord
from discord import app_commands

from core.ui.layouts import plain

_logger: logging.Logger = logging.getLogger(__name__)

# Discord shows no more suggestions than this.
_MOST_CHOICES = 25


async def _refuse(interaction: discord.Interaction) -> None:
    view = plain("This command is owner only!", error=True)
    try:
        _ = await interaction.response.send_message(view=view, ephemeral=True)
    except discord.InteractionResponded:
        await interaction.followup.send(view=view, ephemeral=True)


def owner_only[**P](
    command: Callable[P, Coroutine[object, object, None]],
) -> Callable[P, Coroutine[object, object, None]]:
    """
    Run a command only for the bot's owners.

    Everyone is refused when the owner list is empty, and nothing runs when
    there is no interaction to take the user from.

    Parameters
    ----------
    command : callable
        A command or button callback that takes the interaction.

    Returns
    -------
    callable
        The guarded callback.
    """

    @functools.wraps(command)
    async def guarded(*args: P.args, **kwargs: P.kwargs) -> None:
        interaction = next(
            (
                value
                for value in (*args, *kwargs.values())
                if isinstance(value, discord.Interaction)
            ),
            None,
        )
        if interaction is None:
            _logger.error(
                "Refused %s: no interaction to check.", command.__name__
            )
            return
        owners = cast(
            "set[int] | None",
            getattr(interaction.client, "owner_ids", None),
        )
        if not owners or interaction.user.id not in owners:
            await _refuse(interaction)
            return
        await command(*args, **kwargs)

    return guarded


def make_autocomplete(
    *options: str,
) -> Callable[
    [discord.Interaction, str],
    Coroutine[object, object, list[app_commands.Choice[str]]],
]:
    """
    Suggest the options that contain what the user has typed.

    Parameters
    ----------
    *options : str
        Everything that can be suggested.

    Returns
    -------
    callable
        A callback for :func:`discord.app_commands.autocomplete`.
    """
    choices = [app_commands.Choice(name=item, value=item) for item in options]

    async def autocomplete(
        _: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        typed = current.lower()
        found = [item for item in choices if typed in item.name.lower()]
        return found[:_MOST_CHOICES]

    return autocomplete
