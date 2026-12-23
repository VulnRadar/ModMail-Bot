"""The database pool: its encryption setting and a lost connection."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
import discord.utils
import pytest

import backend.base_pg
import core.utils
from backend.base_db import BaseData
from backend.base_pg import create_base_pool
from core.blacklist import MISC, PERMANENT, Blacklist


@pytest.mark.parametrize(
    ("setting", "passed"),
    [(None, None), ("", None), ("verify-full", "verify-full")],
)
async def test_the_start_hands_the_setting_to_the_pool(
    setting: str | None,
    passed: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(core.utils, "setup_logging", lambda: None)
    monkeypatch.setattr(discord.utils, "setup_logging", lambda: None)
    monkeypatch.setattr("dotenv.load_dotenv", lambda: False)

    import main  # noqa: PLC0415 (reads the environment when imported)

    if setting is None:
        monkeypatch.delenv("DB_SSL", raising=False)
    else:
        monkeypatch.setenv("DB_SSL", setting)
    pool = AsyncMock(side_effect=RuntimeError("far enough"))
    monkeypatch.setattr(main, "create_base_pool", pool)

    with pytest.raises(RuntimeError, match="far enough"):
        await main.main()

    assert pool.await_args is not None
    assert pool.await_args.kwargs["ssl"] == passed


async def test_a_lost_connection_is_retried_on_the_same_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The pool replaces a lost connection itself. A second pool per failure
    # would soon use up the connections of the server.
    pool = create_base_pool(host="127.0.0.1", ssl="verify-full")
    query = AsyncMock(
        side_effect=[asyncpg.ConnectionDoesNotExistError("gone"), "row"]
    )
    monkeypatch.setattr(asyncpg.Pool, "fetchrow", query)
    another = AsyncMock()
    monkeypatch.setattr(backend.base_pg, "create_base_pool", another)
    # Only this module's wait, never the event loop's own.
    monkeypatch.setattr(
        backend.base_pg, "asyncio", SimpleNamespace(sleep=AsyncMock())
    )
    monkeypatch.setattr(BaseData, "db_connection", pool)

    assert await pool.fetchrow("SELECT 1") == "row"

    assert query.await_count == 2
    another.assert_not_called()
    assert BaseData.db_connection is pool


async def test_a_single_value_is_retried_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = create_base_pool(host="127.0.0.1")
    query = AsyncMock(
        side_effect=[asyncpg.ConnectionDoesNotExistError("gone"), 41]
    )
    monkeypatch.setattr(asyncpg.Pool, "fetchval", query)
    monkeypatch.setattr(
        backend.base_pg, "asyncio", SimpleNamespace(sleep=AsyncMock())
    )

    assert await pool.fetchval("SELECT COUNT(*) FROM tickets") == 41

    assert query.await_count == 2


@pytest.mark.parametrize("blacklist", [PERMANENT, MISC])
def test_adding_to_a_blacklist_may_run_twice(blacklist: Blacklist) -> None:
    # The connection can be lost after the row is written: the second try
    # must not fail on the row of the first.
    assert blacklist.add.endswith("ON CONFLICT DO NOTHING")


async def test_a_second_lost_connection_is_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = create_base_pool(host="127.0.0.1")
    query = AsyncMock(side_effect=asyncpg.ConnectionDoesNotExistError("gone"))
    monkeypatch.setattr(asyncpg.Pool, "execute", query)
    monkeypatch.setattr(
        backend.base_pg, "asyncio", SimpleNamespace(sleep=AsyncMock())
    )

    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await pool.execute("SELECT 1")

    assert query.await_count == 2


async def test_a_misspelled_setting_stops_the_connection() -> None:
    with pytest.raises(
        asyncpg.exceptions.ClientConfigurationError, match="sslmode"
    ):
        await create_base_pool(host="127.0.0.1", port=1, ssl="on")
