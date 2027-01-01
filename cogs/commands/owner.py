"""The /owner commands."""

import logging

import discord
from discord import Interaction, app_commands
from discord.ext import commands

from backend.base_db import BaseData
from core import Bot, blacklist
from core.cog import BaseCog
from core.config import SYNC_GUILD_ID
from core.functions.owner_cmds import first_panel_text
from core.slash import make_autocomplete, owner_only
from core.ui.layouts import plain
from core.updater import ui as updater
from core.views.owner_views import ControlPanelView

_logger: logging.Logger = logging.getLogger(__name__)


class OwnerCommands(BaseCog, name="Owner Commands"):
    """
    A set of commands only to used by the bot creators.

    This cog provides owner-only administrative commands for bot management,
    blacklist management, and system control.
    """

    def __init__(self, bot: Bot) -> None:
        """
        Initialize the `OwnerCommands` cog.

        Parameters
        ----------
        bot : Bot
            The bot instance to which this cog is added.
        """
        super().__init__(logger=_logger)
        self.bot: Bot = bot

    owner_cmds: app_commands.Group = app_commands.Group(
        name="owner",
        description="Commands restricted to owners-only.",
        guild_ids=[SYNC_GUILD_ID],
        # Only who is offered the commands. `owner_only` decides who may use
        # them.
        default_permissions=discord.Permissions(administrator=True),
    )

    @owner_cmds.command(name="control-panel")
    @commands.guild_only()
    @owner_only
    async def control_panel(self, interaction: Interaction) -> None:
        """
        Display the bot control panel.

        Shows loaded and unloaded cogs with interactive controls.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        view = ControlPanelView(
            bot=self.bot,
            author=interaction.user.id,
            text=first_panel_text(self.bot),
        )
        await interaction.response.send_message(view=view)
        view.message = await interaction.original_response()

    @owner_cmds.command(name="reset-sequences")
    @owner_only
    async def reset_sequences(self, interaction: Interaction) -> None:
        """
        Reset all database sequences.

        Resets all sequences in the database to continue from the maximum id
        currently in each table. Use only when migrating databases.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        await interaction.response.defer()

        sql_script = """
        DO
        $$
        DECLARE
           tbl_name text;
           seq_name text;
           max_id bigint;
        BEGIN
           FOR tbl_name, seq_name IN (
              SELECT
                 table_name::text,
                 pg_get_serial_sequence(table_name::text, 'id')
              FROM
                 information_schema.columns
              WHERE
                 table_schema = current_schema() AND
                 column_name = 'id' AND
                 column_default LIKE 'nextval%'
           )
           LOOP
              EXECUTE format('SELECT MAX(id) FROM %I', tbl_name) INTO max_id;
              IF max_id IS NOT NULL THEN
                 EXECUTE format('SELECT setval(%L, %L)', seq_name, max_id);
              END IF;
           END LOOP;
        END
        $$;
        """

        try:
            await BaseData.db_connection.execute(sql_script)
        except Exception:
            _logger.exception("Could not reset the sequences.")
            # The loading message is public, and an answer would fill it.
            await interaction.delete_original_response()
            await interaction.followup.send(
                view=plain(
                    "An error occurred while resetting sequences.",
                    error=True,
                ),
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                view=plain(
                    "Sequences have been reset successfully.", success=True
                )
            )

    @owner_cmds.command(name="perm-blacklist")
    @owner_only
    @app_commands.describe(
        action="The action to perform: blacklist or unblacklist.",
        member="The member to blacklist or unblacklist.",
        reason="The reason for the action.",
    )
    @app_commands.autocomplete(
        action=make_autocomplete("blacklist", "unblacklist")
    )
    async def manage_perm_blacklist(
        self,
        interaction: Interaction,
        action: str,
        member: discord.User | discord.Member,
        reason: str,
    ) -> None:
        """
        Manage permanent blacklist.

        Blacklists or unblacklists a user from using the bot permanently.
        Blacklisted users cannot use any bot commands.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        action : str
            The action to perform: "blacklist" or "unblacklist".
        member : discord.User | discord.Member
            The member to blacklist or unblacklist.
        reason : str
            The reason for the action.
        """
        await blacklist.change(
            interaction, blacklist.PERMANENT, action, member, reason
        )

    @owner_cmds.command(name="perm-blacklisted")
    @owner_only
    async def perm_blacklisted(self, interaction: Interaction) -> None:
        """
        Display permanently blacklisted users.

        Shows a paginated list of all permanently blacklisted users
        with their reasons for blacklisting.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        await blacklist.show(interaction, blacklist.PERMANENT)

    @owner_cmds.command(name="misc-blacklist")
    @owner_only
    @app_commands.describe(
        action="The action to perform: blacklist or unblacklist.",
        member="The member to blacklist or unblacklist.",
        reason="The reason for the action.",
    )
    @app_commands.autocomplete(
        action=make_autocomplete("blacklist", "unblacklist")
    )
    async def manage_misc_blacklist(
        self,
        interaction: Interaction,
        action: str,
        member: discord.User | discord.Member,
        reason: str,
    ) -> None:
        """
        Manage miscellaneous blacklist.

        Blacklists or unblacklists a user from using miscellaneous features
        like suggestions and bug reports.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        action : str
            The action to perform: "blacklist" or "unblacklist".
        member : discord.User | discord.Member
            The member to blacklist or unblacklist.
        reason : str
            The reason for the action.
        """
        await blacklist.change(
            interaction, blacklist.MISC, action, member, reason
        )

    @owner_cmds.command(name="misc-blacklisted")
    @owner_only
    async def misc_blacklisted(self, interaction: Interaction) -> None:
        """
        Display miscellaneous blacklisted users.

        Shows a paginated list of all users blacklisted from miscellaneous
        features with their reasons for blacklisting.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        await blacklist.show(interaction, blacklist.MISC)

    update_cmds: app_commands.Group = app_commands.Group(
        name="update",
        description="Install signed releases of the bot.",
        parent=owner_cmds,
    )

    @update_cmds.command(name="check")
    @owner_only
    async def update_check(self, interaction: Interaction) -> None:
        """
        Check for a newer release.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        await updater.check(self.bot, interaction)

    # Install and rollback check UPDATE_OWNER_IDS themselves.
    @update_cmds.command(name="install")
    async def update_install(self, interaction: Interaction) -> None:
        """
        Install the latest release, after a confirmation.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        await updater.install(self.bot, interaction)

    @update_cmds.command(name="rollback")
    async def update_rollback(self, interaction: Interaction) -> None:
        """
        Go back to the previous version, after a confirmation.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        await updater.rollback(self.bot, interaction)

    @update_cmds.command(name="status")
    @owner_only
    async def update_status(self, interaction: Interaction) -> None:
        """
        Show the running version and the update setup.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction object.
        """
        await updater.status(self.bot, interaction)


async def setup(bot: Bot) -> None:
    """
    Set up the OwnerCommands cog.

    Parameters
    ----------
    bot : Bot
        The bot instance to add the cog to.
    """
    await bot.add_cog(OwnerCommands(bot))
