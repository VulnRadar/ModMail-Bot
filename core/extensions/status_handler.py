"""Rotate the bot's status."""

import logging
from collections.abc import Iterator
from typing import final, override

import discord
from discord.ext import tasks

from core.bot import Bot
from core.cog import BaseCog
from core.config import BotData

_logger: logging.Logger = logging.getLogger(__name__)

# How long one status line stays up.
STATUS_SECONDS = 600


def _lines() -> Iterator[str]:
    """Give the status lines, each shown after "Listening to"."""
    return iter(
        (
            f"version {BotData.VERSION}",
            "direct messages. Send one for support",
        )
    )


@final
class StatusHandler(BaseCog, name="Status Handler"):
    """
    Show one status line after another while the cog is loaded.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    """

    def __init__(self, bot: Bot) -> None:
        super().__init__(_logger)
        self.bot: Bot = bot
        self._status: Iterator[str] = iter(())

    @override
    async def cog_load(self) -> None:
        """Start rotating."""
        _ = self.status_task.start()
        await super().cog_load()

    @override
    async def cog_unload(self) -> None:
        """Stop rotating."""
        self.status_task.cancel()
        await super().cog_unload()

    @tasks.loop(seconds=STATUS_SECONDS)
    async def status_task(self) -> None:
        """Show the next status line."""
        await self.bot.wait_until_ready()
        line = next(self._status, None)
        if line is None:
            self._status = _lines()
            line = next(self._status)
        await self.bot.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.listening, name=line
            )
        )


async def setup(bot: Bot) -> None:
    """
    Add the status rotation to the bot.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    """
    await bot.add_cog(StatusHandler(bot))
