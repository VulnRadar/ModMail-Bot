"""The cog every cog of the bot is built on."""

import logging
from typing import override

from discord.ext import commands


class BaseCog(commands.Cog):
    """
    A cog that logs when it is loaded and unloaded.

    Parameters
    ----------
    logger : logging.Logger
        Where those two lines go, usually the logger of the cog's module.
    """

    def __init__(self, logger: logging.Logger) -> None:
        super().__init__()
        self.logger: logging.Logger = logger

    @override
    async def cog_load(self) -> None:
        """Log that the cog is loaded."""
        self.logger.info("%s has been loaded.", self.qualified_name)

    @override
    async def cog_unload(self) -> None:
        """Log that the cog is unloaded."""
        self.logger.info("%s has been unloaded.", self.qualified_name)
