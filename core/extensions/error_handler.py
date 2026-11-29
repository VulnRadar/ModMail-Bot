"""Answer and report the errors of slash commands."""

import contextlib
import logging
from typing import final, override

import discord
from discord import Interaction, app_commands

from core.bot import Bot
from core.cog import BaseCog
from core.ui.layouts import notice
from core.ui.reports import print_error, send_report

_logger: logging.Logger = logging.getLogger(__name__)


def _title(command: object) -> str:
    """Name a command, with its groups listed from the innermost one."""
    if not isinstance(command, app_commands.Command):
        return "Command not found"
    names: list[str] = []
    group = command.parent
    while group is not None:
        names.append(group.name)
        group = group.parent
    return "/" + " ".join([*names, command.name])


async def _reply(
    interaction: Interaction,
    title: str,
    text: str,
    *,
    ephemeral: bool = False,
) -> None:
    view = notice(title, text, error=True)
    # The command may answer between the check and the reply.
    with contextlib.suppress(discord.InteractionResponded):
        if not interaction.response.is_done():
            _ = await interaction.response.send_message(
                view=view, ephemeral=ephemeral
            )
            return
    await interaction.followup.send(view=view, ephemeral=ephemeral)


@final
class ErrorHandler(BaseCog, name="Error Handler"):
    """
    The error handler of the command tree, while the cog is loaded.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    """

    def __init__(self, bot: Bot) -> None:
        super().__init__(_logger)
        self.bot: Bot = bot
        self._previous = bot.tree.on_error

    @override
    async def cog_load(self) -> None:
        """Take over the command tree's errors."""
        self._previous = self.bot.tree.on_error
        _ = self.bot.tree.error(self.on_error)
        await super().cog_load()

    @override
    async def cog_unload(self) -> None:
        """Give the command tree its own handler back."""
        self.bot.tree.on_error = self._previous
        await super().cog_unload()

    async def on_error(
        self,
        interaction: Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        """
        Tell the user what went wrong, and report what was not expected.

        Parameters
        ----------
        interaction : Interaction
            The command that failed.
        error : app_commands.AppCommandError
            Why it failed.
        """
        if isinstance(error, app_commands.BotMissingPermissions):
            missing = ", ".join(error.missing_permissions)
            text = (
                "I don't have the required permissions for this command, "
                f"I need ``{missing}`` permission to proceed with this "
                "command."
            )
            await _reply(interaction, "Error", text, ephemeral=True)
        elif isinstance(error, app_commands.MissingPermissions):
            missing = ", ".join(error.missing_permissions)
            text = (
                "You don't have the required permissions for this command, "
                f"you need ``{missing}`` permission to use this command."
            )
            await _reply(interaction, "Error", text, ephemeral=True)
        elif isinstance(error, app_commands.CommandSignatureMismatch):
            text = (
                f"The signature of the command {error.command.name} seems to "
                "be different by the one provided by discord. To fix this "
                "issue please request the developers to sync the commands. "
                "If the issue still persists please contact the devs."
            )
            await _reply(interaction, "Error", text)
        else:
            await self._unexpected(interaction, error)

    async def _unexpected(
        self,
        interaction: Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        print_error(
            f"Ignoring exception in command {interaction.command}:", error
        )
        await send_report(_title(interaction.command), interaction, error)
        apology = (
            "An unexpected error has occurred.\n"
            "The developers have been notified of it."
        )
        await _reply(interaction, "Sorry...", apology, ephemeral=True)


async def setup(bot: Bot) -> None:
    """
    Add the error handler to the bot.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    """
    await bot.add_cog(ErrorHandler(bot))
