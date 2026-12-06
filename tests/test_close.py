"""Closing a ticket never loses what was written in it."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import discord
import pytest

from backend.tickets_db import MessageData, save_closed_ticket
from core.ui.layouts import notice
from core.ui.relay import relay_layouts
from core.views.modmail_views import ticket_header
from tests.conftest import (
    BOT_ID,
    USER_ID,
    Store,
    member,
    said,
    text_of,
    ticket_channel,
)
from tests.helpers import World, history_message, received, relayed_message

TOO_LONG = "y" * 101


def _message(index: int, author: str = "someone") -> MessageData:
    return {
        "author_id": "1",
        "author_name": author,
        "content": f"message {index}",
        "is_staff": False,
        "created_at": datetime.now(UTC),
    }


async def _save(messages: list[MessageData]) -> bool:
    now = datetime.now(UTC)
    return await save_closed_ticket(
        channel_id="1",
        channel_name="user-0001",
        user_id="2",
        user_name="user",
        closed_by="staff",
        created_at=now,
        closed_at=now,
        messages=messages,
    )


async def test_a_failing_save_stores_nothing(store: Store) -> None:
    broken = [_message(0), _message(1, TOO_LONG)]

    assert not await _save(broken)
    assert not store.tickets
    assert not store.messages


async def test_saving_again_replaces_the_messages(store: Store) -> None:
    assert await _save([_message(0)])
    assert await _save([_message(0), _message(1)])
    assert store.texts("1") == ["message 0", "message 1"]


async def test_replies_and_attachments_are_kept(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    channel.history.items = [
        history_message("first"),
        history_message("a reply", kind=discord.MessageType.reply),
        history_message(attachments=["log.txt"]),
        relayed_message("`No Message`", image="https://cdn.example/a.png"),
        relayed_message("see file", file="[b](https://cdn.example/b.zip)"),
        history_message("pinned", kind=discord.MessageType.pins_add),
    ]
    world = World(channel, monkeypatch)

    await world.close()

    assert store.texts("10") == [
        "first",
        "a reply",
        "Attachment: log.txt https://cdn.example/log.txt",
        "Attachment: https://cdn.example/a.png",
        "see file\nAttachment: [b](https://cdn.example/b.zip)",
    ]
    assert channel.delete.await_count == 1
    world.user.send.assert_awaited_once()


async def test_cards_are_kept_and_headers_and_notices_are_not(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    person = member(1)
    person.created_at = person.joined_at = datetime.now(UTC)
    person.mention = "<@1>"
    person.display_avatar.url = "https://cdn.example/u.png"
    old_header = discord.Embed(title="Basic Information")
    old_header.add_field(name="Ticket Type", value="x")
    old_notice = discord.Embed(title="User Not Found", description="gone")
    cards = relay_layouts(
        "the_user",
        "see [this](https://x)",
        [
            discord.MediaGalleryItem("https://cdn.example/a.png"),
            discord.MediaGalleryItem("https://cdn.example/b.png"),
        ],
        ["[c_d](https://cdn.example/c_d)"],
    )
    empty = relay_layouts(
        "the_user",
        "`No Message`",
        [discord.MediaGalleryItem("https://cdn.example/e.png")],
        [],
    )
    channel.history.items = [
        history_message(
            "<@&1>, New ModMail created by <@2>",
            author_id=BOT_ID,
            embeds=[old_header],
        ),
        received(ticket_header("0001", person, person, "Technical Support")),
        history_message(author_id=BOT_ID, embeds=[old_notice]),
        received(notice("Ticket Closing", "wait")),
        *[received(view) for view in [*cards, *empty]],
    ]
    world = World(channel, monkeypatch)

    await world.close()

    assert store.texts("10") == [
        (
            "see [this](https://x)\n"
            "Attachment: https://cdn.example/a.png\n"
            "Attachment: https://cdn.example/b.png\n"
            "Attachment: [c_d](https://cdn.example/c_d)"
        ),
        "Attachment: https://cdn.example/e.png",
    ]
    saved = list(store.messages.values())
    assert [(row[3], row[4], row[5]) for row in saved] == [
        (str(USER_ID), "the_user", False)
    ] * 2


async def test_a_failed_save_keeps_the_ticket_working(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    broken = history_message("hello")
    broken.author.name = TOO_LONG
    channel.guild.get_member.side_effect = lambda _: None
    channel.history.items = [broken]
    world = World(channel, monkeypatch)
    command = world.interaction()

    await world.close(command)

    assert channel.delete.await_count == 0
    assert world.user.send.await_count == 0
    assert "could not be saved" in said(command.followup.send)
    assert not store.tickets
    await world.handler.on_message(world.direct_message())
    assert world.relay.await_count == 1


async def test_other_bots_are_left_out_of_the_transcript(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    # What another bot posts in a ticket never reached the user, who can
    # read the transcript.
    channel = ticket_channel()
    channel.history.items = [
        history_message("from staff"),
        history_message("warnings of the user", author_id=99),
    ]
    channel.history.items[1].author.bot = True
    world = World(channel, monkeypatch)

    await world.close()

    assert store.texts("10") == ["from staff"]


async def test_nothing_is_relayed_while_closing(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    user, staff = world.direct_message(), world.staff_message()
    second = world.interaction()

    async def arrive() -> None:
        channel.history.on_read = None
        await world.handler.on_message(user)
        await world.handler.on_message(staff)
        await world.close(second)

    channel.history.on_read = AsyncMock(side_effect=arrive)

    await world.close()

    assert world.relay.await_count == 0
    assert user.add_reaction.await_count == 0
    assert staff.add_reaction.await_count == 0
    assert "not delivered" in said(user.channel.send)
    assert "not sent" in said(channel.send)
    assert "already closing" in said(second.response.send_message)
    assert channel.delete.await_count == 1
    assert "10" in store.tickets


async def test_close_waits_for_a_delivery_in_progress(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel(11)
    world = World(channel, monkeypatch)
    release = asyncio.Event()

    async def slow(*_: object) -> None:
        await release.wait()

    world.relay.side_effect = slow
    sending = asyncio.create_task(
        world.handler.on_message(world.direct_message())
    )
    async with asyncio.timeout(5):
        while not world.relay.await_count:
            if sending.done():
                sending.result()
            await asyncio.sleep(0.01)
    closer = asyncio.create_task(world.close())
    await asyncio.sleep(0.01)
    assert not channel.history.read

    release.set()
    await asyncio.wait_for(asyncio.gather(sending, closer), 1)
    assert channel.history.read
    assert "11" in store.tickets


async def test_two_presses_at_once_close_a_ticket_once(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)

    async def look_up(_: object) -> bool:
        await asyncio.sleep(0)
        return False

    world.blocked.side_effect = look_up
    first, second = world.interaction(), world.interaction()

    await asyncio.gather(world.close(first), world.close(second))

    assert first.response.defer.await_count == 1
    assert second.response.defer.await_count == 0
    assert "already closing" in said(second.response.send_message)
    assert channel.delete.await_count == 1
    assert "10" in store.tickets


async def test_a_bad_topic_is_refused_in_private(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    channel.topic = "not a user"
    world = World(channel, monkeypatch)
    command = world.interaction()

    await world.close(command)

    sent = command.response.send_message.await_args.kwargs
    assert sent["ephemeral"] is True
    assert "Invalid user ID" in said(command.response.send_message)
    assert command.response.defer.await_count == 0
    assert not store.tickets
    assert channel.delete.await_count == 0


async def test_an_unknown_user_is_mentioned_in_private(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    world.bot.get_user.return_value = None
    command = world.interaction()

    await world.close(command)

    # Discord ignores "ephemeral" on the first answer to a public deferral
    first, second = command.followup.send.await_args_list
    assert "deleted in 3 seconds" in text_of(first.kwargs["view"])
    assert "Could not find the user" in text_of(second.kwargs["view"])
    assert second.kwargs["ephemeral"] is True
    assert channel.delete.await_count == 1
    assert "10" in store.tickets


async def test_an_error_does_not_leave_a_ticket_stuck(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel(12)
    channel.history.on_read = AsyncMock(side_effect=OSError("gone"))
    world = World(channel, monkeypatch)
    with pytest.raises(OSError, match="gone"):
        await world.close()

    channel.history.on_read = None
    await world.close()

    assert channel.delete.await_count == 1
    assert "12" in store.tickets
