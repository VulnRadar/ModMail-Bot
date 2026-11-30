from __future__ import annotations

import asyncio
import datetime
import importlib
import os
import sys
from typing import TYPE_CHECKING, override

import discord
from discord import ButtonStyle, Interaction, TextChannel
from discord.ui import ActionRow, Button, TextDisplay

from backend.cache import Cache
from core import Bot
from core.config import (
    ALL_COGS,
    COG_DIR,
    IGNORED_COGS,
    LOG_CHANNEL,
    LOG_DIR,
    LOG_FILE,
    RELOAD_CHANNEL,
    SYNC_GUILD_ID,
    BotData,
)
from core.functions.info_cmds import count_commands
from core.functions.owner_cmds import control_panel_text
from core.ui.layouts import box, clip, escape, heading, notice, plain, profile
from core.ui.views import ActionButton, BaseLayout
from launcher import RESTART_EXIT_CODE

if TYPE_CHECKING:
    import importlib.util

_LOG_NUMBERS = (
    "1️⃣",
    "2️⃣",
    "3️⃣",
    "4️⃣",
    "5️⃣",
    "6️⃣",
    "7️⃣",
    "8️⃣",
    "9️⃣",
    "🔟",
)
# A message holds 40 components: this text, then 19 rows of one menu each.
_MOST_MENUS = 19
# Room for an error inside a code block with its title.
_ERROR_LIMIT = 3500


async def restart_process(bot: Bot) -> None:
    """Restart the bot.

    Under launcher.py the bot closes and asks to be started again, so that
    the launcher picks the version to run. Without it the process replaces
    itself.

    Parameters
    ----------
    bot : Bot
        The bot to restart.
    """
    if os.getenv("MODMAIL_LAUNCHER"):
        bot.exit_code = RESTART_EXIT_CODE
        await bot.close()
    else:
        os.execv(sys.executable, ["python"] + sys.argv)


class LogsView(BaseLayout):
    """View for displaying and selecting log files.

    This class creates a Discord UI view that allows users to select and
    retrieve log files through button interactions.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    """

    def __init__(self, bot: Bot) -> None:
        super().__init__(disable_on_timeout=False, timeout=None)
        self.bot: Bot = bot

    async def populate_buttons(self) -> None:
        """List the log files with a button each, up to 10 of them.

        The view stays empty when there are no log files.
        """
        log_files = self.get_sorted_log_files()[: len(_LOG_NUMBERS)]
        if not log_files:
            return

        lines: list[str] = []
        buttons: list[LogButton] = []
        for number, log_file in zip(_LOG_NUMBERS, log_files, strict=False):
            file_path = os.path.join(LOG_DIR, log_file)
            modified = await asyncio.to_thread(os.path.getmtime, file_path)
            age = self.time_ago(modified)
            lines.append(f"**{number} - {log_file}**\nModified: {age}")
            buttons.append(LogButton(log_file, self.bot, number))

        text = heading("All Bot Logs", "\n".join(lines))
        rows = [
            ActionRow(*buttons[start : start + 5])
            for start in range(0, len(buttons), 5)
        ]
        self.add_item(box(TextDisplay(text), *rows))

    def get_sorted_log_files(self) -> list[str]:
        """Get log files sorted by modification time.

        Returns
        -------
        list[str]
            List of log file names sorted by modification time.
            Returns empty list if LOG_DIR cannot be accessed.
        """
        try:
            return sorted(
                [f for f in os.listdir(LOG_DIR) if f.endswith(".log")],
                key=lambda x: os.path.getmtime(os.path.join(LOG_DIR, x)),
            )
        except OSError:
            return []

    def time_ago(self, timestamp: float) -> str:
        """
        Calculate the time difference between now and the given timestamp.

        Parameters
        ----------
        timestamp : float
            The file's modification time in seconds since the epoch.

        Returns
        -------
        str
            A human-readable string representing the time difference.
        """
        now = datetime.datetime.now()
        modified_time = datetime.datetime.fromtimestamp(timestamp)
        delta = now - modified_time

        days = delta.days
        seconds = delta.seconds
        hours, remainder = divmod(seconds, 3600)
        minutes, _ = divmod(remainder, 60)

        if days > 0:
            return f"{days} days, {hours} hours ago"
        if hours > 0:
            return f"{hours} hours, {minutes} minutes ago"
        if minutes > 0:
            return f"{minutes} minutes ago"
        return "Recent"


class LogButton(Button["LogsView"]):
    """Button for individual log file selection.

    Each button represents a specific log file and sends that file
    to the user's DMs when clicked.

    Parameters
    ----------
    log_file : str
        Name of the log file this button represents.
    bot : Bot
        The Discord bot instance.
    emoji : str
        Emoji to display on the button.
    """

    def __init__(self, log_file: str, bot: Bot, emoji: str) -> None:
        super().__init__(
            emoji=emoji,
            style=ButtonStyle.secondary,
            custom_id=f"log_{log_file}",
        )
        self.log_file: str = log_file
        self.bot: Bot = bot

    @override
    async def callback(self, interaction: Interaction) -> None:
        """Handle log file button click.

        Sends the selected log file to the user's DMs and provides
        feedback about the operation's success or failure.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction that triggered this callback.
        """
        await interaction.response.defer()

        try:
            file_path = os.path.join(LOG_DIR, self.log_file)
            file = discord.File(file_path)
            await interaction.user.send(file=file)

            text = f"The log file `{self.log_file}` has been sent to your DMs."
            await interaction.followup.send(
                view=plain(text, success=True), ephemeral=True
            )
        except Exception as e:
            text = f"Failed to send log file `{self.log_file}`: {e!s}"
            await interaction.followup.send(
                view=plain(text, error=True), ephemeral=True
            )


class CogManager:
    """Handles cog operations and discovery.

    This class manages loading, unloading, and reloading of Discord bot
    cogs (extensions), including bulk operations and cog discovery.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance to manage cogs for.
    """

    def __init__(self, bot: Bot) -> None:
        self.bot: Bot = bot
        self.cog_paths_cache: dict[str, str] = {}

    def get_loaded_cogs(self) -> list[str]:
        """Get list of currently loaded cog names.

        Returns
        -------
        list[str]
            Sorted list of currently loaded cog names.
        """
        return sorted(
            [
                cog
                for cog in ALL_COGS
                if cog in self.bot.cogs and cog not in IGNORED_COGS
            ]
        )

    def get_unloaded_cogs(self) -> list[str]:
        """Get list of cogs that can be loaded but aren't currently.

        Returns
        -------
        list[str]
            Sorted list of cog names that are available but not loaded.
        """
        loaded_cogs = set(self.bot.cogs.keys())
        return sorted(
            [
                cog
                for cog in ALL_COGS
                if cog not in loaded_cogs and cog not in IGNORED_COGS
            ]
        )

    def get_cog_paths(self) -> dict[str, str]:
        """Get mapping of cog names to their module paths.

        Returns
        -------
        dict[str, str]
            Dictionary mapping cog names to their module paths.
            Uses cached results if available.
        """
        if not self.cog_paths_cache:
            self.cog_paths_cache = {
                cog.qualified_name: cog.__module__
                for cog in self.bot.cogs.values()
            }
        return self.cog_paths_cache

    def find_cog_path(self, cog_name: str) -> str | None:
        """Find the module path for a given cog name.

        Searches through the cog directory structure to find the module
        path for a specific cog by name.

        Parameters
        ----------
        cog_name : str
            Name of the cog to find (spaces will be removed).

        Returns
        -------
        str | None
            Module path if found, None otherwise.
        """
        cog_name = cog_name.replace(" ", "")

        try:
            for folder in os.listdir(COG_DIR):
                folder_path = os.path.join(COG_DIR, folder)
                if not os.path.isdir(folder_path):
                    continue

                for cog_file in os.listdir(folder_path):
                    if not cog_file.endswith(".py"):
                        continue

                    file_path = os.path.join(folder_path, cog_file)
                    spec = importlib.util.spec_from_file_location(
                        cog_file[:-3], file_path
                    )

                    if spec and spec.loader:
                        module = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(module)

                        if hasattr(module, cog_name):
                            return f"{COG_DIR}.{folder}.{cog_file[:-3]}"
        except Exception:
            pass

        return None

    async def load_cog(self, cog_name: str) -> tuple[bool, str]:
        """Load a cog and return success status and message.

        Parameters
        ----------
        cog_name : str
            Name of the cog to load.

        Returns
        -------
        tuple[bool, str]
            Tuple of (success_status, message).
        """
        cog_path = self.find_cog_path(cog_name)
        if not cog_path:
            return False, f"Cog `{cog_name}` not found."

        try:
            await self.bot.load_extension(cog_path)
            self.cog_paths_cache.clear()  # Clear cache
            return True, f"Cog `{cog_name}` loaded successfully."
        except Exception as e:
            return False, f"Failed to load `{cog_name}`: {e!s}"

    async def unload_cog(self, cog_name: str) -> tuple[bool, str]:
        """Unload a cog and return success status and message.

        Parameters
        ----------
        cog_name : str
            Name of the cog to unload.

        Returns
        -------
        tuple[bool, str]
            Tuple of (success_status, message).
        """
        cog_paths = self.get_cog_paths()
        cog_path = cog_paths.get(cog_name)

        if not cog_path:
            return False, f"Cog `{cog_name}` not found or not loaded."

        try:
            await self.bot.unload_extension(cog_path)
            self.cog_paths_cache.clear()  # Clear cache
            return True, f"Cog `{cog_name}` unloaded successfully."
        except Exception as e:
            return False, f"Failed to unload `{cog_name}`: {e!s}"

    async def reload_cog(self, cog_name: str) -> tuple[bool, str]:
        """Reload a cog and return success status and message.

        Parameters
        ----------
        cog_name : str
            Name of the cog to reload.

        Returns
        -------
        tuple[bool, str]
            Tuple of (success_status, message).
        """
        cog_paths = self.get_cog_paths()
        cog_path = cog_paths.get(cog_name)

        if not cog_path:
            return False, f"Cog `{cog_name}` not found or not loaded."

        try:
            await self.bot.reload_extension(cog_path)
            return True, f"Cog `{cog_name}` reloaded successfully."
        except Exception as e:
            return False, f"Failed to reload `{cog_name}`: {e!s}"

    async def bulk_operation(self, operation: str) -> tuple[bool, str, int]:
        """Perform bulk operations on all cogs.

        Parameters
        ----------
        operation : str
            The operation to perform ('load', 'unload', or 'reload').

        Returns
        -------
        tuple[bool, str, int]
            Tuple of (success_status, message, success_count).
        """
        success_count: int = 0
        errors: list[str] = []

        try:
            if operation == "load":
                cogs = self.get_unloaded_cogs()
            elif operation in ("unload", "reload"):
                cogs = self.get_loaded_cogs()
            else:
                return False, f"Invalid operation: {operation}", 0

            if not cogs:
                return False, f"No cogs to {operation}.", 0

            for cog_name in cogs:
                if cog_name in IGNORED_COGS:
                    continue
                try:
                    if operation == "load":
                        success, msg = await self.load_cog(cog_name)
                    elif operation == "unload":
                        success, msg = await self.unload_cog(cog_name)
                    elif operation == "reload":
                        success, msg = await self.reload_cog(cog_name)
                    if success:
                        success_count += 1
                    else:
                        errors.append(f"{cog_name}: {msg}")
                except Exception as e:
                    errors.append(f"{cog_name}: {e!s}")

            self.cog_paths_cache.clear()  # Clear cache

            if errors:
                error_msg = (
                    f"Completed with {len(errors)} errors:\n"
                    + "\n".join(errors[:5])
                )
                if len(errors) > 5:
                    error_msg += f"\n... and {len(errors) - 5} more errors"
                return False, error_msg, success_count

            return (
                True,
                f"\nSuccessfully {operation}ed {success_count} cogs.",
                success_count,
            )

        except Exception as e:
            return False, f"Bulk {operation} failed: {e!s}", success_count


class CogDropdown(discord.ui.Select["CogDropdownView"]):
    """Dropdown for selecting individual cogs.

    Creates a dropdown menu that allows users to select a specific cog
    for loading, unloading, or reloading operations.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    interaction : Interaction
        The Discord interaction that created this dropdown.
    operation : str
        The operation to perform ('load', 'unload', or 'reload').
    panel : ControlPanelView | None, optional
        The control panel to update after the operation, by default None.
    start_index : int, optional
        Starting index for pagination, by default 0.
    end_index : int, optional
        Ending index for pagination, by default 25.
    """

    def __init__(
        self,
        bot: Bot,
        interaction: Interaction,
        operation: str,
        *,
        panel: ControlPanelView | None = None,
        start_index: int = 0,
        end_index: int = 25,
    ) -> None:
        self.bot: Bot = bot
        self.interaction: Interaction = interaction
        self.operation: str = operation.lower()
        self.panel: ControlPanelView | None = panel
        self.cog_manager: CogManager = CogManager(bot)

        # Get appropriate cog list based on operation
        if self.operation == "load":
            cog_list = self.cog_manager.get_unloaded_cogs()
        else:  # reload or unload
            cog_list = self.cog_manager.get_loaded_cogs()

        # Apply pagination
        cog_list = cog_list[start_index:end_index]

        options = [
            discord.SelectOption(label=cog_name) for cog_name in cog_list
        ]
        placeholder = f"Choose a cog to {self.operation} ({start_index + 1}-{end_index})..."

        super().__init__(
            placeholder=placeholder,
            min_values=1,
            max_values=1,
            options=options,
        )

    @override
    async def callback(self, interaction: Interaction) -> None:
        """Handle cog selection.

        Performs the selected operation on the chosen cog and provides
        user feedback about the operation's success or failure.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction that triggered this callback.
        """
        cog_name = self.values[0]

        if self.view is not None:
            await self.view.interaction.delete_original_response()

        # Show operation in progress
        progress = notice(
            f"{self.operation.capitalize()}ing {cog_name}...",
            f"Please wait while the cog is {self.operation}ed.",
        )
        await interaction.response.send_message(view=progress, ephemeral=True)

        # Send notification
        await NotificationManager(self.bot).send_cog_notification(
            interaction, self.operation.capitalize(), cog_name
        )

        # Perform operation
        if self.operation == "load":
            success, message = await self.cog_manager.load_cog(cog_name)
        elif self.operation == "unload":
            success, message = await self.cog_manager.unload_cog(cog_name)
        else:  # reload
            success, message = await self.cog_manager.reload_cog(cog_name)

        # Update response
        title = f"{self.operation.capitalize()} {'Successful' if success else 'Failed'}"
        result = notice(title, message, error=not success)
        await interaction.edit_original_response(view=result)

        # Update control panel if there is one
        if self.panel and success:
            await self.panel.refresh()


class CogDropdownView(BaseLayout):
    """View containing cog dropdown(s) with pagination support.

    Creates a view that can contain multiple dropdowns if there are
    more than 25 cogs, with each dropdown handling up to 25 items.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    interaction : Interaction
        The Discord interaction that created this view.
    operation : str
        The operation to perform ('load', 'unload', or 'reload').
    panel : ControlPanelView | None, optional
        The control panel to update after operations, by default None.
    """

    def __init__(
        self,
        bot: Bot,
        interaction: Interaction,
        operation: str,
        panel: ControlPanelView | None = None,
    ) -> None:
        super().__init__(disable_on_timeout=False, timeout=None)
        self.bot: Bot = bot
        self.interaction: Interaction = interaction
        self.operation: str = operation.lower()

        cog_manager = CogManager(bot)

        # Determine the number of cogs based on operation
        if self.operation == "load":
            num_cogs = len(cog_manager.get_unloaded_cogs())
        else:  # reload or unload
            num_cogs = len(cog_manager.get_loaded_cogs())

        self.add_item(
            TextDisplay(f"Select a cog you want to {self.operation}...")
        )
        # Create dropdown items with pagination (25 items per dropdown)
        for i in range(0, min(num_cogs, 25 * _MOST_MENUS), 25):
            menu = CogDropdown(
                bot=bot,
                interaction=interaction,
                operation=operation,
                panel=panel,
                start_index=i,
                end_index=min(i + 25, num_cogs),
            )
            self.add_item(ActionRow(menu))


class NotificationManager:
    """Handles sending notifications to appropriate channels.

    Manages sending notifications about bot operations to designated
    Discord channels for logging and monitoring purposes.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    """

    def __init__(self, bot: Bot) -> None:
        self.bot: Bot = bot

    async def _send(
        self,
        channel_id: int,
        interaction: Interaction,
        title: str,
        first: str = "",
    ) -> None:
        """Post who asked for something to a channel."""
        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, TextChannel):
            return
        user = interaction.user
        author = profile(
            f"**{escape(user.display_name)}**", user.display_avatar.url
        )
        fields = (
            f"{first}**User**",
            user.mention,
            "**ID**",
            str(user.id),
            "**Username**",
            escape(user.name),
        )
        text = heading(title, "\n".join(fields))
        details: discord.ui.Item[discord.ui.LayoutView] = (
            profile(text, BotData.AVATAR_URL)
            if BotData.AVATAR_URL
            else TextDisplay(text)
        )
        view = discord.ui.LayoutView()
        view.add_item(box(author, details))
        await channel.send(view=view)

    async def send_cog_notification(
        self, interaction: Interaction, operation: str, cog_name: str
    ) -> None:
        """Send notification for an operation on one cog.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction to get user information from.
        operation : str
            The operation being performed.
        cog_name : str
            Name of the cog being operated on.
        """
        await self._send(
            RELOAD_CHANNEL,
            interaction,
            f"Cog {operation} Requested",
            f"**Cog**\n`{cog_name}`\n",
        )

    async def send_bulk_notification(
        self, interaction: Interaction, operation: str
    ) -> None:
        """Send notification for bulk operations.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction to get user information from.
        operation : str
            The bulk operation being performed.
        """
        await self._send(
            RELOAD_CHANNEL, interaction, f"All Cogs {operation} Requested"
        )

    async def send_restart_notification(
        self, interaction: Interaction
    ) -> None:
        """Send restart notification.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction to get user information from.
        """
        await self._send(LOG_CHANNEL, interaction, "Bot Restart Requested")

    async def send_shutdown_notification(
        self, interaction: Interaction
    ) -> None:
        """Send shutdown notification.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction to get user information from.
        """
        await self._send(LOG_CHANNEL, interaction, "Bot Shutdown Requested")


class ConfirmationView(BaseLayout):
    """Base confirmation view for destructive operations.

    Provides a base class for confirmation dialogs that require user
    confirmation before performing potentially destructive operations.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    interaction : Interaction
        The Discord interaction that initiated the operation.
    action_name : str
        Name of the action being confirmed.
    warning_text : str
        What the user is asked to be sure about.
    """

    def __init__(
        self,
        bot: Bot,
        interaction: Interaction,
        action_name: str,
        warning_text: str,
    ) -> None:
        super().__init__(disable_on_timeout=False, timeout=None)
        self.bot: Bot = bot
        self.interaction: Interaction = interaction
        self.action_name: str = action_name
        self.notification_manager: NotificationManager = NotificationManager(
            bot
        )
        verb = action_name.lower()
        happens = (
            f"If you continue, the bot will {verb}. This may interrupt any "
            "ongoing operations."
        )
        asked = "Please make sure you were given permission to"
        unsure = "If you're not sure, click the cancel button."
        paragraphs = (
            f"Are you sure you want to {warning_text}?",
            f"**What will happen next?**\n{happens}",
            f"**{asked} {verb} the bot.**\n{unsure}",
        )
        text = heading(
            "Confirmation Required", "\n\n".join(paragraphs), error=True
        )
        row = ActionRow(
            ActionButton(
                self.continue_action,
                label="Continue",
                style=ButtonStyle.green,
            ),
            ActionButton(
                self.cancel_action, label="Cancel", style=ButtonStyle.red
            ),
        )
        self.add_item(box(TextDisplay(text), row, error=True))

    async def continue_action(self, interaction: Interaction) -> None:
        """Override in subclasses.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction that triggered this callback.
        """
        del interaction

    async def cancel_action(self, interaction: Interaction) -> None:
        """Cancel the action.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction that triggered this callback.
        """
        cancelled = notice(
            f"{self.action_name} cancelled.",
            "You will have to re-run the control panel command again!",
            success=True,
        )
        await interaction.response.edit_message(view=cancelled)


class RestartConfirmationView(ConfirmationView):
    """Confirmation view specifically for bot restart.

    Handles the confirmation process for restarting the Discord bot,
    including sending notifications and executing the restart.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    interaction : Interaction
        The Discord interaction that initiated the restart.
    """

    def __init__(self, bot: Bot, interaction: Interaction) -> None:
        super().__init__(bot, interaction, "Restart", "restart the bot")

    @override
    async def continue_action(self, interaction: Interaction) -> None:
        """Execute bot restart.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction that triggered this callback.
        """
        restarting = notice(
            "Restarting...",
            "Please wait...\n\nYou can check the uptime to see if it restarted properly!!",
            success=True,
        )
        await interaction.response.edit_message(view=restarting)

        await self.notification_manager.send_restart_notification(interaction)
        await restart_process(self.bot)


class ShutdownConfirmationView(ConfirmationView):
    """Confirmation view specifically for bot shutdown.

    Handles the confirmation process for shutting down the Discord bot,
    including sending notifications and executing the shutdown.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance.
    interaction : Interaction
        The Discord interaction that initiated the shutdown.
    """

    def __init__(self, bot: Bot, interaction: Interaction) -> None:
        super().__init__(bot, interaction, "Shutdown", "shutdown the bot")

    @override
    async def continue_action(self, interaction: Interaction) -> None:
        """Execute bot shutdown.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction that triggered this callback.
        """
        stopping = notice(
            "Shutting down...",
            "Please wait while the bot is shutdown... the bot will not respond to commands if turned off!",
            success=True,
        )
        await interaction.response.edit_message(view=stopping)

        await self.notification_manager.send_shutdown_notification(interaction)
        await self.bot.close()


class ControlPanelView(BaseLayout):
    """
    Main control panel view with all bot management functions.

    Provides a comprehensive interface for managing bot operations including
    command synchronization, cog management, logging, and bot lifecycle control.

    Parameters
    ----------
    bot : Bot
        The Discord bot instance to manage
    author : int
        The user ID of the authorized user for this control panel
    text : str
        What the panel shows above its buttons.
    """

    def __init__(self, bot: Bot, author: int, text: str) -> None:
        super().__init__(author=author, disable_on_timeout=True)
        self.bot: Bot = bot
        self.cog_manager: CogManager = CogManager(bot)
        self.notification_manager: NotificationManager = NotificationManager(
            bot
        )
        self._text: TextDisplay[ControlPanelView] = TextDisplay(text)
        blue, green = ButtonStyle.blurple, ButtonStyle.green
        red, primary = ButtonStyle.red, ButtonStyle.primary
        layout = (
            (
                ("Sync Commands", blue, self.sync_commands),
                ("Current Logs", primary, self.current_logs),
                ("All Bot Logs", primary, self.all_logs),
            ),
            (
                ("Load Cog", green, self.load_cog),
                ("Unload Cog", red, self.unload_cog),
                ("Reload Cog", green, self.reload_cog),
            ),
            (
                ("Load All Cogs", green, self.load_all_cogs),
                ("Unload All Cogs", red, self.unload_all_cogs),
                ("Reload All Cogs", green, self.reload_all_cogs),
            ),
            (
                ("Restart Bot", red, self.restart_bot),
                ("Shutdown Bot", red, self.shutdown_bot),
            ),
        )
        rows = [
            ActionRow(
                *(
                    ActionButton(press, label=label, style=style)
                    for label, style, press in row
                )
            )
            for row in layout
        ]
        self.add_item(box(self._text, *rows))

    @override
    async def interaction_check(self, interaction: Interaction) -> bool:
        """
        Let only the owner who opened the panel press it.

        Parameters
        ----------
        interaction : Interaction
            The press.

        Returns
        -------
        bool
            Whether the press counts.
        """
        allowed = await super().interaction_check(interaction)
        if allowed and interaction.message is not None:
            # The command's own reply can be edited for 15 minutes only.
            self.message: discord.Message | None = interaction.message
        return allowed

    async def refresh(self) -> None:
        """Show the cogs as they are now, if the panel's message is known."""
        if self.message is not None:
            self._text.content = control_panel_text(self.bot)
            await self.message.edit(view=self)

    async def sync_commands(self, interaction: Interaction) -> None:
        """
        Synchronize bot commands globally and to specific guild.

        Syncs all slash commands and sub-commands both globally and to the
        configured sync guild, then updates the help cache.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click

        Raises
        ------
        Exception
            If command synchronization fails
        """
        progress = notice(
            "Synchronizing Commands...",
            "Please wait while all commands are synchronized... can take some time!",
        )
        await interaction.response.send_message(view=progress, ephemeral=True)

        try:
            synced_global = await self.bot.tree.sync()
            synced_guild = await self.bot.tree.sync(
                guild=discord.Object(SYNC_GUILD_ID)
            )

            (total_sub_commands, _, _, _) = await count_commands(
                bot=self.bot, guild_id=SYNC_GUILD_ID
            )

            guild = self.bot.get_guild(SYNC_GUILD_ID)
            guild_name = guild.name if guild else "Unknown Guild"

            done = notice(
                "Synchronization Complete",
                f"Synced {len(synced_global)} slash commands and {total_sub_commands} "
                f"sub-commands globally.\nSynced {len(synced_guild)} commands to {guild_name}.",
            )
            await interaction.edit_original_response(view=done)

        except Exception as e:
            why = clip(str(e).replace("```", "'''"), _ERROR_LIMIT)
            failed = notice(
                "Synchronization Failed", f"```{why}```", error=True
            )
            await interaction.edit_original_response(view=failed)
            raise
        finally:
            Cache.help_sync = True

    async def current_logs(self, interaction: Interaction) -> None:
        """
        Send current log file to user's DM.

        Retrieves the current log file and sends it as a direct message
        to the user who clicked the button.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        await interaction.response.defer()

        try:
            file = discord.File(LOG_FILE)
            await interaction.user.send(file=file)
            sent = plain(
                "The log file has been sent to your DMs.", success=True
            )
            await interaction.followup.send(view=sent, ephemeral=True)
        except Exception as e:
            failed = plain(f"Failed to send log file: {e!s}", error=True)
            await interaction.followup.send(view=failed, ephemeral=True)

    async def all_logs(self, interaction: Interaction) -> None:
        """
        Display all available log files.

        Creates a view with buttons for all available log files,
        showing them in a numbered list format.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        await interaction.response.defer()

        logs_view = LogsView(self.bot)
        await logs_view.populate_buttons()

        if not logs_view.children:
            empty = notice("No Logs Available", "No log files were found.")
            await interaction.followup.send(view=empty, ephemeral=True)
            return

        await interaction.followup.send(view=logs_view, ephemeral=True)

    async def load_cog(self, interaction: Interaction) -> None:
        """
        Load individual cog.

        Presents a dropdown menu of unloaded cogs for the user to select
        and load. Shows a message if no cogs are available to load.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        unloaded_cogs = self.cog_manager.get_unloaded_cogs()

        if not unloaded_cogs:
            empty = notice(
                "No Cogs to Load",
                "All cogs are currently loaded. There are no cogs to load.",
            )
            await interaction.response.send_message(view=empty, ephemeral=True)
            return

        view = CogDropdownView(self.bot, interaction, "load", self)
        await interaction.response.send_message(view=view, ephemeral=True)

    async def unload_cog(self, interaction: Interaction) -> None:
        """
        Unload individual cog.

        Presents a dropdown menu of loaded cogs for the user to select
        and unload. Shows a message if no cogs are available to unload.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        loaded_cogs = self.cog_manager.get_loaded_cogs()

        if not loaded_cogs:
            empty = notice(
                "No Cogs to Unload",
                "No cogs are currently loaded. There are no cogs to unload.",
            )
            await interaction.response.send_message(view=empty, ephemeral=True)
            return

        view = CogDropdownView(self.bot, interaction, "unload", self)
        await interaction.response.send_message(view=view, ephemeral=True)

    async def reload_cog(self, interaction: Interaction) -> None:
        """
        Reload individual cog.

        Presents a dropdown menu of loaded cogs for the user to select
        and reload. Shows a message if no cogs are available to reload.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        loaded_cogs = self.cog_manager.get_loaded_cogs()

        if not loaded_cogs:
            empty = notice(
                "All Cogs Unloaded",
                "Can't reload any cogs as all cogs are currently unloaded.",
            )
            await interaction.response.send_message(view=empty, ephemeral=True)
            return

        view = CogDropdownView(self.bot, interaction, "reload")
        await interaction.response.send_message(view=view, ephemeral=True)

    async def _perform_bulk_operation(
        self, interaction: Interaction, operation: str
    ) -> None:
        """
        Perform bulk cog operations.

        Executes bulk load, unload, or reload operations on all cogs,
        sends notifications, and updates the control panel display.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        operation : str
            The operation to perform ('load', 'unload', or 'reload')
        """
        progress = notice(
            f"{operation.capitalize()}ing Cogs...",
            f"Please wait while all cogs are {operation}ed.",
        )
        await interaction.response.send_message(view=progress, ephemeral=True)

        await self.notification_manager.send_bulk_notification(
            interaction, operation.capitalize()
        )

        success, message, _ = await self.cog_manager.bulk_operation(operation)

        title = f"Bulk {operation.capitalize()} {'Complete' if success else 'Failed'}"
        result = notice(title, message, error=not success)
        await interaction.edit_original_response(view=result)

        if success:
            await self.refresh()

    async def load_all_cogs(self, interaction: Interaction) -> None:
        """
        Load all available cogs.

        Performs a bulk load operation on all unloaded cogs.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        await self._perform_bulk_operation(interaction, "load")

    async def unload_all_cogs(self, interaction: Interaction) -> None:
        """
        Unload all loaded cogs.

        Performs a bulk unload operation on all currently loaded cogs.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        await self._perform_bulk_operation(interaction, "unload")

    async def reload_all_cogs(self, interaction: Interaction) -> None:
        """
        Reload all loaded cogs.

        Performs a bulk reload operation on all currently loaded cogs.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        await self._perform_bulk_operation(interaction, "reload")

    async def restart_bot(self, interaction: Interaction) -> None:
        """
        Initiate bot restart with confirmation.

        Disables the control panel and presents a confirmation dialog
        for restarting the bot with appropriate warnings.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        self.disable_all_items()
        if self.message:
            await self.message.edit(view=self)

        view = RestartConfirmationView(self.bot, interaction)
        await interaction.response.send_message(view=view, ephemeral=True)

    async def shutdown_bot(self, interaction: Interaction) -> None:
        """
        Initiate bot shutdown with confirmation.

        Disables the control panel and presents a confirmation dialog
        for shutting down the bot with appropriate warnings.

        Parameters
        ----------
        interaction : Interaction
            The Discord interaction from the button click
        """
        self.disable_all_items()
        if self.message:
            await self.message.edit(view=self)

        view = ShutdownConfirmationView(self.bot, interaction)
        await interaction.response.send_message(view=view, ephemeral=True)
