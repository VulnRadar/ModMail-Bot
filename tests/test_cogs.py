"""Cog log lines, the control panel, the status and the command tree."""

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from backend.base_db import BaseData
from core import Bot
from core.cog import BaseCog
from core.config import APPEAL_URL, BotData
from core.extensions.status_handler import StatusHandler
from core.ui.layouts import blacklist_notice
from core.views.owner_views import CogManager
from tests.conftest import text_of
from tests.ui_helpers import interaction

SUPPORT_LINE = "direct messages. Send one for support"
COGS = {
    "ModMail Commands": "cogs.commands.modmail",
    "ModMail Handler": "cogs.workers.modmail_handler",
    "Owner Commands": "cogs.commands.owner",
}


async def test_a_cog_logs_when_it_comes_and_goes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    logger = logging.getLogger("tests.cog")

    class Example(BaseCog, name="Example Cog"):
        pass

    cog = Example(logger)
    await cog.cog_load()
    await cog.cog_unload()

    assert [(r.name, r.getMessage()) for r in caplog.records] == [
        ("tests.cog", "Example Cog has been loaded."),
        ("tests.cog", "Example Cog has been unloaded."),
    ]


async def test_the_control_panel_manages_the_cogs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setattr("core.views.owner_views.ALL_COGS", sorted(COGS))
    client = Bot(intents=discord.Intents.all())
    for path in COGS.values():
        await client.load_extension(path)
    for name in ("error_handler", "status_handler"):
        await client.load_extension(f"core.extensions.{name}")
    manager = CogManager(client)
    managed = ["ModMail Commands", "ModMail Handler"]
    try:
        # The two core cogs run, but the panel cannot touch them.
        assert {"Error Handler", "Status Handler"} <= set(client.cogs)
        assert manager.get_loaded_cogs() == managed

        caplog.clear()
        assert await manager.bulk_operation("reload") == (
            True,
            "\nSuccessfully reloaded 2 cogs.",
            2,
        )
        for name in managed:
            assert f"{name} has been unloaded." in caplog.text
            assert f"{name} has been loaded." in caplog.text

        assert (await manager.bulk_operation("unload"))[0]
        assert manager.get_unloaded_cogs() == managed

        for name in managed:
            assert await manager.load_cog(name) == (
                True,
                f"Cog `{name}` loaded successfully.",
            )
        assert manager.get_loaded_cogs() == managed
    finally:
        # What closing the bot does, which needs a connection.
        for extension in tuple(client.extensions):
            await client.unload_extension(extension)
    assert "Status Handler has been unloaded." in caplog.text
    assert "Error Handler has been unloaded." in caplog.text


def _status_bot() -> MagicMock:
    client = MagicMock()
    client.wait_until_ready = AsyncMock()
    client.change_presence = AsyncMock()
    return client


async def test_the_status_rotates_through_two_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _status_bot()
    cog = StatusHandler(client)
    version = f"version {BotData.VERSION}"

    for _ in range(3):
        await cog.status_task.coro(cog)
    monkeypatch.setattr(BotData, "VERSION", "9.9.9")
    for _ in range(2):
        await cog.status_task.coro(cog)

    shown = [
        call.kwargs["activity"]
        for call in client.change_presence.await_args_list
    ]
    assert {a.type for a in shown} == {discord.ActivityType.listening}
    # The lines are gathered again only after the last one was shown.
    assert [a.name for a in shown] == [
        version,
        SUPPORT_LINE,
        version,
        SUPPORT_LINE,
        "version 9.9.9",
    ]
    assert client.wait_until_ready.await_count == 5


async def test_the_status_changes_every_600_seconds_while_loaded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    client = _status_bot()
    client.wait_until_ready = AsyncMock(side_effect=asyncio.Event().wait)
    cog = StatusHandler(client)
    assert cog.qualified_name == "Status Handler"
    assert cog.status_task.seconds == 600

    await cog.cog_load()
    task = cog.status_task.get_task()
    assert cog.status_task.is_running()
    await cog.cog_unload()
    assert task is not None
    await asyncio.gather(task, return_exceptions=True)

    assert not cog.status_task.is_running()
    assert "Status Handler has been loaded." in caplog.text
    assert "Status Handler has been unloaded." in caplog.text


def _database(monkeypatch: pytest.MonkeyPatch, *, blacklisted: bool) -> None:
    database = MagicMock()
    database.fetchrow = AsyncMock(
        return_value={"user_id": 1} if blacklisted else None
    )
    monkeypatch.setattr(BaseData, "db_connection", database)


async def _checked(
    kind: discord.InteractionType, *, done: bool = False
) -> tuple[bool, MagicMock]:
    client = Bot(intents=discord.Intents.all())
    assert isinstance(client.tree, app_commands.CommandTree)
    item = interaction(done=done)
    item.type = kind
    return await client.tree.interaction_check(item), item


async def test_a_user_in_good_standing_may_use_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _database(monkeypatch, blacklisted=False)

    allowed, item = await _checked(discord.InteractionType.application_command)

    assert allowed
    item.response.send_message.assert_not_awaited()


async def test_a_blacklisted_user_is_told_and_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _database(monkeypatch, blacklisted=True)

    allowed, item = await _checked(discord.InteractionType.application_command)

    assert not allowed
    sent = item.response.send_message.await_args.kwargs
    assert sent["ephemeral"] is True
    assert "embed" not in sent
    # The same notice a direct message gets.
    assert sent["view"].to_components() == blacklist_notice().to_components()
    text = text_of(sent["view"])
    assert "You are blacklisted from using this bot." in text
    assert APPEAL_URL in text
    assert BotData.SUPPORT_SERVER in text


@pytest.mark.parametrize(
    ("kind", "done", "allowed"),
    [
        (discord.InteractionType.autocomplete, False, True),
        (discord.InteractionType.application_command, True, False),
    ],
)
async def test_the_blacklist_check_never_answers_these(
    kind: discord.InteractionType,
    done: bool,
    allowed: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _database(monkeypatch, blacklisted=True)

    got, item = await _checked(kind, done=done)

    assert got is allowed
    item.response.send_message.assert_not_awaited()
