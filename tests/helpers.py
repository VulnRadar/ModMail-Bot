"""Run the two cogs against stand-in Discord objects."""

from datetime import UTC, datetime
from typing import Any, final
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.components import (
    _component_factory,  # pyright: ignore[reportPrivateUsage]
)

import cogs.commands.modmail as commands_module
import cogs.workers.modmail_handler as handler_module
from core.cooldown import CoolDown
from tests.conftest import BOT_ID, USER_ID, member

STAFF_ID = 7


@final
class World:
    """One channel, its server, and both ModMail cogs."""

    def __init__(
        self, channel: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Wire the cogs to the channel and silence the outside world."""
        self.channel = channel
        self.relay = AsyncMock()
        self.ticket_view = MagicMock()
        self.ticket_view.return_value.wait = AsyncMock()
        self.blacklisted = AsyncMock(return_value=False)
        monkeypatch.setattr(
            handler_module, "is_blacklisted_message", self.blacklisted
        )
        # The same check for presses and commands.
        self.blocked = AsyncMock(return_value=False)
        monkeypatch.setattr("core.close.is_blacklisted", self.blocked)
        monkeypatch.setattr(handler_module, "send_relayed", self.relay)
        # Bot messages an edit may be mirrored to.
        self.copies: list[MagicMock] = []
        monkeypatch.setattr(
            handler_module, "TicketOptionsView", self.ticket_view
        )
        monkeypatch.setattr(
            CoolDown, "check", MagicMock(return_value=(True, None))
        )
        monkeypatch.setattr(CoolDown, "add", MagicMock())
        monkeypatch.setattr("core.close.CLOSE_DELAY_SECONDS", 0)
        self.user = MagicMock()
        self.user.name = "user"
        self.user.send = AsyncMock()
        bot = MagicMock()
        bot.user.id = BOT_ID
        bot.get_guild.return_value = channel.guild
        bot.get_user.return_value = self.user
        self.bot = bot
        self.commands = commands_module.ModMailCommands(bot)
        self.handler = handler_module.ModMailHandler(bot)

    def interaction(self, who: MagicMock | None = None) -> MagicMock:
        """Build a ModMail command, run by an administrator unless told."""
        item = MagicMock(spec=discord.Interaction)
        item.channel = self.channel
        item.user = who or member(STAFF_ID, admin=True)
        item.client = self.bot
        item.response = MagicMock()
        item.response.defer = AsyncMock()
        item.response.send_message = AsyncMock()
        item.response.send_modal = AsyncMock()
        item.followup = MagicMock()
        item.followup.send = AsyncMock()
        item.original_response = AsyncMock()
        return item

    async def close(self, interaction: MagicMock | None = None) -> None:
        """Run /modmail close."""
        # discord.py types the callback as bound and unbound at once.
        used = interaction or self.interaction()
        await self.commands.modmail_close.callback(
            self.commands,
            used,  # pyright: ignore[reportCallIssue]
        )

    def staff_message(self) -> MagicMock:
        """Build a message a staff member wrote in the channel."""
        message = MagicMock(spec=discord.Message)
        message.author = member(STAFF_ID)
        message.author.send = AsyncMock()
        message.channel = self.channel
        message.guild = self.channel.guild
        message.add_reaction = AsyncMock()
        return message

    @staticmethod
    def direct_message() -> MagicMock:
        """Build a DM from the ticket's user."""
        message = MagicMock(spec=discord.Message)
        message.author = member(USER_ID)
        message.author.send = AsyncMock()
        message.channel = MagicMock(spec=discord.DMChannel)
        message.channel.send = AsyncMock()
        message.add_reaction = AsyncMock()
        return message


def history_message(
    content: str = "",
    *,
    author_id: int = STAFF_ID,
    kind: discord.MessageType = discord.MessageType.default,
    attachments: list[str] | None = None,
    embeds: list[discord.Embed] | None = None,
) -> MagicMock:
    """Build a message found in a ticket's history."""
    message = MagicMock(spec=discord.Message)
    message.type = kind
    message.author = member(author_id)
    message.content = content
    message.embeds = embeds or []
    message.components = []
    message.created_at = datetime.now(UTC)
    message.attachments = [attachment(name) for name in attachments or []]
    return message


def attachment(name: str) -> MagicMock:
    """Build an attached file whose type follows from its name."""
    item = MagicMock(spec=discord.Attachment)
    item.filename = name
    item.url = f"https://cdn.example/{name}"
    kinds = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
        "svg": "image/svg+xml",
        "bmp": "image/bmp",
        "mp4": "video/mp4",
    }
    item.content_type = kinds.get(name.rsplit(".", 1)[-1])
    item.is_spoiler.return_value = name.startswith("SPOILER_")
    return item


def relayed_message(
    text: str, *, image: str | None = None, file: str | None = None
) -> MagicMock:
    """Build the embed the bot posts for something a user sent."""
    embed = discord.Embed()
    embed.set_author(name="the-user")
    embed.add_field(name="Message", value=text)
    if image:
        embed.set_image(url=image)
    if file:
        embed.add_field(name="Download File", value=file, inline=False)
    return history_message(author_id=BOT_ID, embeds=[embed])


def received(
    view: discord.ui.LayoutView, *, author_id: int = BOT_ID
) -> MagicMock:
    """Build the message Discord would return for a layout the bot sent."""
    data = view.to_components()
    used = {item.id for item in view.walk_children() if item.id}
    free = (number for number in range(1, 1000) if number not in used)

    def number(component: dict[str, Any]) -> None:
        # Discord numbers every component that was sent without an ID.
        if not component.get("id"):
            component["id"] = next(free)
        for child in component.get("components", []):
            number(child)
        if "accessory" in component:
            number(component["accessory"])

    for component in data:
        number(component)
    message = history_message(author_id=author_id)
    message.components = [_component_factory(part) for part in data]  # pyright: ignore[reportArgumentType]
    return message


def within_limits(view: discord.ui.LayoutView) -> None:
    """Check a layout against what Discord accepts in one message."""
    assert view.has_components_v2()
    assert view.to_components()
    items = list(view.walk_children())
    assert len(items) <= 40
    assert view.content_length() <= 4000
    for item in items:
        if isinstance(item, discord.ui.TextDisplay):
            assert item.content
    ids = [item.id for item in items if item.id]
    assert len(ids) == len(set(ids))


def button(
    view: discord.ui.view.BaseView, label: str
) -> discord.ui.Button[discord.ui.LayoutView]:
    """Find a button of a layout by its label."""
    return next(
        item
        for item in view.walk_children()
        if isinstance(item, discord.ui.Button) and item.label == label
    )


def refused() -> discord.HTTPException:
    """Build the error Discord answers a message it will not take with."""
    return discord.HTTPException(
        MagicMock(status=400, reason="Bad Request"),
        {"code": 50035, "message": "Invalid Form Body"},
    )


def forbidden() -> discord.Forbidden:
    """Build the error Discord answers a message to closed DMs with."""
    return discord.Forbidden(
        MagicMock(status=403, reason="Forbidden"),
        {"code": 50007, "message": "Cannot send messages to this user"},
    )
