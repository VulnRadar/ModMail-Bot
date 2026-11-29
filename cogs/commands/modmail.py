"""The /modmail commands."""

import logging

from discord import Interaction, Permissions, app_commands

from core import Bot
from core.close import allowed_ticket, close_ticket
from core.cog import BaseCog
from core.views.modmail_views import NoteModal

_logger: logging.Logger = logging.getLogger(__name__)


class ModMailCommands(BaseCog, name="ModMail Commands"):
    """
    A set of commands for ModMail.

    This class provides Discord slash commands for managing ModMail tickets:
    closing threads with their transcript and writing private staff notes.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    """

    def __init__(self, bot: Bot) -> None:
        """
        Initialize the ModMailCommands cog.

        Parameters
        ----------
        bot : Bot
            The Discord bot instance to associate with this cog.
        """
        super().__init__(logger=_logger)
        self.bot: Bot = bot

    modmail_cmds: app_commands.Group = app_commands.Group(
        name="modmail",
        description="ModMail Ticket Commands.",
        guild_only=True,
        # Only who is offered the commands. The checks are in the commands.
        default_permissions=Permissions(manage_messages=True),
    )

    @modmail_cmds.command(name="close")
    async def modmail_close(self, interaction: Interaction) -> None:
        """
        Close a ModMail thread.

        This command closes the current ModMail thread, generates a transcript,
        notifies the user and deletes the channel after a 3-second delay.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object containing command context.

        Notes
        -----
        - Command can only be used in ticket channels of the ModMail server
        - Only administrators and ModMail staff roles may use it
        - The Close ticket button of the ticket header does the same
        """
        await close_ticket(self.bot, interaction)

    @modmail_cmds.command(name="note")
    async def modmail_note(self, interaction: Interaction) -> None:
        """
        Write a private staff note in a ticket.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object containing command context.

        Notes
        -----
        - Same checks as closing, repeated when the form is submitted
        - The user never sees the note, and no transcript keeps it
        """
        if await allowed_ticket(interaction, NoteModal.ACTION) is not None:
            await interaction.response.send_modal(NoteModal())


async def setup(bot: Bot) -> None:
    """
    Set up the ModMailCommands cog.

    This function adds the ModMailCommands cog to the provided bot instance.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance to add the cog to.
    """
    await bot.add_cog(ModMailCommands(bot))
