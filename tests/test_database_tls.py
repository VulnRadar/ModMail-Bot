"""The setting for encrypting the database connection reaches every pool."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
import discord.utils
import pytest

import backend.base_pg
import core.utils
from backend.base_db import BaseData
from backend.base_pg import create_base_pool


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


async def test_a_reconnect_keeps_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = create_base_pool(host="127.0.0.1", ssl="verify-full")
    query = AsyncMock(
        side_effect=[asyncpg.ConnectionDoesNotExistError("gone"), None]
    )
    monkeypatch.setattr(asyncpg.Pool, "fetchrow", query)
    again = AsyncMock(return_value=MagicMock())
    monkeypatch.setattr(backend.base_pg, "create_base_pool", again)
    # Only this module's wait, never the event loop's own.
    monkeypatch.setattr(
        backend.base_pg, "asyncio", SimpleNamespace(sleep=AsyncMock())
    )
    monkeypatch.setattr(BaseData, "db_connection", pool)

    await pool.fetchrow("SELECT 1")

    assert again.await_args is not None
    assert again.await_args.kwargs["ssl"] == "verify-full"


async def test_a_misspelled_setting_stops_the_connection() -> None:
    with pytest.raises(
        asyncpg.exceptions.ClientConfigurationError, match="sslmode"
    ):
        await create_base_pool(host="127.0.0.1", port=1, ssl="on")
