"""The owner check and the blacklist action suggestions."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from backend.base_db import BaseData
from cogs.commands.owner import OwnerCommands
from core.config import OWNER_IDS
from core.slash import make_autocomplete, owner_only
from core.updater import ui as updater
from tests.ui_helpers import interaction, shown

OWNER = 1
STRANGER = 2
REFUSAL = "This command is owner only!"
# These two check UPDATE_OWNER_IDS themselves.
OWN_CHECK = {"update install", "update rollback"}


def _press(
    user: int, *, owners: set[int] | None, done: bool = False
) -> MagicMock:
    item = interaction(user, done=done)
    item.client.owner_ids = owners
    return item


def _guarded() -> tuple[AsyncMock, object]:
    ran = AsyncMock()

    @owner_only
    async def command(owner: object, item: discord.Interaction) -> None:
        await ran(owner, item)

    return ran, command


async def test_an_owner_gets_through() -> None:
    ran, command = _guarded()
    item = _press(OWNER, owners={OWNER})

    await command(None, item)  # pyright: ignore[reportCallIssue]

    ran.assert_awaited_once_with(None, item)
    item.response.send_message.assert_not_awaited()


async def test_the_interaction_may_be_passed_by_name() -> None:
    ran, command = _guarded()
    item = _press(OWNER, owners={OWNER})

    await command(owner=None, item=item)  # pyright: ignore[reportCallIssue]

    ran.assert_awaited_once()


@pytest.mark.parametrize(
    ("user", "owners"),
    [
        pytest.param(STRANGER, {OWNER}, id="stranger"),
        pytest.param(OWNER, set[int](), id="empty list"),
        pytest.param(OWNER, None, id="no list"),
    ],
)
@pytest.mark.parametrize("done", [False, True])
async def test_everyone_else_is_refused_in_private(
    user: int, owners: set[int] | None, done: bool
) -> None:
    ran, command = _guarded()
    item = _press(user, owners=owners, done=done)

    await command(None, item)  # pyright: ignore[reportCallIssue]

    ran.assert_not_awaited()
    send = item.followup.send if done else item.response.send_message
    send.assert_awaited_once()
    assert send.await_args.kwargs["ephemeral"] is True
    assert shown(send.await_args) == REFUSAL


async def test_without_an_interaction_nothing_runs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ran, command = _guarded()

    await command(None, MagicMock())  # pyright: ignore[reportCallIssue]

    ran.assert_not_awaited()
    assert "no interaction" in caplog.text


def _commands() -> Iterator[app_commands.Command[OwnerCommands, ..., None]]:
    for command in OwnerCommands.owner_cmds.walk_commands():
        if isinstance(command, app_commands.Command):
            yield command


GUARDED = sorted(
    command.qualified_name.removeprefix("owner ")
    for command in _commands()
    if command.qualified_name.removeprefix("owner ") not in OWN_CHECK
)


def test_the_guarded_commands_are_these() -> None:
    assert GUARDED == [
        "control-panel",
        "misc-blacklist",
        "misc-blacklisted",
        "perm-blacklist",
        "perm-blacklisted",
        "reset-sequences",
        "update check",
        "update status",
    ]


@pytest.mark.parametrize("name", GUARDED)
@pytest.mark.parametrize("owners", [OWNER_IDS, set[int]()])
async def test_each_owner_command_is_guarded(
    name: str, owners: set[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    database = MagicMock()
    monkeypatch.setattr(BaseData, "db_connection", database)
    check = AsyncMock()
    monkeypatch.setattr(updater, "check", check)
    monkeypatch.setattr(updater, "status", check)
    (command,) = [
        c for c in _commands() if c.qualified_name == f"owner {name}"
    ]
    bot = MagicMock()
    # An owner is refused too when the list is empty.
    user = STRANGER if owners else next(iter(OWNER_IDS))
    item = _press(user, owners=owners)
    extra = [MagicMock() for _ in command.parameters]

    await command.callback(OwnerCommands(bot), item, *extra)  # pyright: ignore[reportArgumentType]

    item.response.send_message.assert_awaited_once()
    assert shown(item.response.send_message.await_args) == REFUSAL
    item.response.defer.assert_not_awaited()
    assert not database.method_calls
    check.assert_not_awaited()


@pytest.mark.parametrize("name", ["perm-blacklist", "misc-blacklist"])
async def test_the_guard_keeps_the_command_options(name: str) -> None:
    command = OwnerCommands.owner_cmds.get_command(name)
    assert isinstance(command, app_commands.Command)

    options = {p.name: p for p in command.parameters}

    assert list(options) == ["action", "member", "reason"]
    assert options["action"].autocomplete is True
    assert options["member"].type is discord.AppCommandOptionType.user
    assert options["reason"].description == "The reason for the action."


@pytest.mark.parametrize(
    ("typed", "offered"),
    [
        ("", ["blacklist", "unblacklist"]),
        ("black", ["blacklist", "unblacklist"]),
        ("UnB", ["unblacklist"]),
        ("nothing", []),
    ],
)
async def test_the_action_suggestions_follow_what_was_typed(
    typed: str, offered: list[str]
) -> None:
    suggest = make_autocomplete("blacklist", "unblacklist")

    choices = await suggest(MagicMock(), typed)

    assert [c.name for c in choices] == offered
    assert [c.value for c in choices] == offered


@pytest.mark.parametrize("typed", ["", "option"])
async def test_discord_gets_at_most_25_suggestions(typed: str) -> None:
    suggest = make_autocomplete(*(f"option {n}" for n in range(40)))

    assert len(await suggest(MagicMock(), typed)) == 25
