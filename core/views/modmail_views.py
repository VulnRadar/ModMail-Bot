"""The screens a ticket is opened, annotated and closed with."""

import contextlib
import logging
from datetime import datetime
from typing import TYPE_CHECKING, final, override

import discord

from backend.tickets_db import get_next_ticket_id
from core.close import allowed_ticket, close_ticket, undelivered_notice
from core.config import (
    MODMAIL_CATEGORY_NAME,
    MODMAIL_DASHBOARD_URL,
    MODMAIL_SERVER_ID,
    MODMAIL_STAFF_PING,
)
from core.cooldown import CoolDown
from core.emojis import GREEN_CHECK
from core.tickets import delivery_lock, find_ticket_channel, is_closing
from core.ui.layouts import box, heading, notice, profile
from core.ui.relay import (
    PartialDeliveryError,
    note_layouts,
    refused_notice,
    send_relayed,
)
from core.ui.views import BaseLayout, answer_and_report

if TYPE_CHECKING:
    from collections.abc import Mapping

_logger: logging.Logger = logging.getLogger(__name__)

# Fixed, so that the button on old ticket headers works after a restart.
CLOSE_BUTTON_ID = "modmail:close_ticket"
# Discord allows this many channels in a category.
_CATEGORY_LIMIT = 50
# Room for the roles in a header, well inside what a message can hold.
_ROLES_LIMIT = 1000

_TICKET_TYPES: tuple[tuple[str, str, str, str], ...] = (
    (
        "general_inquiries",
        "General Inquiries",
        "Ask general questions",
        "❓",
    ),
    ("technical_support", "Technical Support", "Get technical support", "🛠️"),
    ("project_discussion", "Project Discussion", "Discuss a project", "📞"),
    ("other_inquiries", "Other inquiries", "Other inquiries", "📬"),
)


async def _category_with_room(guild: discord.Guild) -> discord.CategoryChannel:
    """Find a ticket category with room, or add one with the same access."""
    categories = [
        category
        for category in guild.categories
        if category.name == MODMAIL_CATEGORY_NAME
    ]
    for category in categories:
        if len(category.channels) < _CATEGORY_LIMIT:
            return category
    overwrites: Mapping[
        discord.Role | discord.Member | discord.Object,
        discord.PermissionOverwrite,
    ]
    if categories:
        overwrites = categories[-1].overwrites
    else:
        hidden = discord.PermissionOverwrite(read_messages=False)
        overwrites = {
            guild.default_role: hidden,
            guild.me: discord.PermissionOverwrite(read_messages=True),
        }
    return await guild.create_category(
        name=MODMAIL_CATEGORY_NAME, overwrites=overwrites
    )


def _member(bot: discord.Client, user_id: int) -> discord.Member | None:
    guild = bot.get_guild(MODMAIL_SERVER_ID)
    return guild.get_member(user_id) if guild else None


class _TypeRow(discord.ui.ActionRow["TicketOptionsView"]):
    @discord.ui.select(
        placeholder="Choose the type of ModMail ticket...",
        options=[
            discord.SelectOption(
                value=value, label=label, description=text, emoji=emoji
            )
            for value, label, text, emoji in _TICKET_TYPES
        ],
    )
    async def choose(
        self,
        interaction: discord.Interaction,
        select: discord.ui.Select["TicketOptionsView"],
    ) -> None:
        """Ask the user to confirm the chosen type, then open the ticket."""
        if self.view is not None:
            ticket_type = select.values[0].replace("_", " ").title()
            await self.view.chosen(interaction, ticket_type)


class TicketOptionsView(BaseLayout):
    """
    The first answer to a direct message: pick a type of ticket.

    Parameters
    ----------
    bot : discord.Client
        The bot.
    initial_message : discord.Message
        The direct message, which becomes the first message of the ticket.
    """

    def __init__(
        self, bot: discord.Client, initial_message: discord.Message
    ) -> None:
        super().__init__(timeout=120)
        self.bot: discord.Client = bot
        self.initial_message: discord.Message = initial_message
        text = heading(
            "ModMail Ticket", "Please choose the type of ModMail ticket"
        )
        self.add_item(box(discord.ui.TextDisplay(text), _TypeRow()))

    async def chosen(
        self, interaction: discord.Interaction, ticket_type: str
    ) -> None:
        """
        Handle the choice of a ticket type.

        Parameters
        ----------
        interaction : discord.Interaction
            The use of the menu.
        ticket_type : str
            The name of the chosen type.
        """
        await interaction.response.defer()
        if self.is_finished():
            return  # a type was chosen already
        self.stop()
        self.disable_all_items()
        if self.message is not None:
            # The menu has stopped, so the confirmation must follow anyway
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)

        confirm = ConfirmDeny(self.bot, interaction.user, ticket_type)
        confirm.message = await interaction.followup.send(
            view=confirm, wait=True
        )
        await confirm.wait()
        if confirm.value is None:
            return

        CoolDown.reset(
            user=interaction.user.id,
            command="modmail",
            interaction=interaction,
        )
        if confirm.value == "confirm":
            # One at a time for a user, so two presses open one ticket.
            async with delivery_lock(interaction.user.id):
                await self._open_ticket(interaction.user, ticket_type)

    async def _open_ticket(
        self, user: discord.User | discord.Member, ticket_type: str
    ) -> None:
        guild = self.bot.get_guild(MODMAIL_SERVER_ID)
        member = _member(self.bot, user.id)
        if guild is None or member is None:
            return  # the answer to the confirmation said why

        header: discord.ui.LayoutView | None = None
        channel = find_ticket_channel(guild, user.id)
        if channel is None:
            ticket_id = await get_next_ticket_id()
            try:
                category = await _category_with_room(guild)
                channel = await category.create_text_channel(
                    name=f"{user.name}-{ticket_id}", topic=str(user.id)
                )
            except discord.HTTPException:
                _logger.exception("Could not open a ticket for %s", user.id)
                await self.initial_message.channel.send(
                    view=notice(
                        "No Ticket Opened",
                        (
                            "A ticket could not be opened right now. Please "
                            "send your message again in a little while."
                        ),
                        error=True,
                    )
                )
                return
            header = ticket_header(ticket_id, user, member, ticket_type)
        elif is_closing(channel.id):
            await self.initial_message.channel.send(view=undelivered_notice())
            return

        # Closing waits for this, so the first message makes the transcript
        async with delivery_lock(channel.id):
            if header is not None:
                try:
                    await channel.send(
                        view=header,
                        allowed_mentions=discord.AllowedMentions(
                            everyone=False,
                            users=False,
                            replied_user=False,
                            roles=[discord.Object(MODMAIL_STAFF_PING)],
                        ),
                    )
                except discord.HTTPException as error:
                    _logger.exception(
                        "Discord refused the ticket header of %s", user.id
                    )
                    # Without it nobody is pinged: start over next time,
                    # unless a message has reached the channel meanwhile.
                    with contextlib.suppress(discord.HTTPException):
                        if not [m async for m in channel.history(limit=1)]:
                            await channel.delete()
                    await self.initial_message.channel.send(
                        view=refused_notice(error)
                    )
                    return
            try:
                await send_relayed(channel, self.initial_message)
            except (discord.HTTPException, PartialDeliveryError) as error:
                _logger.exception("Discord refused a message from %s", user.id)
                await self.initial_message.channel.send(
                    view=refused_notice(error)
                )
                return
        await self.initial_message.add_reaction(GREEN_CHECK)


class _ConfirmRow(discord.ui.ActionRow["ConfirmDeny"]):
    @discord.ui.button(
        label="Confirm", emoji="✅", style=discord.ButtonStyle.blurple
    )
    async def confirm(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button["ConfirmDeny"],
    ) -> None:
        """Take the confirmation."""
        if self.view is not None:
            await self.view.answer(interaction, "confirm")

    @discord.ui.button(
        label="Cancel", emoji="🚫", style=discord.ButtonStyle.blurple
    )
    async def deny(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button["ConfirmDeny"],
    ) -> None:
        """Take the cancellation."""
        if self.view is not None:
            await self.view.answer(interaction, "deny")


class ConfirmDeny(BaseLayout):
    """
    Confirm or cancel the request for a ticket.

    Parameters
    ----------
    bot : discord.Client
        The bot.
    user : discord.User or discord.Member
        Who is asking.
    ticket_type : str
        The name of the chosen type.

    Attributes
    ----------
    value : str or None
        "confirm" or "deny" once a button is pressed.
    """

    def __init__(
        self,
        bot: discord.Client,
        user: discord.User | discord.Member,
        ticket_type: str,
    ) -> None:
        super().__init__(timeout=120)
        self.bot: discord.Client = bot
        self.value: str | None = None
        text = heading(
            "Confirmation",
            (
                f"You have selected **{ticket_type}** as the type of ModMail "
                "ticket.\n\n"
                "This system is for contacting Administrators and Helpers "
                "regarding anything related to VulnRadar services, products, "
                "or inquiries.\n\n"
                "Press one of the buttons on this message: ✅ to contact "
                "Admin, 🚫 to cancel.\n\n"
                "Any member can be blacklisted from this command at any time "
                "for abusing this system!"
            ),
        )
        author = profile(
            f"**{discord.utils.escape_markdown(user.name)}**",
            user.display_avatar.url,
        )
        self.add_item(box(author, discord.ui.TextDisplay(text), _ConfirmRow()))

    async def answer(
        self, interaction: discord.Interaction, value: str
    ) -> None:
        """
        Reply to a press and stop listening.

        Parameters
        ----------
        interaction : discord.Interaction
            The press.
        value : str
            "confirm" or "deny".
        """
        await interaction.response.defer()
        if self.is_finished() or self.value is not None:
            return  # the first press counts
        self.value = value
        if value == "deny":
            reply = notice(
                "Request Canceled",
                (
                    "You have canceled your request.\n\nIf you want to "
                    "continue with your report, please redo what you just "
                    "did but click Confirm!"
                ),
                error=True,
            )
        elif _member(self.bot, interaction.user.id) is None:
            reply = notice(
                "No Ticket Opened",
                (
                    "You are not a member of the server where tickets are "
                    "handled, so no ticket was opened. Join the server, "
                    "then send your message again."
                ),
                error=True,
            )
        else:
            reply = notice(
                "Request Confirmed",
                (
                    "You have confirmed your request.\n\nAdmin will "
                    "respond to your request as soon as they can!"
                ),
            )
        try:
            await interaction.followup.send(view=reply)
        finally:
            self.stop()  # opens the ticket, so after the reply
        self.disable_all_items()
        if interaction.message:
            await interaction.message.edit(view=self)


def _times(moment: datetime) -> str:
    return (
        f"{discord.utils.format_dt(moment, style='R')} / "
        f"{discord.utils.format_dt(moment, style='f')}"
    )


def _role_list(member: discord.Member) -> str:
    """Mention the roles, highest first, as many as there is room for."""
    roles = [
        role.mention
        for role in reversed(member.roles)
        if role.name != "@everyone"
    ]
    length = 0
    for shown, mention in enumerate(roles):
        length += len(mention) + 1
        if length > _ROLES_LIMIT:
            left = len(roles) - shown
            return f"{' '.join(roles[:shown])} and {left} more"
    return " ".join(roles)


def ticket_header(
    ticket_id: str,
    user: discord.User | discord.Member,
    member: discord.Member,
    ticket_type: str,
) -> discord.ui.LayoutView:
    """
    Build the first message of a ticket channel.

    It mentions the staff role and the user. Which of the two is pinged is
    decided by the allowed mentions it is sent with.

    Parameters
    ----------
    ticket_id : str
        The ticket number.
    user : discord.User or discord.Member
        Who opened the ticket.
    member : discord.Member
        The same person in the ModMail server.
    ticket_type : str
        The name of the chosen type.

    Returns
    -------
    discord.ui.LayoutView
        The header, with the button that closes the ticket.
    """
    name = discord.utils.escape_markdown(user.name)
    summary = (
        f"**Ticket #{ticket_id}**\n**User:** {name}\n\n"
        f"View tickets on the dashboard: {MODMAIL_DASHBOARD_URL}\n"
        "`/modmail note` writes a private note the user cannot see."
    )
    joined = member.joined_at or member.created_at
    details = (
        "**User Information**\n"
        f"**Account Created:** {_times(member.created_at)}\n"
        f"**Joined Server:** {_times(joined)}\n"
        f"**Roles:** {_role_list(member)}\n\n"
        f"**Ticket Type**\n**{ticket_type}**"
    )
    ping = f"<@&{MODMAIL_STAFF_PING}>, New ModMail created by {user.mention}"
    view = BaseLayout(timeout=None)
    view.add_item(discord.ui.TextDisplay(ping))
    view.add_item(
        box(
            profile(
                heading("Basic Information", summary), user.display_avatar.url
            ),
            discord.ui.TextDisplay(details),
            _CloseRow(),
        )
    )
    return view


@final
class NoteModal(discord.ui.Modal, title="Staff note"):
    """The form a private staff note is written in."""

    # What a refusal calls this.
    ACTION = "write staff notes"

    def __init__(self) -> None:
        super().__init__()
        self.text: discord.ui.TextInput[NoteModal] = discord.ui.TextInput(
            style=discord.TextStyle.paragraph, max_length=3000
        )
        self.add_item(discord.ui.Label(text="Note", component=self.text))

    @override
    async def on_submit(self, interaction: discord.Interaction) -> None:
        """
        Post the note in the ticket channel, if the writer still may.

        It is sent to the channel only, and stored nowhere else.

        Parameters
        ----------
        interaction : discord.Interaction
            The submitted form.
        """
        channel = await allowed_ticket(interaction, self.ACTION)
        if channel is None:
            return
        if not self.text.value.strip():
            await interaction.response.send_message(
                view=notice("Error", "The note is empty."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        for card in note_layouts(interaction.user.name, self.text.value):
            await channel.send(
                view=card, allowed_mentions=discord.AllowedMentions.none()
            )
        await interaction.followup.send(
            view=notice("Note Added", "The user cannot see it."),
            ephemeral=True,
        )

    @override
    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        """
        Apologise to the writer and report the error.

        Parameters
        ----------
        interaction : discord.Interaction
            The submitted form.
        error : Exception
            What was raised.
        """
        await answer_and_report(
            interaction, error, "modal", "\nError in the staff note form\n"
        )


class _CloseRow(discord.ui.ActionRow[discord.ui.LayoutView]):
    @discord.ui.button(
        label="Close ticket",
        style=discord.ButtonStyle.danger,
        custom_id=CLOSE_BUTTON_ID,
    )
    async def ask(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[discord.ui.LayoutView],
    ) -> None:
        """Ask somebody who may close the ticket to confirm, in private."""
        if await allowed_ticket(interaction) is None:
            return
        confirm = ConfirmClose()
        await interaction.response.send_message(view=confirm, ephemeral=True)
        confirm.message = await interaction.original_response()


class CloseTicketView(BaseLayout):
    """
    The button of every ticket header, for the bot to listen to.

    Registering it makes the buttons of headers sent before a restart work.
    """

    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.add_item(_CloseRow())


class _ConfirmCloseRow(discord.ui.ActionRow["ConfirmClose"]):
    @discord.ui.button(label="Confirm close", style=discord.ButtonStyle.danger)
    async def confirm(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button["ConfirmClose"],
    ) -> None:
        """Close the ticket, if the presser still may."""
        if self.view is not None:
            # Nothing is left to disable once the channel is gone
            self.view.stop()
        await close_ticket(interaction.client, interaction)


class ConfirmClose(BaseLayout):
    """The private question asked before a ticket is closed."""

    def __init__(self) -> None:
        super().__init__(timeout=120)
        text = heading(
            "Close this ticket?",
            (
                "The transcript is saved, the user is told and this channel "
                "is deleted."
            ),
        )
        self.add_item(box(discord.ui.TextDisplay(text), _ConfirmCloseRow()))
