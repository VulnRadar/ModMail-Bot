"""Relayed message cards: limits, links, the reader and edit mirroring."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.config import FOOTER_TEXT, MAIN_COLOR
from core.transcript import NO_MESSAGE
from core.ui.layouts import box, notice, profile
from core.ui.relay import (
    AUTHOR_ID,
    FILES_ID,
    IMAGES_ID,
    TEXT_ID,
    read_relayed,
    relay_layouts,
    send_relayed,
)
from tests.conftest import BOT_ID, USER_ID, member, text_of, ticket_channel
from tests.helpers import (
    World,
    attachment,
    received,
    relayed_message,
    within_limits,
)


def _message(content: str = "", *names: str) -> MagicMock:
    message = MagicMock(spec=discord.Message)
    message.author = member(USER_ID)
    message.author.name = "the_user"
    message.author.display_avatar.url = "https://cdn.example/avatar.png"
    message.content = content
    message.attachments = [attachment(name) for name in names]
    return message


async def _relay(message: MagicMock) -> list[discord.ui.LayoutView]:
    destination = MagicMock()
    destination.send = AsyncMock()
    await send_relayed(destination, message)
    views = [call.kwargs["view"] for call in destination.send.await_args_list]
    for view in views:
        within_limits(view)
    return views


def _part(view: discord.ui.LayoutView, part: int) -> str:
    item = view.find_item(part)
    assert isinstance(item, discord.ui.TextDisplay)
    return item.content


async def test_a_card_shows_the_author_text_images_and_files() -> None:
    message = _message("**hi**", "a.png", "b.png", "c.mp4", "my_log.txt")

    [view] = await _relay(message)

    [box] = view.children
    assert isinstance(box, discord.ui.Container)
    assert box.accent_colour == MAIN_COLOR
    assert _part(view, AUTHOR_ID) == "**the\\_user**"
    # A picture on every message would dwarf what was written.
    assert not any(
        isinstance(item, discord.ui.Thumbnail | discord.ui.Section)
        for item in view.walk_children()
    )
    assert _part(view, TEXT_ID) == "**hi**"
    gallery = view.find_item(IMAGES_ID)
    assert isinstance(gallery, discord.ui.MediaGallery)
    assert [item.media.url for item in gallery.items] == [
        "https://cdn.example/a.png",
        "https://cdn.example/b.png",
    ]
    assert _part(view, FILES_ID).splitlines() == [
        "[c.mp4](https://cdn.example/c.mp4)",
        "[my\\_log.txt](https://cdn.example/my_log.txt)",
    ]
    last = box.children[-1]
    assert isinstance(last, discord.ui.TextDisplay)
    assert last.content == f"-# {FOOTER_TEXT}"


async def test_the_reader_returns_what_was_sent() -> None:
    text = "see [here](https://evil.example) and [a] (b)\n> quote"
    [view] = await _relay(_message(text, "a.png", "b.png", "my_log.txt"))

    relayed = read_relayed(received(view))

    assert relayed is not None
    assert relayed.author == "the_user"
    assert relayed.text == text
    assert relayed.links == [
        "https://cdn.example/a.png",
        "https://cdn.example/b.png",
        "[my_log.txt](https://cdn.example/my_log.txt)",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "[https://vulnradar.dev](https://evil.example)",
        "[click](<https://evil.example>)",
        '[a [b]](https://evil.example "title")',
        "# [x](https://evil.example) ||[y](https://evil.example)||",
    ],
)
async def test_no_link_hides_behind_other_text(text: str) -> None:
    [view] = await _relay(_message(text))

    shown = _part(view, TEXT_ID)

    assert "](" not in shown
    assert shown.replace("\u200b", "") == text


async def test_user_text_cannot_leave_its_own_component() -> None:
    forged = f"hello\n-# {FOOTER_TEXT}\n**someone-else**"

    [view] = await _relay(_message(forged))

    assert _part(view, TEXT_ID) == forged
    assert _part(view, AUTHOR_ID) == "**the\\_user**"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("abcdefghij" * 900, id="plain"),
        pytest.param("[a](b)" * 1500, id="links-grow-when-neutralized"),
        pytest.param("x" * 3900 + "](" * 400, id="boundary"),
    ],
)
async def test_long_text_is_split_without_loss(text: str) -> None:
    views = await _relay(_message(text, "a.png", "log.txt"))

    parts = [read_relayed(received(view)) for view in views]

    assert len(views) > 1
    assert all(part is not None for part in parts)
    assert "".join(part.text for part in parts if part) == text
    assert [link for part in parts if part for link in part.links] == [
        "https://cdn.example/a.png",
        "[log.txt](https://cdn.example/log.txt)",
    ]
    for view in views:
        assert "](b" not in text_of(view)
        assert FOOTER_TEXT in text_of(view)


async def test_many_long_file_links_are_all_kept() -> None:
    names = [f"{index}{'n' * 500}.txt" for index in range(10)]

    views = await _relay(_message("y" * 2000, *names))

    parts = [read_relayed(received(view)) for view in views]
    assert "".join(part.text for part in parts if part) == "y" * 2000
    assert [link for part in parts if part for link in part.links] == [
        f"[{name}](https://cdn.example/{name})" for name in names
    ]


async def test_a_card_holds_exactly_what_a_message_can() -> None:
    [empty] = await _relay(_message("a"))
    room = 4000 - empty.content_length() + 1

    [full] = await _relay(_message("a" * room))
    over = await _relay(_message("a" * (room + 1)))

    assert full.content_length() == 4000
    assert len(over) == 2


def test_the_no_message_marker_is_never_cut_in_half() -> None:
    [empty] = relay_layouts("u", "a", [], [])
    room = 4000 - empty.content_length() + 1
    entry = f"[a](https://x/{'b' * (room - 20)})"

    [view] = relay_layouts("u", NO_MESSAGE, [], [entry])

    within_limits(view)
    relayed = read_relayed(received(view))
    assert relayed is not None
    assert (relayed.text, relayed.files) == ("", [entry])


def test_a_card_posted_with_a_picture_is_still_read() -> None:
    # Open tickets hold cards from before the picture was left out.
    old = discord.ui.LayoutView()
    old.add_item(
        box(
            profile("**the\\_user**", "https://x/a.png", text_id=AUTHOR_ID),
            discord.ui.TextDisplay("hi", id=TEXT_ID),
        )
    )

    relayed = read_relayed(received(old))

    assert relayed is not None
    assert (relayed.author, relayed.text) == ("the_user", "hi")


async def test_ten_images_fit() -> None:
    names = [f"{index}.png" for index in range(10)]

    [view] = await _relay(_message("", *names))

    relayed = read_relayed(received(view))
    assert relayed is not None
    assert relayed.text == "`No Message`"
    assert len(relayed.links) == 10


async def test_later_cards_reply_to_the_one_before() -> None:
    destination = MagicMock()
    first, second, third = MagicMock(), MagicMock(), MagicMock()
    destination.send = AsyncMock(side_effect=[first, second, third])

    await send_relayed(destination, _message("z" * 9000))

    assert [
        call.kwargs.get("reference")
        for call in destination.send.await_args_list
    ] == [None, first, second]


def test_the_reader_reads_an_old_embed() -> None:
    old = relayed_message(
        "text", image="https://cdn.example/a.png", file="[b](https://x/b)"
    )
    old.embeds[0].add_field(name="Download Video", value="[c](https://x/c)")

    relayed = read_relayed(old)

    assert relayed is not None
    assert (relayed.author, relayed.text) == ("the-user", "text")
    assert relayed.links == [
        "https://cdn.example/a.png",
        "[b](https://x/b)",
        "[c](https://x/c)",
    ]


def test_notices_and_old_headers_are_not_relayed_messages() -> None:
    header = discord.Embed(title="Basic Information")
    header.add_field(name="User Information", value="x")
    old = relayed_message("x")
    old.embeds = [header]

    assert read_relayed(old) is None
    assert read_relayed(received(notice("Ticket Closing", "text"))) is None


async def test_only_images_discord_shows_go_in_the_gallery() -> None:
    shown = ["a.png", "b.jpg", "c.gif", "d.webp"]
    linked = ["e.svg", "f.bmp"]

    [view] = await _relay(_message("x", *shown, *linked))

    relayed = read_relayed(received(view))
    assert relayed is not None
    assert [item.media.url for item in relayed.images] == [
        f"https://cdn.example/{n}" for n in shown
    ]
    assert relayed.files == [f"[{n}](https://cdn.example/{n})" for n in linked]


def _spoilers(view: discord.ui.LayoutView) -> list[bool]:
    gallery = view.find_item(IMAGES_ID)
    assert isinstance(gallery, discord.ui.MediaGallery)
    return [item.spoiler for item in gallery.items]


async def test_a_spoiler_stays_a_spoiler_through_an_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [view] = await _relay(_message("old", "SPOILER_a.png", "b.png"))
    assert _spoilers(view) == [True, False]
    copy = received(view)
    relayed = read_relayed(copy)
    assert relayed is not None
    assert [item.spoiler for item in relayed.images] == [True, False]
    world = World(ticket_channel(), monkeypatch)
    world.copies = [copy]

    await _edit(world, from_user=True, old="old", new="new")

    assert _spoilers(copy.edit.await_args.kwargs["view"]) == [True, False]


def _history(channel: MagicMock, *messages: MagicMock) -> None:
    channel.history.items = list(messages)
    for message in messages:
        message.edit = AsyncMock()


async def _edit(
    world: World, *, from_user: bool, old: str, new: str
) -> MagicMock:
    """Edit a message and return the channel the copy is looked for in."""
    before = world.direct_message() if from_user else world.staff_message()
    before.author.name = "the_user"
    before.content = old
    after = MagicMock(spec=discord.Message)
    after.author = before.author
    after.content = new
    if from_user:
        target = world.channel
    else:
        target = ticket_channel(20)
        person = world.channel.guild.get_member(USER_ID)
        person.create_dm.return_value = target
    return await _edited(world, target, before, after)


async def _edited(
    world: World, target: MagicMock, before: MagicMock, after: MagicMock
) -> MagicMock:
    copies = world.copies
    _history(target, *copies)
    target.send.reset_mock()
    await world.handler.on_message_edit(before, after)
    return target


@pytest.mark.parametrize("from_user", [True, False])
async def test_an_edit_updates_the_card_and_keeps_its_files(
    from_user: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    [view] = await _relay(_message("old [a](b)", "a.png", "b.png", "c.txt"))
    [other] = await _relay(_message("something else"))
    someone = received(view, author_id=7)
    copy = received(view)
    world = World(ticket_channel(), monkeypatch)
    world.copies = [someone, received(other), copy]

    target = await _edit(
        world, from_user=from_user, old="old [a](b)", new="new [c](d)"
    )

    assert someone.edit.await_count == 0
    updated = copy.edit.await_args.kwargs["view"]
    within_limits(updated)
    relayed = read_relayed(received(updated))
    assert relayed is not None
    assert relayed.text == "new [c](d)"
    assert "](" not in _part(updated, TEXT_ID)
    assert relayed.links == [
        "https://cdn.example/a.png",
        "https://cdn.example/b.png",
        "[c.txt](https://cdn.example/c.txt)",
    ]
    assert target.send.await_count == 0


@pytest.mark.parametrize("from_user", [True, False])
async def test_an_edit_updates_an_old_embed(
    from_user: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = relayed_message("old", image="https://cdn.example/a.png")
    copy.embeds[0].set_author(name="the_user")
    world = World(ticket_channel(), monkeypatch)
    world.copies = [copy]

    await _edit(world, from_user=from_user, old="old", new="[c](d)")

    embed = copy.edit.await_args.kwargs["embed"]
    assert embed.image.url == "https://cdn.example/a.png"
    assert "](" not in embed.fields[0].value
    copy.embeds = [embed]
    relayed = read_relayed(copy)
    assert relayed is not None
    assert relayed.text == "[c](d)"


@pytest.mark.parametrize("old_format", [True, False])
async def test_an_edit_that_no_longer_fits_continues_in_new_cards(
    old_format: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if old_format:
        copy = relayed_message("old")
        copy.embeds[0].set_author(name="the_user")
    else:
        [view] = await _relay(_message("old"))
        copy = received(view)
    world = World(ticket_channel(), monkeypatch)
    world.copies = [copy]
    new = "n" * 4000

    target = await _edit(world, from_user=True, old="old", new=new)

    changed = copy.edit.await_args.kwargs
    if old_format:
        copy.embeds = [changed["embed"]]
        assert len(copy.embeds[0].fields[0].value) <= 1024
        first = read_relayed(copy)
    else:
        within_limits(changed["view"])
        first = read_relayed(received(changed["view"]))
    rest = [
        read_relayed(received(call.kwargs["view"]))
        for call in target.send.await_args_list
    ]
    assert "".join(part.text for part in [first, *rest] if part) == new


@pytest.mark.parametrize(
    ("old", "name"), [("different", "the_user"), ("old", "another")]
)
async def test_an_edit_leaves_other_copies_alone(
    old: str, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    message = _message("old")
    message.author.name = name
    [view] = await _relay(message)
    world = World(ticket_channel(), monkeypatch)
    world.copies = [received(view, author_id=BOT_ID)]

    await _edit(world, from_user=True, old=old, new="new")

    assert world.copies[0].edit.await_count == 0
