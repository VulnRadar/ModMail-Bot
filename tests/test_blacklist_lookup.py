"""A flood of messages does not become a flood of database queries."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from backend.base_db import BaseData
from core import blacklist
from core.functions import owner_cmds
from tests.ui_helpers import interaction

USER = 555
LISTED = {"user_id": USER}


def _message(user: int = USER) -> MagicMock:
    item = MagicMock(spec=discord.Message)
    item.author = MagicMock()
    item.author.id = user
    return item


async def _check(user: int = USER) -> bool:
    return await owner_cmds.is_blacklisted_message(_message(user))


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    connection = MagicMock()
    connection.fetchrow = AsyncMock(return_value=None)
    connection.execute = AsyncMock()
    monkeypatch.setattr(BaseData, "db_connection", connection)
    return connection


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(owner_cmds, "monotonic", lambda: now[0])
    return now


async def test_messages_in_a_row_ask_the_database_once(
    database: MagicMock, clock: list[float]
) -> None:
    for _ in range(20):
        assert not await _check()
        clock[0] += 1

    database.fetchrow.assert_awaited_once()


async def test_messages_at_once_ask_the_database_once(
    database: MagicMock,
) -> None:
    release = asyncio.Event()

    async def slow(*_: object) -> dict[str, int]:
        await release.wait()
        return LISTED

    database.fetchrow.side_effect = slow
    checks = [asyncio.create_task(_check()) for _ in range(10)]
    await asyncio.sleep(0)
    release.set()

    assert await asyncio.gather(*checks) == [True] * 10
    assert database.fetchrow.await_count == 1


async def test_each_user_has_an_answer_of_their_own(
    database: MagicMock,
) -> None:
    database.fetchrow.side_effect = [LISTED, None]

    assert await _check(1)
    assert not await _check(2)
    assert await _check(1)
    assert database.fetchrow.await_count == 2


async def test_an_old_answer_is_asked_again(
    database: MagicMock, clock: list[float]
) -> None:
    assert not await _check()
    database.fetchrow.return_value = LISTED

    clock[0] += 29
    assert not await _check()
    clock[0] += 1
    assert await _check()


@pytest.mark.parametrize("kind", [blacklist.PERMANENT, blacklist.MISC])
async def test_a_change_by_command_applies_at_once(
    kind: blacklist.Blacklist, database: MagicMock
) -> None:
    assert not await _check()
    command = interaction()
    command.client.get_channel.return_value = None
    command.client.user = None
    person = MagicMock()
    person.id = USER
    person.name = "person"
    person.send = AsyncMock()

    await blacklist.change(command, kind, "blacklist", person, "spam")
    database.fetchrow.return_value = LISTED

    assert await _check()


async def test_a_failed_lookup_is_not_remembered(database: MagicMock) -> None:
    database.fetchrow.side_effect = [OSError("gone"), LISTED]

    with pytest.raises(OSError, match="gone"):
        await _check()

    assert await _check()


async def test_a_cancelled_lookup_is_not_remembered(
    database: MagicMock,
) -> None:
    database.fetchrow.side_effect = [asyncio.CancelledError(), LISTED]

    with pytest.raises(asyncio.CancelledError):
        await _check()

    assert await _check()


async def test_a_lookup_overtaken_by_a_change_is_not_kept(
    database: MagicMock,
) -> None:
    release = asyncio.Event()
    answers = iter([None, LISTED])

    async def lookup(*_: object) -> object:
        answer = next(answers)
        if answer is None:
            await release.wait()
        return answer

    database.fetchrow.side_effect = lookup
    before = asyncio.create_task(_check())
    await asyncio.sleep(0)

    owner_cmds.forget_blacklist_answer(USER)
    assert await _check()
    release.set()

    assert not await before
    assert await _check()
    assert database.fetchrow.await_count == 2


@pytest.mark.usefixtures("database")
async def test_only_so_many_answers_are_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(owner_cmds, "_REMEMBERED", 3)

    for user in range(10):
        await _check(user)

    assert len(owner_cmds._recent) <= 3  # noqa: SLF001 (the point of the test)  # pyright: ignore[reportPrivateUsage]


async def test_commands_and_buttons_always_ask(database: MagicMock) -> None:
    for _ in range(2):
        assert not await owner_cmds.is_blacklisted(interaction())

    assert database.fetchrow.await_count == 2
