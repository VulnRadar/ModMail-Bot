"""Shared fixtures: no network, a stand-in database, stand-in channels."""

import asyncio
import copy
import socket
from collections import defaultdict
from datetime import UTC, datetime
from types import TracebackType
from typing import final
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from backend.base_db import BaseData
from core.config import MODMAIL_CATEGORY_NAME, MODMAIL_SERVER_ID

USER_ID = 555555555555555555
BOT_ID = 100000000000000001
_LOOPBACK = ("127.0.0.1", "localhost", None)


@pytest.fixture(autouse=True)
def outside_lookups(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Refuse name lookups beyond this machine and record them."""
    attempted: list[str] = []
    real = socket.getaddrinfo

    def guarded(host: str | None, *args: object, **kwargs: object) -> object:
        if host not in _LOOPBACK:
            attempted.append(str(host))
            message = f"tests may not reach {host}"
            raise socket.gaierror(message)
        return real(host, *args, **kwargs)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(socket, "getaddrinfo", guarded)
    return attempted


@pytest.fixture(autouse=True)
def fresh_ticket_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test its own closing marks and delivery locks."""
    monkeypatch.setattr("core.tickets._closing", set[int]())
    monkeypatch.setattr(
        "core.tickets._delivery_locks",
        defaultdict[int, asyncio.Lock](asyncio.Lock),
    )
    # Remembered answers belong to one test and its event loop.
    monkeypatch.setattr("core.functions.owner_cmds._recent", {})


@final
class Store:
    """The two ticket tables, with the constraints the code relies on."""

    def __init__(self) -> None:
        """Start empty."""
        self.tickets: dict[str, tuple[object, ...]] = {}
        self.messages: dict[str, tuple[object, ...]] = {}

    def run(self, sql: str, args: tuple[object, ...]) -> None:
        """Apply one of the statements the bot sends."""
        text = " ".join(sql.split())
        key = str(args[0])
        if text.startswith("INSERT INTO tickets"):
            upsert = "ON CONFLICT (id) DO UPDATE" in text
            assert upsert or key not in self.tickets, "duplicate ticket"
            self.tickets[key] = args
        elif text.startswith("DELETE FROM ticket_messages WHERE ticket_id"):
            self.messages = {
                k: v for k, v in self.messages.items() if v[1] != key
            }
        else:
            assert text.startswith("INSERT INTO ticket_messages"), text
            assert key not in self.messages, "duplicate message"
            assert str(args[1]) in self.tickets, "no such ticket"
            assert len(str(args[4])) <= 100, "author name too long"
            self.messages[key] = args

    def texts(self, ticket_id: str) -> list[str]:
        """Return the stored message texts of a ticket."""
        return [str(v[2]) for v in self.messages.values() if v[1] == ticket_id]


@final
class _Transaction:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.saved = (dict(store.tickets), dict(store.messages))

    async def __aenter__(self) -> None:
        self.saved = copy.deepcopy((self.store.tickets, self.store.messages))

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if kind is not None:
            self.store.tickets, self.store.messages = self.saved


class _Connection:
    store: Store

    def __init__(self, store: Store) -> None:
        self.store = store

    def transaction(self) -> _Transaction:
        return _Transaction(self.store)

    async def execute(self, sql: str, *args: object) -> None:
        self.store.run(sql, args)

    async def executemany(
        self, sql: str, rows: list[tuple[object, ...]]
    ) -> None:
        for row in rows:
            self.store.run(sql, row)


@final
class _Acquire:
    def __init__(self, store: Store) -> None:
        self.store = store

    async def __aenter__(self) -> _Connection:
        return _Connection(self.store)

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Pool(_Connection):
    def acquire(self) -> _Acquire:
        return _Acquire(self.store)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> Store:
    """Replace the database pool with an in-memory one."""
    data = Store()
    monkeypatch.setattr(BaseData, "db_connection", _Pool(data))
    return data


def member(user_id: int, *roles: int, admin: bool = False) -> MagicMock:
    """Build a stand-in server member."""
    person = MagicMock(spec=discord.Member)
    person.id = user_id
    person.bot = False
    person.name = f"user{user_id}"
    person.roles = [MagicMock(spec=discord.Role, id=role) for role in roles]
    person.guild_permissions = discord.Permissions(administrator=admin)
    person.create_dm = AsyncMock()
    return person


@final
class History:
    """A channel history that can be filled and observed."""

    def __init__(self) -> None:
        """Start with no messages."""
        self.items: list[object] = []
        self.read = False
        self.on_read: AsyncMock | None = None

    async def __call__(self, **_: object) -> object:  # noqa: D102
        self.read = True
        if self.on_read:
            await self.on_read()
        for item in self.items:
            yield item


def ticket_channel(
    channel_id: int = 10,
    *,
    server: int = MODMAIL_SERVER_ID,
    category: str | None = MODMAIL_CATEGORY_NAME,
) -> MagicMock:
    """Build a channel whose topic is USER_ID, a ticket by default."""
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.name = "user-0001"
    channel.topic = str(USER_ID)
    channel.created_at = datetime.now(UTC)
    channel.category = None
    if category is not None:
        channel.category = MagicMock(spec=discord.CategoryChannel)
        channel.category.name = category
    channel.guild = MagicMock(spec=discord.Guild)
    channel.guild.id = server
    channel.guild.text_channels = [channel]
    user = member(USER_ID)
    channel.guild.get_member.side_effect = lambda i: (
        user if i == USER_ID else None
    )
    channel.send = AsyncMock()
    channel.delete = AsyncMock()
    channel.history = History()
    return channel


def text_of(view: discord.ui.LayoutView) -> str:
    """Join the text of every text component in a layout."""
    return "\n".join(
        item.content
        for item in view.walk_children()
        if isinstance(item, discord.ui.TextDisplay)
    )


def said(send: AsyncMock) -> str:
    """Join the texts of the layouts passed to a send mock."""
    return " ".join(
        text_of(call.kwargs["view"])
        for call in send.await_args_list
        if "view" in call.kwargs
    )
