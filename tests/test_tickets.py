"""Tickets exist only in the ModMail server and category, for staff."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.base_db import BaseData
from backend.tickets_db import get_next_ticket_id
from core.config import (
    MODMAIL_CATEGORY_NAME,
    MODMAIL_SERVER_ID,
    MODMAIL_STAFF_PING,
)
from tests.conftest import USER_ID, Store, member, ticket_channel
from tests.helpers import World

OTHER_SERVER = 999999999999999999
NOT_TICKETS = [
    pytest.param(OTHER_SERVER, MODMAIL_CATEGORY_NAME, id="another-server"),
    pytest.param(MODMAIL_SERVER_ID, "General", id="another-category"),
    pytest.param(MODMAIL_SERVER_ID, None, id="no-category"),
]


@pytest.mark.parametrize(("server", "category"), NOT_TICKETS)
async def test_other_channels_are_ignored(
    server: int,
    category: str | None,
    monkeypatch: pytest.MonkeyPatch,
    store: Store,
) -> None:
    channel = ticket_channel(server=server, category=category)
    world = World(channel, monkeypatch)
    person = channel.guild.get_member(USER_ID)

    await world.handler.on_message(world.staff_message())
    await world.handler.on_message_edit(world.staff_message(), MagicMock())
    await world.handler.on_typing(channel, member(1), MagicMock())
    await world.close()

    assert world.relay.await_count == 0
    assert person.create_dm.await_count == 0
    assert not person.typing.called
    assert channel.delete.await_count == 0
    assert not store.tickets


@pytest.mark.parametrize("listed", [False, True])
async def test_typing_is_not_shown_for_a_blacklisted_user(
    monkeypatch: pytest.MonkeyPatch, *, listed: bool
) -> None:
    channel = ticket_channel()
    channel.typing = MagicMock(return_value=AsyncMock())
    world = World(channel, monkeypatch)
    world.blacklisted.return_value = listed
    person = channel.guild.get_member(USER_ID)
    person.typing = MagicMock(return_value=AsyncMock())
    private = world.direct_message().channel

    await world.handler.on_typing(private, member(USER_ID), MagicMock())
    await world.handler.on_typing(channel, member(1), MagicMock())

    assert channel.typing.called is not listed
    assert person.typing.called is not listed
    assert [call.args for call in world.blacklisted.await_args_list] == [
        (USER_ID,),
        (1,),
    ]


@pytest.mark.parametrize(("server", "category"), NOT_TICKETS[1:])
async def test_dm_is_not_delivered_outside_the_category(
    server: int, category: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World(
        ticket_channel(server=server, category=category), monkeypatch
    )

    await world.handler.on_message(world.direct_message())

    assert world.relay.await_count == 0
    assert world.ticket_view.called


async def test_real_ticket_relays_both_ways(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    channel = ticket_channel()
    channel.guild.get_member(USER_ID).create_dm.return_value = MagicMock()
    world = World(channel, monkeypatch)
    staff, user = world.staff_message(), world.direct_message()

    await world.handler.on_message(staff)
    await world.handler.on_message(user)

    assert world.relay.await_count == 2
    staff.add_reaction.assert_awaited_once()
    user.add_reaction.assert_awaited_once()


@pytest.mark.parametrize(
    ("roles", "admin", "allowed"),
    [
        pytest.param((MODMAIL_STAFF_PING,), False, True, id="staff-role"),
        pytest.param((), True, True, id="administrator"),
        pytest.param((42,), False, False, id="anyone-else"),
    ],
)
async def test_who_may_close(
    roles: tuple[int, ...],
    admin: bool,
    allowed: bool,
    monkeypatch: pytest.MonkeyPatch,
    store: Store,
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    command = world.interaction(member(3, *roles, admin=admin))

    await world.close(command)

    assert bool(store.tickets) is allowed
    assert channel.delete.await_count == int(allowed)
    refused: AsyncMock = command.response.send_message
    assert refused.await_count == int(not allowed)


async def test_a_ticket_still_gets_a_number_without_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = MagicMock()
    pool.fetchval = AsyncMock(side_effect=[12, OSError("gone")])
    monkeypatch.setattr(BaseData, "db_connection", pool)

    assert await get_next_ticket_id() == "0012"
    assert await get_next_ticket_id() == "0001"
