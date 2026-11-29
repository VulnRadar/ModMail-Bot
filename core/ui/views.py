"""The views the bot's buttons and menus are built on."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any, final, override

import discord
from discord.ui import Button, Item, LayoutView
from discord.ui.select import BaseSelect

from core.ui.layouts import notice, plain
from core.ui.reports import print_error, send_report

_logger: logging.Logger = logging.getLogger(__name__)

# Discord's error codes for a message that can no longer be edited.
_INVALID_WEBHOOK_TOKEN = 50027
_UNKNOWN_MESSAGE = 10008


async def answer_and_report(
    interaction: discord.Interaction,
    error: Exception,
    kind: str,
    context: str,
) -> None:
    """
    Apologise once for a failed button or form, then report it.

    Parameters
    ----------
    interaction : discord.Interaction
        The press or submission that failed.
    error : Exception
        What was raised.
    kind : str
        What failed, "view" or "modal".
    context : str
        Which controls failed, for the report.
    """
    print_error(f"Ignoring exception in {kind}:{context}", error)
    apology = (
        "An unexpected error has occurred. "
        "The developers have been notified of this."
    )
    view = notice("Sorry :(", apology, error=True)
    if interaction.response.is_done():
        await interaction.followup.send(view=view, ephemeral=True)
    else:
        _ = await interaction.response.send_message(view=view, ephemeral=True)
    await send_report(f"Error caused in a {kind}", interaction, error, context)


async def _show_disabled(
    view: LayoutView, message: discord.Message | None
) -> None:
    """Edit the message so that it shows the disabled controls."""
    if message is None:
        _logger.warning("%r has no message to disable.", view)
        return
    try:
        _ = await message.edit(view=view)
    except discord.NotFound:
        pass
    except discord.HTTPException as error:
        if error.code == _INVALID_WEBHOOK_TOKEN:
            _logger.error(  # noqa: TRY400 (expected, no traceback)
                "Invalid Webhook Token: Unable to edit the message."
            )
        elif error.code == _UNKNOWN_MESSAGE:
            _logger.error(  # noqa: TRY400 (expected, no traceback)
                "Unknown Message: The message was deleted."
            )
        else:
            raise


async def _report_item(
    interaction: discord.Interaction,
    error: Exception,
    view: object,
    item: object,
) -> None:
    """Apologise and report a failed button or menu."""
    context = f"\nError in view-\n{view}\n\nError in item-\n{item}\n"
    await answer_and_report(interaction, error, "view", context)


@final
class ActionButton(Button[LayoutView]):
    """
    A button that runs the function it is given.

    Parameters
    ----------
    press : callable
        What a press does.
    label : str, optional
        The text of the button.
    emoji : str, optional
        The picture of the button.
    style : discord.ButtonStyle, optional
        The color of the button.
    """

    def __init__(
        self,
        press: Callable[[discord.Interaction], Awaitable[object]],
        *,
        label: str | None = None,
        emoji: str | None = None,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
    ) -> None:
        super().__init__(label=label, emoji=emoji, style=style)
        self._press = press

    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        """
        Run the function.

        Parameters
        ----------
        interaction : discord.Interaction
            The press.
        """
        _ = await self._press(interaction)


class BaseLayout(LayoutView):
    """
    A view with an optional owner, which disables itself when it times out.

    Set `message` to the message holding the view, so that its controls can
    be disabled.

    Parameters
    ----------
    author : int, optional
        The only user who may use the view. Anyone may when it is not set.
    timeout : float, optional
        Seconds without a press before the view stops listening.
    disable_on_timeout : bool, optional
        Whether the controls are disabled at the timeout.
    """

    def __init__(
        self,
        author: int | None = None,
        timeout: float | None = 180.0,
        *,
        disable_on_timeout: bool = True,
    ) -> None:
        super().__init__(timeout=timeout)
        self.message: discord.Message | None = None
        self._author: int | None = author
        self._disable_on_timeout: bool = disable_on_timeout

    def disable_all_items(self) -> None:
        """Disable every button and menu, however deeply they are nested."""
        for item in self.walk_children():
            if isinstance(item, (Button, BaseSelect)):
                item.disabled = True

    @override
    async def on_timeout(self) -> None:
        """Disable the controls on the message, then stop listening."""
        if self._disable_on_timeout:
            self.disable_all_items()
            await _show_disabled(self, self.message)
        self.stop()

    @override
    async def interaction_check(
        self, interaction: discord.Interaction
    ) -> bool:
        """
        Let the author through, or anyone when there is no author.

        Parameters
        ----------
        interaction : discord.Interaction
            The press.

        Returns
        -------
        bool
            Whether the press counts.
        """
        if self._author is None or interaction.user.id == self._author:
            return True
        _ = await interaction.response.send_message(
            view=plain("This interaction is not for you!", error=True),
            ephemeral=True,
        )
        return False

    @override
    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: Item[Any],  # pyright: ignore[reportExplicitAny]  # discord.py's type
    ) -> None:
        """
        Apologise to the user and report the error.

        Parameters
        ----------
        interaction : discord.Interaction
            The press that failed.
        error : Exception
            What was raised.
        item : discord.ui.Item
            The button or menu that was used.
        """
        await _report_item(interaction, error, item.view or self, item)
