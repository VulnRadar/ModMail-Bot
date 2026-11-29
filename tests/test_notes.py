"""Staff notes stay in the ticket channel and never reach the user."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.config import ERROR_COLOR, MAIN_COLOR, MODMAIL_STAFF_PING, NOTE_COLOR
from core.tickets import closing
from core.ui.relay import NOTE_ID, mirror_edit, note_layouts, read_relayed
from core.views.modmail_views import NoteModal, ticket_header
from tests.conftest import (
    BOT_ID,
    Store,
    member,
    said,
    text_of,
    ticket_channel,
)
from tests.helpers import STAFF_ID, World, received, within_limits

AVATAR = "https://cdn.example/staff.png"
WRITTEN = "keep an eye on [this](https://x) @everyone"


def _staff(*, role: bool = False) -> MagicMock:
    roles = (MODMAIL_STAFF_PING,) if role else ()
    person = member(STAFF_ID, *roles, admin=not role)
    person.name = "mod_one"
    person.display_avatar.url = AVATAR
    return person


async def _command(world: World, interaction: MagicMock) -> None:
    await world.commands.modmail_note.callback(
        world.commands,
        interaction,  # pyright: ignore[reportCallIssue]
    )


async def _submit(
    monkeypatch: pytest.MonkeyPatch,
    interaction: MagicMock,
    text: str = WRITTEN,
) -> None:
    monkeypatch.setattr(
        discord.ui.TextInput, "value", property(lambda _: text)
    )
    await NoteModal().on_submit(interaction)


def _note_text(view: discord.ui.LayoutView) -> str:
    return next(
        item.content
        for item in view.walk_children()
        if isinstance(item, discord.ui.TextDisplay) and item.id == NOTE_ID
    )


@pytest.mark.parametrize("role", [False, True], ids=["admin", "staff-role"])
async def test_the_command_opens_a_form_for_staff(
    monkeypatch: pytest.MonkeyPatch, role: bool
) -> None:
    world = World(ticket_channel(), monkeypatch)
    used = world.interaction(_staff(role=role))

    await _command(world, used)

    (modal,) = used.response.send_modal.await_args.args
    assert isinstance(modal, NoteModal)
    assert modal.text.style is discord.TextStyle.paragraph
    assert modal.text.required
    assert modal.text.max_length == 3000
    assert modal.to_dict()["components"]
    assert used.response.send_message.await_count == 0
    assert world.channel.send.await_count == 0


@pytest.mark.parametrize("step", ["command", "submit"])
@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("elsewhere", "ticket channels"),
        ("other-server", "ticket channels"),
        ("not-staff", "Only ModMail staff can write staff notes"),
        ("blacklisted", "blacklisted"),
        ("closing", "already closing"),
    ],
)
async def test_refusals_are_private(
    monkeypatch: pytest.MonkeyPatch, step: str, case: str, reason: str
) -> None:
    channel = {
        "elsewhere": ticket_channel(category="General"),
        "other-server": ticket_channel(server=1),
    }.get(case) or ticket_channel()
    world = World(channel, monkeypatch)
    who = member(STAFF_ID) if case == "not-staff" else _staff()
    used = world.interaction(who)
    world.blocked.return_value = case == "blacklisted"

    async def run() -> None:
        if step == "command":
            await _command(world, used)
        else:
            await _submit(monkeypatch, used)

    if case == "closing":
        with closing(channel.id):
            await run()
    else:
        await run()

    assert reason in said(used.response.send_message)
    assert used.response.send_message.await_args.kwargs["ephemeral"] is True
    assert used.response.send_modal.await_count == 0
    assert used.response.defer.await_count == 0
    assert channel.send.await_count == 0


async def test_a_note_is_posted_in_the_channel_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(ticket_channel(), monkeypatch)
    used = world.interaction(_staff())

    await _submit(monkeypatch, used)

    world.channel.send.assert_awaited_once()
    sent = world.channel.send.await_args.kwargs
    card = sent["view"]
    within_limits(card)
    shown = text_of(card)
    assert "Staff note" in shown
    assert r"mod\_one" in shown
    assert "user cannot see this" in shown
    assert "removed when the ticket closes" in shown
    assert _note_text(card) == (
        "keep an eye on [this]\u200b(https://x) @everyone"
    )
    # A picture on every message would dwarf what was written.
    assert not any(
        isinstance(item, discord.ui.Thumbnail | discord.ui.Section)
        for item in card.walk_children()
    )
    assert card.children[0].accent_colour == NOTE_COLOR
    assert NOTE_COLOR not in (MAIN_COLOR, ERROR_COLOR)
    mentions = sent["allowed_mentions"]
    assert mentions.to_dict() == discord.AllowedMentions.none().to_dict()
    used.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    assert used.followup.send.await_args.kwargs["ephemeral"] is True
    assert world.relay.await_count == 0
    assert world.user.send.await_count == 0
    user = world.channel.guild.get_member(int(world.channel.topic))
    assert user.create_dm.await_count == 0


async def test_an_empty_note_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(ticket_channel(), monkeypatch)
    used = world.interaction(_staff())

    await _submit(monkeypatch, used, " \n ")

    assert "empty" in said(used.response.send_message)
    assert used.response.send_message.await_args.kwargs["ephemeral"] is True
    assert world.channel.send.await_count == 0


def test_a_note_that_grows_continues_without_losing_text() -> None:
    text = "](" * 1500

    cards = note_layouts("mod", text)

    assert len(cards) > 1
    for card in cards:
        within_limits(card)
        assert read_relayed(received(card)) is None
    joined = "".join(_note_text(card) for card in cards)
    assert joined.replace("\u200b", "") == text


async def test_a_note_is_in_no_transcript_and_no_close_notice(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    (card,) = note_layouts("mod", "private words")
    note = received(card)
    note.created_at = datetime.now(UTC)
    channel.history.items = [note]
    world = World(channel, monkeypatch)

    await world.close()

    assert "10" in store.tickets
    assert store.texts("10") == []
    world.user.send.assert_awaited_once()
    assert "private words" not in said(world.user.send)


async def test_an_edit_is_never_mirrored_onto_a_note() -> None:
    (card,) = note_layouts("mod", "same words")
    note = received(card)
    note.edit = AsyncMock()
    note.author.id = BOT_ID
    destination = MagicMock()

    async def history(**_: object) -> object:
        yield note

    destination.history = history
    destination.send = AsyncMock()
    before, after = MagicMock(), MagicMock()
    before.author.name = "mod"
    before.content = "same words"
    after.content = "new words"

    await mirror_edit(destination, BOT_ID, before, after)

    assert note.edit.await_count == 0
    assert destination.send.await_count == 0


def test_the_header_mentions_notes() -> None:
    person = member(1)
    person.created_at = person.joined_at = datetime.now(UTC)
    person.mention = "<@1>"
    person.display_avatar.url = AVATAR

    shown = text_of(ticket_header("0001", person, person, "Technical Support"))

    assert "`/modmail note` writes a private note" in shown
