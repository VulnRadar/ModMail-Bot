"""The owner's screens: blacklists, the control panel and cooldowns."""

import logging
import operator
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from backend.base_db import BaseData
from cogs.commands.owner import OwnerCommands
from core.config import (
    APPEAL_URL,
    BLACKLIST_LOG_CHANNEL,
    LOG_CHANNEL,
    OWNER_IDS,
    RELOAD_CHANNEL,
    BotData,
)
from core.cooldown import COOLDOWN_TEXTS, CoolDown
from core.functions.owner_cmds import control_panel_text
from core.ui.paginator import Paginator
from core.views import owner_views
from tests.conftest import text_of
from tests.helpers import forbidden, within_limits
from tests.ui_helpers import accent, interaction, shown

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

OWNER = 1
MISC_UNBLOCKED = (
    "You have been unblacklisted and can now send suggestions/bug reports."
)
INVALID = (
    "Invalid Action\nThe action must be either `blacklist` or `unblacklist`."
)
TARGET = 777
RED = 0xFF0000
GREEN = 0x00FF00
BLURPLE = 0x5865F2
COGS = ["Alpha Commands", "Beta Commands", "Gamma Handler"]
LISTS = ["perm", "misc"]
TITLES = {"perm": "Permanently ", "misc": "Misc "}
HIDDEN_LINK = "[safe](https://evil.example) @everyone "


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    db = MagicMock()
    db.fetchrow = AsyncMock(return_value=None)
    db.fetch = AsyncMock(return_value=[])
    db.execute = AsyncMock()
    monkeypatch.setattr(BaseData, "db_connection", db)
    return db


STATEMENTS = {
    "perm": (
        (
            "INSERT INTO perm_blacklist (user_id, reason) VALUES ($1, $2) "
            "ON CONFLICT DO NOTHING"
        ),
        "DELETE FROM perm_blacklist WHERE user_id = $1",
        "SELECT user_id, reason FROM perm_blacklist",
    ),
    "misc": (
        (
            "INSERT INTO misc_blacklist (user_id, reason) VALUES ($1, $2) "
            "ON CONFLICT DO NOTHING"
        ),
        "DELETE FROM misc_blacklist WHERE user_id = $1",
        "SELECT user_id, reason FROM misc_blacklist",
    ),
}


def _command() -> MagicMock:
    item = interaction(OWNER)
    item.client.owner_ids = {OWNER}
    item.user.display_avatar.url = "https://cdn.example/owner.png"
    item.user.mention = f"<@{OWNER}>"
    item.user.name = "the_owner"
    item.user.display_name = "The Owner"
    item.delete_original_response = AsyncMock()
    item.edit_original_response = AsyncMock()
    return item


def _target() -> MagicMock:
    person = MagicMock(spec=discord.User)
    person.id = TARGET
    person.name = "bad_user"
    person.send = AsyncMock()
    return person


def _cog() -> OwnerCommands:
    client = MagicMock()
    client.user.name = "ModMail"
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock()
    client.get_channel.return_value = channel
    return OwnerCommands(client)


async def _invoke(
    cog: OwnerCommands, name: str, item: MagicMock, *args: object
) -> None:
    command = OwnerCommands.owner_cmds.get_command(name)
    assert isinstance(command, app_commands.Command)
    callback = cast("Callable[..., Awaitable[None]]", command.callback)
    await callback(cog, item, *args)


def _client(cog: OwnerCommands) -> MagicMock:
    return cast("MagicMock", cog.bot)


async def _run(cog: OwnerCommands, name: str, *args: object) -> MagicMock:
    item = _command()
    item.client = cog.bot
    _client(cog).owner_ids = {OWNER}
    await _invoke(cog, name, item, *args)
    return item


def _logged(cog: OwnerCommands) -> AsyncMock:
    return cast("AsyncMock", _client(cog).get_channel.return_value.send)


@pytest.mark.parametrize("kind", LISTS)
async def test_blacklisting_tells_everyone_concerned(
    kind: str, database: MagicMock
) -> None:
    cog, person = _cog(), _target()

    item = await _run(
        cog, f"{kind}-blacklist", "BlackList", person, HIDDEN_LINK
    )

    assert database.execute.await_args is not None
    assert database.execute.await_args.args == (
        STATEMENTS[kind][0],
        TARGET,
        HIDDEN_LINK,
    )
    title = f"{TITLES[kind]}Blacklisted"
    told = shown(person.send.await_args)
    assert told.startswith(f"### \N{CROSS MARK} {title}\nYou have been ")
    for part in ("**Reason**", APPEAL_URL, BotData.SUPPORT_SERVER):
        assert part in told
    assert ("**Decision**" in told) is (kind == "perm")
    assert ("ModMail." in told) is (kind == "perm")
    assert accent(person.send.await_args) == RED
    post = shown(_logged(cog).await_args)
    assert post.startswith(f"**someone**\n### {title}\n")
    assert (
        f"**bad\\_user** ({TARGET}) has been **blacklisted**.\n\n**Reason**\n"
    ) in post
    assert accent(_logged(cog).await_args) == BLURPLE
    _client(cog).get_channel.assert_called_once_with(BLACKLIST_LOG_CHANNEL)
    answer = item.followup.send.await_args
    assert shown(answer) == (
        f"### \N{WHITE HEAVY CHECK MARK} {title}\n"
        "**bad\\_user** has been **blacklisted**."
    )
    assert accent(answer) == GREEN
    assert answer.kwargs["ephemeral"] is True
    item.response.defer.assert_awaited_once_with(ephemeral=True)
    for text in (told, post):
        assert "](https://evil.example)" not in text


@pytest.mark.parametrize("kind", LISTS)
async def test_unblacklisting_tells_everyone_concerned(
    kind: str, database: MagicMock
) -> None:
    database.fetchrow.return_value = {"user_id": TARGET}
    cog, person = _cog(), _target()

    item = await _run(cog, f"{kind}-blacklist", "unblacklist", person, "sorry")

    database.execute.assert_awaited_once_with(STATEMENTS[kind][1], TARGET)
    title = f"{TITLES[kind]}Unblacklisted"
    told = shown(person.send.await_args)
    assert told.startswith(f"### \N{WHITE HEAVY CHECK MARK} {title}\n")
    assert told.endswith("**Reason**\nsorry")
    expected = (
        "You have been unblacklisted from using ModMail!"
        if kind == "perm"
        else MISC_UNBLOCKED
    )
    assert expected in told
    assert "has been **unblacklisted**." in shown(_logged(cog).await_args)
    assert shown(item.followup.send.await_args) == (
        f"### \N{WHITE HEAVY CHECK MARK} {title}\n"
        "**bad\\_user** has been **unblacklisted**."
    )


@pytest.mark.parametrize("kind", LISTS)
@pytest.mark.parametrize(
    ("action", "found", "expected"),
    [
        ("blacklist", True, "Error\n**bad\\_user** is already blacklisted."),
        ("unblacklist", False, "Error\n**bad\\_user** is not blacklisted."),
        (
            "ban",
            False,
            INVALID,
        ),
    ],
)
async def test_a_blacklist_refusal_changes_nothing(
    kind: str,
    action: str,
    found: bool,
    expected: str,
    database: MagicMock,
) -> None:
    database.fetchrow.return_value = {"user_id": TARGET} if found else None
    cog, person = _cog(), _target()

    item = await _run(cog, f"{kind}-blacklist", action, person, "r")

    assert shown(item.followup.send.await_args) == (
        f"### \N{CROSS MARK} {expected}"
    )
    assert item.followup.send.await_args.kwargs["ephemeral"] is True
    item.response.defer.assert_awaited_once_with(ephemeral=True)
    database.execute.assert_not_awaited()
    person.send.assert_not_awaited()
    _logged(cog).assert_not_awaited()


@pytest.mark.parametrize("kind", LISTS)
async def test_owners_cannot_be_blacklisted(
    kind: str, database: MagicMock
) -> None:
    person = _target()
    person.id = next(iter(OWNER_IDS))

    item = await _run(_cog(), f"{kind}-blacklist", "blacklist", person, "r")

    assert shown(item.followup.send.await_args).endswith(
        "Owners cannot be blacklisted."
    )
    database.fetchrow.assert_not_awaited()
    database.execute.assert_not_awaited()


@pytest.mark.parametrize("kind", LISTS)
@pytest.mark.parametrize("action", ["blacklist", "unblacklist"])
async def test_a_huge_reason_and_closed_dms_do_not_stop_it(
    kind: str, action: str, database: MagicMock
) -> None:
    if action == "unblacklist":
        database.fetchrow.return_value = {"user_id": TARGET}
    cog, person = _cog(), _target()
    person.send.side_effect = forbidden()

    item = await _run(cog, f"{kind}-blacklist", action, person, "](" * 3000)

    shown(person.send.await_args)
    assert "](" not in shown(_logged(cog).await_args)
    assert shown(item.followup.send.await_args)


@pytest.mark.parametrize(
    ("kind", "title", "text"),
    [
        (
            "perm",
            "No Perm Blacklisted Users",
            "There are no perm blacklisted users.",
        ),
        (
            "misc",
            "No Blacklisted Users",
            "There are no misc blacklisted users.",
        ),
    ],
)
async def test_an_empty_blacklist_says_so(
    kind: str, title: str, text: str, database: MagicMock
) -> None:
    item = await _run(_cog(), f"{kind}-blacklisted")

    assert shown(item.followup.send.await_args) == (
        f"### \N{CROSS MARK} {title}\n{text}"
    )
    assert item.followup.send.await_args.kwargs["ephemeral"] is True
    item.response.defer.assert_awaited_once_with(ephemeral=True)
    database.fetch.assert_awaited_once_with(STATEMENTS[kind][2])


async def _listed(
    kind: str, database: MagicMock, reasons: list[str]
) -> list[str]:
    database.fetch.return_value = [
        {"user_id": number, "reason": reason}
        for number, reason in enumerate(reasons)
    ]
    cog = _cog()
    user = MagicMock()
    user.name = "a_name"

    async def fetch_user(number: int) -> MagicMock:
        if number == 1:
            raise forbidden()
        return user

    _client(cog).fetch_user = fetch_user
    item = await _run(cog, f"{kind}-blacklisted")
    paginator = item.followup.send.await_args.kwargs["view"]
    assert isinstance(paginator, Paginator)
    assert item.followup.send.await_args.kwargs["ephemeral"] is True
    item.response.defer.assert_awaited_once_with(ephemeral=True)
    pages: list[str] = []
    for number in range(len(paginator.pages)):
        paginator.current_page = number
        press = interaction()
        await paginator.show(press)
        pages.append(shown(press.edit_original_response.await_args))
    return pages


@pytest.mark.parametrize(
    ("kind", "title"),
    [("perm", "Perm Blacklisted Users"), ("misc", "Misc Blacklisted Users")],
)
async def test_a_blacklist_is_listed_ten_to_a_page(
    kind: str, title: str, database: MagicMock
) -> None:
    pages = await _listed(kind, database, [HIDDEN_LINK] * 23)

    assert [page.count("**ID**") for page in pages] == [10, 10, 3]
    assert all(page.startswith(f"### {title}\n") for page in pages)
    assert "**a\\_name**\n**ID**: 0\n**Reason**: " in pages[0]
    assert "**Unknown**\n**ID**: 1\n" in pages[0]
    assert "](" not in "".join(pages)


async def test_long_reasons_take_more_pages_and_all_users_are_listed(
    database: MagicMock,
) -> None:
    pages = await _listed("perm", database, ["x" * 6000] * 23)

    assert sum(page.count("**ID**") for page in pages) == 23
    assert len(pages) > 3
    # As much of a reason as one field of the old list held.
    assert "x" * 1000 in pages[0]
    assert "x" * 1025 not in pages[0]


async def test_sequences_are_reset_in_public(database: MagicMock) -> None:
    item = await _run(_cog(), "reset-sequences")

    database.execute.assert_awaited_once()
    sent = item.followup.send.await_args
    assert shown(sent) == "Sequences have been reset successfully."
    assert not sent.kwargs.get("ephemeral", False)
    item.delete_original_response.assert_not_awaited()


async def test_a_failed_reset_is_private_and_logged_without_the_error(
    database: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    database.execute.side_effect = RuntimeError("relation secret_table")
    order: list[str] = []
    item = _command()
    item.delete_original_response.side_effect = lambda: order.append("delete")
    item.followup.send.side_effect = lambda **_: order.append("send")

    await _invoke(_cog(), "reset-sequences", item)

    # The public loading message goes first, or the answer would fill it.
    assert order == ["delete", "send"]
    sent = item.followup.send.await_args
    assert sent.kwargs["ephemeral"] is True
    assert shown(sent) == "An error occurred while resetting sequences."
    assert accent(sent) == RED
    assert "relation secret_table" in caplog.text
    assert caplog.records[-1].levelno == logging.ERROR


def _bot(monkeypatch: pytest.MonkeyPatch, *loaded: str) -> MagicMock:
    monkeypatch.setattr("core.views.owner_views.ALL_COGS", COGS)
    monkeypatch.setattr("core.functions.owner_cmds.ALL_COGS", COGS)
    client = MagicMock()
    client.cogs = dict.fromkeys([*loaded, "Owner Commands"])
    client.close = AsyncMock()
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock()
    client.get_channel.return_value = channel
    return client


def _labels(view: discord.ui.LayoutView) -> list[list[str]]:
    return [
        [str(getattr(b, "label", "")) for b in row.children]
        for row in view.walk_children()
        if isinstance(row, discord.ui.ActionRow)
    ]


async def test_the_control_panel_looks_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _bot(monkeypatch, "Alpha Commands")
    cog = OwnerCommands(client)

    item = await _run(cog, "control-panel")

    sent = item.response.send_message.await_args
    assert not sent.kwargs.get("ephemeral", False)
    assert shown(sent) == (
        "### Control Panel\n"
        "**Loaded Cogs (`2`)**\n"
        "```diff\n+Alpha Commands\n+Owner Commands\n```\n"
        "**Unloaded Cogs (`2`)**\n"
        "```diff\n- Beta Commands\nGamma Handler\n```"
    )
    view = sent.kwargs["view"]
    assert _labels(view) == [
        ["Sync Commands", "Current Logs", "All Bot Logs"],
        ["Load Cog", "Unload Cog", "Reload Cog"],
        ["Load All Cogs", "Unload All Cogs", "Reload All Cogs"],
        ["Restart Bot", "Shutdown Bot"],
    ]
    assert view.timeout == 180
    assert view.message is item.original_response.return_value
    assert await view.interaction_check(interaction(OWNER))
    assert not await view.interaction_check(interaction(2))


async def test_the_panel_outlives_the_command_that_opened_it() -> None:
    # The command's own reply can be edited for 15 minutes only. The message
    # a press carries is edited with the bot's login, which does not expire.
    panel = owner_views.ControlPanelView(MagicMock(), OWNER, "x")
    panel.message = reply = MagicMock()
    stranger = interaction(OWNER + 1)

    assert not await panel.interaction_check(stranger)
    assert panel.message is reply

    press = interaction(OWNER)
    assert await panel.interaction_check(press)
    assert panel.message is press.message


async def test_a_refreshed_panel_keeps_its_buttons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _bot(monkeypatch, "Alpha Commands")
    panel = owner_views.ControlPanelView(client, OWNER, "old")
    panel.message = MagicMock()
    panel.message.edit = AsyncMock()

    await panel.refresh()

    edit = panel.message.edit.await_args
    assert edit.kwargs["view"] is panel
    text = shown(edit)
    assert text.startswith("### Control Panel\n**Loaded Commands (`1`)**\n")
    assert "```diff\n-Beta Commands\n```" in text
    assert "**Unloaded Handlers (`1`)**" in text
    assert "```fix\n*Owner Commands\n```" in text
    assert len(_labels(panel)) == 4


def test_very_long_cog_lists_still_fit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = [
        f"Number {n} {kind}"
        for n in range(400)
        for kind in ("Commands", "Handler")
    ]
    monkeypatch.setattr("core.functions.owner_cmds.ALL_COGS", names)
    client = MagicMock()
    client.cogs = dict.fromkeys(names[::2])

    view = owner_views.ControlPanelView(client, 1, control_panel_text(client))

    within_limits(view)
    assert text_of(view).count("```") % 2 == 0
    assert "**Unloaded Handlers (`400`)**" in text_of(view)


async def test_a_dropdown_load_reports_and_refreshes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _bot(monkeypatch)
    panel = owner_views.ControlPanelView(client, OWNER, "old")
    panel.refresh = AsyncMock()
    opened = _command()

    await panel.load_cog(opened)

    sent = opened.response.send_message.await_args
    assert sent.kwargs["ephemeral"] is True
    assert shown(sent) == "Select a cog you want to load..."
    view = sent.kwargs["view"]
    (menu,) = [
        i
        for i in view.walk_children()
        if isinstance(i, owner_views.CogDropdown)
    ]
    assert menu.placeholder == "Choose a cog to load (1-3)..."
    menu.cog_manager.load_cog = AsyncMock(return_value=(True, "Loaded."))
    monkeypatch.setattr(
        discord.ui.Select, "values", property(lambda _: ["Beta Commands"])
    )
    press = _command()

    await menu.callback(press)

    opened.delete_original_response.assert_awaited_once()
    progress = press.response.send_message.await_args
    assert progress.kwargs["ephemeral"] is True
    assert shown(progress) == (
        "### Loading Beta Commands...\nPlease wait while the cog is loaded."
    )
    assert shown(press.edit_original_response.await_args) == (
        "### Load Successful\nLoaded."
    )
    notice = client.get_channel.return_value.send.await_args
    client.get_channel.assert_called_with(RELOAD_CHANNEL)
    text = shown(notice)
    assert text.startswith("**The Owner**\n### Cog Load Requested\n")
    assert (
        f"**Cog**\n`Beta Commands`\n**User**\n<@{OWNER}>\n**ID**\n{OWNER}\n"
        "**Username**\nthe\\_owner"
    ) in text
    panel.refresh.assert_awaited_once()


async def test_a_failed_cog_operation_with_a_long_error_fits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _bot(monkeypatch)
    panel = owner_views.ControlPanelView(client, OWNER, "old")
    panel.refresh = AsyncMock()
    panel.cog_manager.bulk_operation = AsyncMock(
        return_value=(False, "e" * 9000, 0)
    )
    press = _command()

    await panel.load_all_cogs(press)

    assert shown(press.response.send_message.await_args) == (
        "### Loading Cogs...\nPlease wait while all cogs are loaded."
    )
    result = press.edit_original_response.await_args
    assert shown(result).startswith("### \N{CROSS MARK} Bulk Load Failed\n")
    assert "All Cogs Load Requested" in shown(
        client.get_channel.return_value.send.await_args
    )
    panel.refresh.assert_not_awaited()


async def test_more_cogs_than_one_message_holds_still_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = [f"Cog {n}" for n in range(600)]
    monkeypatch.setattr("core.views.owner_views.ALL_COGS", names)
    client = MagicMock()
    client.cogs = {}

    view = owner_views.CogDropdownView(client, MagicMock(), "load")

    within_limits(view)


@pytest.mark.parametrize(
    ("press_name", "title", "text"),
    [
        (
            "load_cog",
            "No Cogs to Load",
            "All cogs are currently loaded. There are no cogs to load.",
        ),
        (
            "unload_cog",
            "No Cogs to Unload",
            "No cogs are currently loaded. There are no cogs to unload.",
        ),
        (
            "reload_cog",
            "All Cogs Unloaded",
            "Can't reload any cogs as all cogs are currently unloaded.",
        ),
    ],
)
async def test_nothing_to_choose_is_said_in_private(
    press_name: str, title: str, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _bot(monkeypatch)
    names = COGS if press_name == "load_cog" else []
    client.cogs = dict.fromkeys(names)
    panel = owner_views.ControlPanelView(client, OWNER, "x")
    press = _command()

    await getattr(panel, press_name)(press)

    sent = press.response.send_message.await_args
    assert sent.kwargs["ephemeral"] is True
    assert shown(sent) == f"### {title}\n{text}"


async def test_a_long_sync_failure_fits_and_is_raised() -> None:
    client = MagicMock()
    client.tree.sync = AsyncMock(side_effect=RuntimeError("```" * 3000))
    panel = owner_views.ControlPanelView(client, OWNER, "x")
    press = _command()

    with pytest.raises(RuntimeError):
        await panel.sync_commands(press)

    assert "Synchronizing Commands..." in shown(
        press.response.send_message.await_args
    )
    text = shown(press.edit_original_response.await_args)
    assert text.startswith("### \N{CROSS MARK} Synchronization Failed\n```")
    assert text.endswith("```")
    assert text.count("```") == 2


@pytest.mark.parametrize(
    ("name", "verb", "done"),
    [
        ("restart_bot", "restart", "Restarting..."),
        ("shutdown_bot", "shutdown", "Shutting down..."),
    ],
)
async def test_stopping_the_bot_asks_first(
    name: str, verb: str, done: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    restart = AsyncMock()
    monkeypatch.setattr(owner_views, "restart_process", restart)
    client = _bot(monkeypatch)
    panel = owner_views.ControlPanelView(client, OWNER, "x")
    panel.message = MagicMock()
    panel.message.edit = AsyncMock()
    opened = _command()

    await getattr(panel, name)(opened)

    assert all(
        b.disabled
        for b in panel.walk_children()
        if isinstance(b, discord.ui.Button)
    )
    panel.message.edit.assert_awaited_once_with(view=panel)
    asked = opened.response.send_message.await_args
    assert asked.kwargs["ephemeral"] is True
    assert accent(asked) == RED
    assert shown(asked) == (
        "### \N{CROSS MARK} Confirmation Required\n"
        f"Are you sure you want to {verb} the bot?\n\n"
        "**What will happen next?**\n"
        f"If you continue, the bot will {verb}. This may interrupt any "
        "ongoing operations.\n\n"
        f"**Please make sure you were given permission to {verb} the bot.**\n"
        "If you're not sure, click the cancel button."
    )
    view = asked.kwargs["view"]
    assert _labels(view) == [["Continue", "Cancel"]]
    assert view.timeout is None

    press = _command()
    press.response.edit_message = AsyncMock()
    await view.cancel_action(press)

    cancelled = press.response.edit_message.await_args
    assert shown(cancelled) == (
        f"### \N{WHITE HEAVY CHECK MARK} {verb.title()} cancelled.\n"
        "You will have to re-run the control panel command again!"
    )
    client.close.assert_not_awaited()

    confirm = _command()
    confirm.response.edit_message = AsyncMock()
    await view.continue_action(confirm)

    assert done in shown(confirm.response.edit_message.await_args)
    opened.edit_original_response.assert_not_awaited()
    client.get_channel.assert_called_with(LOG_CHANNEL)
    posted = shown(client.get_channel.return_value.send.await_args)
    assert f"### Bot {verb.title()} Requested\n**User**\n" in posted
    if verb == "restart":
        restart.assert_awaited_once_with(client)
    else:
        client.close.assert_awaited_once()


async def test_the_logs_are_listed_with_a_button_each(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for number in range(12):
        (tmp_path / f"{number:02}.log").write_text("x")
    monkeypatch.setattr(owner_views, "LOG_DIR", str(tmp_path))
    panel = owner_views.ControlPanelView(MagicMock(), OWNER, "x")
    press = _command()

    await panel.all_logs(press)

    sent = press.followup.send.await_args
    assert sent.kwargs["ephemeral"] is True
    assert shown(sent).startswith("### All Bot Logs\n")
    assert shown(sent).count("Modified: Recent") == 10
    assert [len(row) for row in _labels(sent.kwargs["view"])] == [5, 5]


async def test_no_logs_are_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(owner_views, "LOG_DIR", str(tmp_path))
    panel = owner_views.ControlPanelView(MagicMock(), OWNER, "x")
    press = _command()

    await panel.all_logs(press)

    assert shown(press.followup.send.await_args) == (
        "### No Logs Available\nNo log files were found."
    )


@pytest.mark.parametrize("which", ["current", "one"])
@pytest.mark.parametrize("fails", [False, True])
async def test_a_log_is_sent_by_dm_and_answered_in_private(
    which: str,
    fails: bool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "bot.log").write_text("x")
    monkeypatch.setattr(owner_views, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(owner_views, "LOG_FILE", str(tmp_path / "bot.log"))
    press = _command()

    async def send(*, file: discord.File) -> None:
        file.close()
        if fails:
            raise OSError("n" * 9000)

    press.user.send = send
    if which == "current":
        panel = owner_views.ControlPanelView(MagicMock(), OWNER, "x")
        await panel.current_logs(press)
        good = "The log file has been sent to your DMs."
        bad = "Failed to send log file: "
    else:
        button = owner_views.LogButton("bot.log", MagicMock(), "1")
        await button.callback(press)
        good = "The log file `bot.log` has been sent to your DMs."
        bad = "Failed to send log file `bot.log`: "

    answer = press.followup.send.await_args
    assert answer.kwargs["ephemeral"] is True
    assert shown(answer).startswith(bad if fails else good)


async def test_a_cooldown_is_answered_in_private(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        CoolDown, "check", MagicMock(return_value=(False, "soon"))
    )
    monkeypatch.setattr("random.choice", operator.itemgetter(0))
    ran = AsyncMock()

    @CoolDown.cool_down(5)
    async def command(_: object, item: discord.Interaction) -> None:
        await ran(item)

    press = interaction()
    await command(None, press)

    ran.assert_not_awaited()
    sent = press.response.send_message.await_args
    assert sent.kwargs["ephemeral"] is True
    assert shown(sent) == COOLDOWN_TEXTS[0].format("soon")
    assert accent(sent) == RED
