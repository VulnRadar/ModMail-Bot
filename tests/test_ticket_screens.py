"""Opening a ticket: the screens, the header and the notices."""

import asyncio
import contextlib
from datetime import UTC, datetime
from typing import final
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import core.views.modmail_views as views_module
from core import Bot
from core.config import (
    ERROR_COLOR,
    FOOTER_TEXT,
    MAIN_COLOR,
    MODMAIL_CATEGORY_NAME,
    MODMAIL_DASHBOARD_URL,
    MODMAIL_STAFF_PING,
)
from core.cooldown import CoolDown
from core.tickets import closing
from core.ui.relay import send_relayed
from core.views.modmail_views import (
    CLOSE_BUTTON_ID,
    ConfirmDeny,
    TicketOptionsView,
    ticket_header,
)
from tests.conftest import (
    USER_ID,
    member,
    said,
    text_of,
    ticket_channel,
)
from tests.helpers import (
    World,
    button,
    forbidden,
    history_message,
    refused,
    within_limits,
)
from tests.ui_helpers import interaction

TYPES = {
    "General Inquiries": "general_inquiries",
    "Technical Support": "technical_support",
    "Project Discussion": "project_discussion",
    "Other inquiries": "other_inquiries",
}


def _person(roles: int = 2) -> MagicMock:
    person = member(USER_ID)
    person.name = "the_user"
    person.mention = f"<@{USER_ID}>"
    person.created_at = datetime(2020, 1, 1, tzinfo=UTC)
    person.joined_at = datetime(2021, 1, 1, tzinfo=UTC)
    person.display_avatar.url = "https://cdn.example/avatar.png"
    person.roles = [MagicMock(spec=discord.Role) for _ in range(roles + 1)]
    for index, role in enumerate(person.roles):
        role.name = f"role{index}" if index else "@everyone"
        role.mention = f"<@&{100000000000000000 + index}>"
    return person


def _select(
    view: discord.ui.LayoutView,
) -> discord.ui.Select[TicketOptionsView]:
    return next(
        item
        for item in view.walk_children()
        if isinstance(item, discord.ui.Select)
    )


def _initial() -> MagicMock:
    message = MagicMock(spec=discord.Message)
    message.channel = MagicMock(spec=discord.DMChannel)
    message.channel.send = AsyncMock()
    message.add_reaction = AsyncMock()
    return message


@final
class _Flow:
    """A user choosing a ticket type and then pressing a button."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        press: str,
        *,
        is_member: bool = True,
        existing: bool = False,
    ) -> None:
        self.person = _person()
        self.channel = ticket_channel()
        guild = self.channel.guild
        guild.get_member.side_effect = lambda _: (
            self.person if is_member else None
        )
        category = MagicMock(spec=discord.CategoryChannel)
        category.name = MODMAIL_CATEGORY_NAME
        category.text_channels = [self.channel] if existing else []
        category.create_text_channel = AsyncMock(return_value=self.channel)
        guild.categories = [category]
        guild.text_channels = [self.channel] if existing else []
        self.category = category
        self.bot = MagicMock()
        self.bot.get_guild.return_value = guild
        self.relay = AsyncMock()
        monkeypatch.setattr(views_module, "send_relayed", self.relay)
        monkeypatch.setattr(
            views_module, "get_next_ticket_id", AsyncMock(return_value="0007")
        )
        monkeypatch.setattr(CoolDown, "reset", MagicMock())
        self.initial = _initial()
        self.answer = interaction(USER_ID)
        self.answer.message = MagicMock()
        self.answer.message.edit = AsyncMock()
        self.chosen = interaction(USER_ID)
        self.chosen.user.name = "the_user"
        self.chosen.user.mention = f"<@{USER_ID}>"
        self.chosen.user.display_avatar.url = "https://cdn.example/u.png"
        self.press = press
        self.confirm: ConfirmDeny | None = None
        self.shown = ""
        self.start = TicketOptionsView(self.bot, self.initial)
        self.chosen.followup.send.side_effect = self._shown

    async def _shown(self, *, view: ConfirmDeny, **_: object) -> MagicMock:
        self.confirm = view
        within_limits(view)
        self.shown = text_of(view)
        await button(view, self.press).callback(self.answer)
        return MagicMock()

    async def run(self) -> None:
        self.start.message = MagicMock()
        self.start.message.edit = AsyncMock()
        select = _select(self.start)
        select._values = ["technical_support"]  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        await select.callback(self.chosen)


async def test_the_start_screen_offers_the_four_types() -> None:
    view = TicketOptionsView(MagicMock(), _initial())

    within_limits(view)
    assert view.timeout == 120
    assert "ModMail Ticket" in text_of(view)
    assert "Please choose the type of ModMail ticket" in text_of(view)
    assert FOOTER_TEXT in text_of(view)
    select = _select(view)
    assert select.placeholder == "Choose the type of ModMail ticket..."
    assert {o.label: o.value for o in select.options} == TYPES


async def test_the_start_screen_is_disabled_at_the_timeout() -> None:
    view = TicketOptionsView(MagicMock(), _initial())
    view.message = MagicMock()
    view.message.edit = AsyncMock()

    await view.on_timeout()

    assert _select(view).disabled
    view.message.edit.assert_awaited_once_with(view=view)


async def test_a_dm_opens_the_start_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(ticket_channel(), monkeypatch)
    world.channel.guild.text_channels = []
    monkeypatch.setattr(
        "cogs.workers.modmail_handler.TicketOptionsView", TicketOptionsView
    )
    monkeypatch.setattr(TicketOptionsView, "wait", AsyncMock())
    message = world.direct_message()

    await world.handler.on_message(message)

    view = message.channel.send.await_args.kwargs["view"]
    assert isinstance(view, TicketOptionsView)
    assert view.message is message.channel.send.return_value
    CoolDown.add.assert_called_once()  # pyright: ignore[reportFunctionMemberAccess]


async def test_confirming_opens_a_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm")

    await flow.run()

    assert _select(flow.start).disabled
    assert flow.confirm is not None
    assert flow.confirm.timeout == 120
    for part in (
        "the\\_user",
        "Confirmation",
        "You have selected **Technical Support** as the type",
        "Press one of the buttons on this message",
        "can be blacklisted",
    ):
        assert part in flow.shown
    answer = flow.answer.followup.send.await_args.kwargs["view"]
    assert "Request Confirmed" in text_of(answer)
    assert "Admin will respond to your request" in text_of(answer)
    assert button(flow.confirm, "Confirm").disabled
    assert button(flow.confirm, "Cancel").disabled
    flow.answer.message.edit.assert_awaited_once_with(view=flow.confirm)
    flow.category.create_text_channel.assert_awaited_once_with(
        name="the_user-0007", topic=str(USER_ID)
    )
    sent = flow.channel.send.await_args.kwargs
    assert sent["allowed_mentions"].to_dict() == {
        "parse": [],
        "roles": [MODMAIL_STAFF_PING],
    }
    assert f"<@&{MODMAIL_STAFF_PING}>" in text_of(sent["view"])
    flow.relay.assert_awaited_once_with(flow.channel, flow.initial)
    flow.initial.add_reaction.assert_awaited_once_with("✅")
    CoolDown.reset.assert_called_once()  # pyright: ignore[reportFunctionMemberAccess]


async def test_two_confirmations_at_once_open_one_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm")

    async def create(**_: object) -> MagicMock:
        await asyncio.sleep(0)  # the other confirmation gets its turn
        flow.channel.guild.text_channels.append(flow.channel)
        return flow.channel

    flow.category.create_text_channel.side_effect = create
    # One stand-in plays both presses, so it may be answered twice.
    flow.chosen.response.defer = AsyncMock()
    flow.answer.response.defer = AsyncMock()

    async def from_another_message() -> None:
        flow.start = TicketOptionsView(flow.bot, _initial())
        await flow.run()

    await asyncio.gather(flow.run(), from_another_message())

    assert flow.category.create_text_channel.await_count == 1
    assert flow.relay.await_count == 2


async def test_choosing_twice_counts_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm")
    flow.chosen.response.defer = AsyncMock()

    await flow.run()
    await flow.run()

    assert flow.chosen.response.defer.await_count == 2
    flow.chosen.followup.send.assert_awaited_once()
    flow.relay.assert_awaited_once()


async def test_a_menu_that_cannot_be_disabled_does_not_end_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm")
    flow.start.message = MagicMock()
    flow.start.message.edit = AsyncMock(side_effect=refused())

    await flow.start.chosen(flow.chosen, "Technical Support")

    flow.relay.assert_awaited_once()


@pytest.mark.parametrize("fails", [False, True])
async def test_the_ticket_waits_for_the_answer_to_a_press(
    monkeypatch: pytest.MonkeyPatch, *, fails: bool
) -> None:
    flow = _Flow(monkeypatch, "Confirm")
    view = ConfirmDeny(flow.bot, flow.chosen.user, "Technical Support")
    waiting: list[bool] = []

    async def reply(**_: object) -> None:
        await asyncio.sleep(0)
        waiting.append(not view.is_finished())
        if fails:
            raise refused()

    flow.answer.followup.send.side_effect = reply

    with contextlib.suppress(discord.HTTPException):
        await view.answer(flow.answer, "confirm")

    assert waiting == [True]
    assert view.is_finished()
    assert view.value == "confirm"


async def test_the_first_press_on_the_confirmation_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm")
    await flow.run()
    assert flow.confirm is not None
    late = interaction(USER_ID)

    await button(flow.confirm, "Cancel").callback(late)

    assert flow.confirm.value == "confirm"
    late.response.defer.assert_awaited_once()
    assert late.followup.send.await_count == 0


async def test_cancelling_opens_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Cancel")

    await flow.run()

    answer = flow.answer.followup.send.await_args.kwargs["view"]
    assert "\N{CROSS MARK} Request Canceled" in text_of(answer)
    assert "redo what you just did but click Confirm!" in text_of(answer)
    assert answer.children[0].accent_colour == ERROR_COLOR
    assert flow.category.create_text_channel.await_count == 0
    assert flow.relay.await_count == 0
    CoolDown.reset.assert_called_once()  # pyright: ignore[reportFunctionMemberAccess]


async def test_someone_outside_the_server_is_told_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm", is_member=False)

    await flow.run()

    answer = text_of(flow.answer.followup.send.await_args.kwargs["view"])
    assert "not a member" in answer
    assert "no ticket was opened" in answer
    assert "Admin will respond" not in answer
    assert flow.category.create_text_channel.await_count == 0
    assert flow.initial.add_reaction.await_count == 0


async def test_nothing_is_added_to_a_closing_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm", existing=True)

    with closing(flow.channel.id):
        await flow.run()

    assert flow.relay.await_count == 0
    assert flow.initial.add_reaction.await_count == 0
    assert "not delivered" in said(flow.initial.channel.send)


def test_the_header_describes_the_user() -> None:
    person = _person()

    view = ticket_header("0007", person, person, "Technical Support")

    within_limits(view)
    text = text_of(view)
    for part in (
        f"<@&{MODMAIL_STAFF_PING}>, New ModMail created by <@{USER_ID}>",
        "Basic Information",
        "Ticket #0007",
        "the\\_user",
        "**Account Created:** <t:1577836800:R> / <t:1577836800:f>",
        "**Joined Server:** <t:1609459200:R> / <t:1609459200:f>",
        "**Roles:** <@&100000000000000002> <@&100000000000000001>\n",
        "Technical Support",
        MODMAIL_DASHBOARD_URL,
        FOOTER_TEXT,
    ):
        assert part in text + "\n"
    assert "100000000000000000>" not in text
    [thumbnail] = [
        item
        for item in view.walk_children()
        if isinstance(item, discord.ui.Thumbnail)
    ]
    assert thumbnail.media.url == "https://cdn.example/avatar.png"
    assert button(view, "Close ticket").custom_id == CLOSE_BUTTON_ID
    assert view.timeout is None
    box = view.children[-1]
    assert isinstance(box, discord.ui.Container)
    assert box.accent_colour == MAIN_COLOR


def test_a_member_with_many_roles_still_fits() -> None:
    person = _person(roles=249)

    view = ticket_header("0007", person, person, "Technical Support")

    within_limits(view)
    text = text_of(view)
    shown = text.count("<@&") - 1
    assert f"and {249 - shown} more" in text
    assert "100000000000000249>" in text


async def test_the_bot_pings_nobody_by_default() -> None:
    client = Bot(intents=discord.Intents.all())

    assert client.allowed_mentions is not None
    assert (
        client.allowed_mentions.to_dict()
        == discord.AllowedMentions.none().to_dict()
    )


async def test_a_blacklisted_user_is_told_in_a_direct_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(ticket_channel(), monkeypatch)
    world.blacklisted.return_value = True
    message = world.direct_message()

    await world.handler.on_message(message)

    view = message.author.send.await_args.kwargs["view"]
    within_limits(view)
    text = text_of(view)
    assert "\N{CROSS MARK} Sorry..." in text
    assert "You are blacklisted from using this bot." in text
    assert "Appeal" in text
    assert "More Information" in text
    assert world.relay.await_count == 0


async def test_the_blacklist_is_not_checked_outside_tickets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    channel = ticket_channel(category="General")
    world = World(channel, monkeypatch)
    world.blacklisted.return_value = True
    message = world.staff_message()

    await world.handler.on_message(message)

    assert world.blacklisted.await_count == 0
    assert message.author.send.await_count == 0


async def test_a_closed_dm_is_ignored_for_the_blacklist_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(ticket_channel(), monkeypatch)
    world.blacklisted.return_value = True
    message = world.direct_message()
    message.author.send.side_effect = forbidden()

    await world.handler.on_message(message)

    message.author.send.assert_awaited_once()
    assert world.relay.await_count == 0


async def test_staff_hear_that_a_reply_could_not_be_delivered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    world.relay.side_effect = forbidden()
    message = world.staff_message()

    await world.handler.on_message(message)

    assert "direct messages are closed" in said(channel.send)
    assert message.add_reaction.await_count == 0


async def test_staff_hear_that_the_user_has_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    channel = ticket_channel()
    channel.guild.get_member.side_effect = lambda _: None
    world = World(channel, monkeypatch)

    await world.handler.on_message(world.staff_message())

    assert "User Not Found" in said(channel.send)
    assert "may have left the server" in said(channel.send)


@pytest.mark.parametrize("closing_now", [False, True])
async def test_a_blacklisted_person_in_a_ticket_is_not_relayed(
    closing_now: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    world.blacklisted.return_value = True
    message = world.staff_message()

    if closing_now:
        with closing(channel.id):
            await world.handler.on_message(message)
    else:
        await world.handler.on_message(message)

    world.blacklisted.assert_awaited_once_with(message.author.id)
    assert world.relay.await_count == 0
    assert channel.send.await_count == 0
    assert message.author.send.await_count == 0
    assert message.add_reaction.await_count == 0


def _long(message: MagicMock) -> MagicMock:
    """Make a message that takes several cards."""
    message.content = "z" * 9000
    message.attachments = []
    message.author.display_avatar.url = "https://cdn.example/u.png"
    return message


@pytest.mark.parametrize("arrived", [0, 1])
async def test_a_user_hears_that_discord_refused_their_message(
    arrived: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    world.relay.side_effect = send_relayed
    channel.send.side_effect = [MagicMock()] * arrived + [refused()]
    message = _long(world.direct_message())

    await world.handler.on_message(message)

    text = said(message.channel.send)
    assert "not delivered" in text
    assert ("Only part of" in text) is bool(arrived)
    assert message.add_reaction.await_count == 0


@pytest.mark.parametrize("arrived", [0, 1])
async def test_a_refused_first_message_is_reported(
    arrived: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    flow = _Flow(monkeypatch, "Confirm", existing=True)
    flow.relay.side_effect = send_relayed
    flow.channel.send.side_effect = [MagicMock()] * arrived + [refused()]
    _long(flow.initial).author = _person()

    await flow.run()

    text = said(flow.initial.channel.send)
    assert "not delivered" in text
    assert ("Only part of" in text) is bool(arrived)
    assert flow.initial.add_reaction.await_count == 0


async def test_a_full_category_gets_a_sibling_with_the_same_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Discord allows 50 channels in a category: more would block every user.
    flow = _Flow(monkeypatch, "Confirm")
    flow.category.channels = [MagicMock()] * 50
    flow.category.overwrites = {"a role": "its access"}
    sibling = MagicMock(spec=discord.CategoryChannel)
    sibling.create_text_channel = AsyncMock(return_value=flow.channel)
    guild = flow.channel.guild
    guild.create_category = AsyncMock(return_value=sibling)

    await flow.run()

    guild.create_category.assert_awaited_once_with(
        name=MODMAIL_CATEGORY_NAME, overwrites=flow.category.overwrites
    )
    flow.category.create_text_channel.assert_not_awaited()
    sibling.create_text_channel.assert_awaited_once()
    assert flow.relay.await_count == 1


async def test_a_category_with_room_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _Flow(monkeypatch, "Confirm")
    flow.category.channels = [MagicMock()] * 49
    guild = flow.channel.guild
    guild.create_category = AsyncMock()

    await flow.run()

    flow.category.create_text_channel.assert_awaited_once()
    guild.create_category.assert_not_awaited()


@pytest.mark.parametrize("cause", [refused(), forbidden()])
async def test_a_ticket_that_cannot_be_opened_is_reported(
    cause: discord.HTTPException, monkeypatch: pytest.MonkeyPatch
) -> None:
    flow = _Flow(monkeypatch, "Confirm")
    flow.category.create_text_channel.side_effect = cause

    await flow.run()

    assert "could not be opened" in said(flow.initial.channel.send)
    assert flow.relay.await_count == 0
    assert flow.initial.add_reaction.await_count == 0


async def test_staff_hear_that_discord_refused_their_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    world.relay.side_effect = refused()
    person = member(USER_ID)
    channel.guild.get_member.side_effect = lambda _: person
    message = world.staff_message()

    await world.handler.on_message(message)

    text = said(channel.send)
    assert "Message Not Delivered" in text
    assert "was not sent to the user" in text
    assert message.add_reaction.await_count == 0


async def test_a_refused_header_leaves_no_silent_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A channel without its header pings nobody.
    flow = _Flow(monkeypatch, "Confirm")
    flow.channel.send.side_effect = refused()
    flow.channel.delete = AsyncMock()

    await flow.run()

    flow.channel.delete.assert_awaited_once()
    assert flow.relay.await_count == 0
    assert "not delivered" in said(flow.initial.channel.send)
    assert flow.initial.add_reaction.await_count == 0


async def test_a_new_ticket_that_got_a_message_is_not_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A second direct message can arrive before the header is refused.
    flow = _Flow(monkeypatch, "Confirm")
    flow.channel.send.side_effect = refused()
    flow.channel.delete = AsyncMock()
    flow.channel.history.items = [history_message("already here")]

    await flow.run()

    flow.channel.delete.assert_not_awaited()
    assert "not delivered" in said(flow.initial.channel.send)


async def test_staff_hear_that_only_part_of_a_reply_arrived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    world.relay.side_effect = send_relayed
    private = MagicMock()
    private.send = AsyncMock(side_effect=[MagicMock(), forbidden()])
    channel.guild.get_member(USER_ID).create_dm.return_value = private
    message = _long(world.staff_message())

    await world.handler.on_message(message)

    assert "Only part of" in said(channel.send)
    assert message.add_reaction.await_count == 0
