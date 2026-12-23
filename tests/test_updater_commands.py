"""Who may update, what they are told and what gets logged."""

from pathlib import Path
from typing import Any, final
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from cogs.commands.owner import OwnerCommands
from core import Bot
from core.config import (
    SYNC_GUILD_ID,
    UPDATE_CHECK_ON_START,
    UPDATE_OWNER_IDS,
    UPDATE_SIGNERS,
    BotData,
)
from core.updater import UpdateError, flow, ui
from tests.launcher_helpers import add_release, set_state
from tests.ui_helpers import shown

OWNER = 418941954252996609
OTHER_OWNER = 705580703818973244
STRANGER = 12345
TOKEN = "not-a-real-token"  # noqa: S105 (not a real token)

RELEASE = flow.Release(
    flow.Manifest("99.0.0", "modmail-99.0.0.zip", "0" * 64, 1, 1), 1
)


@final
class Panel:
    """A bot, its log channel and the updater's slow parts."""

    def __init__(self, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Run as under the launcher unless a test says otherwise."""
        self.home = home
        self.channel = MagicMock(spec=discord.TextChannel)
        self.channel.send = AsyncMock()
        self.bot = MagicMock()
        self.bot.get_channel.return_value = self.channel
        self.bot.close = AsyncMock()
        self.bot.exit_code = 0
        self.bot.owner_ids = {OWNER, OTHER_OWNER}
        self.order: list[str] = []
        self.find = AsyncMock(
            return_value=RELEASE,
            side_effect=lambda *_: self.order.append("network") or RELEASE,
        )
        self.install = AsyncMock()
        self.rollback = AsyncMock()
        monkeypatch.setattr(flow, "find_update", self.find)
        monkeypatch.setattr(flow, "install", self.install)
        monkeypatch.setattr(flow, "rollback", self.rollback)
        monkeypatch.setattr(ui, "UPDATE_OWNER_IDS", {OWNER})
        monkeypatch.setattr(ui, "UPDATE_SIGNERS", ("ssh-ed25519 AAAA",))
        monkeypatch.setenv("MODMAIL_HOME", str(home))
        monkeypatch.setenv("MODMAIL_LAUNCHER", "1")
        monkeypatch.setenv("GITHUB_UPDATE_TOKEN", TOKEN)

    def interaction(self, user: int = OWNER) -> MagicMock:
        """Build a command or button press by this user."""
        item = MagicMock(spec=discord.Interaction)
        item.user = MagicMock()
        item.user.id = user
        item.user.mention = f"<@{user}>"
        item.client = self.bot
        item.response = MagicMock()
        item.response.defer = AsyncMock(
            side_effect=lambda **_: self.order.append("defer")
        )
        item.response.send_message = AsyncMock()
        item.response.edit_message = AsyncMock()
        item.followup = MagicMock()
        item.followup.send = AsyncMock()
        item.edit_original_response = AsyncMock()
        return item

    def logged(self) -> str:
        """Join everything posted to the log channel."""
        return " ".join(map(shown, self.channel.send.await_args_list))


@pytest.fixture
def panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Panel:
    return Panel(tmp_path, monkeypatch)


def _replies(interaction: MagicMock) -> str:
    """Join every reply, checking that each one is private."""
    texts: list[str] = []
    for send in (
        interaction.response.send_message,
        interaction.followup.send,
    ):
        for call in send.await_args_list:
            assert call.kwargs["ephemeral"] is True
            texts.append(shown(call))
    for edit in (
        interaction.response.edit_message,
        interaction.edit_original_response,
    ):
        texts += map(shown, edit.await_args_list)
    return " ".join(texts)


def _view(interaction: MagicMock) -> ui.ConfirmView:
    view = interaction.followup.send.await_args.kwargs["view"]
    assert isinstance(view, ui.ConfirmView)
    return view


async def _press(view: ui.ConfirmView, label: str, who: MagicMock) -> None:
    (button,) = [
        item
        for item in view.walk_children()
        if isinstance(item, discord.ui.Button) and item.label == label
    ]
    if await view.interaction_check(who):
        await button.callback(who)


def test_updating_is_off_until_a_key_is_added() -> None:
    assert UPDATE_SIGNERS == ()
    assert {OWNER} == UPDATE_OWNER_IDS
    assert UPDATE_CHECK_ON_START is False


def test_the_commands_sit_in_the_owner_group() -> None:
    update = OwnerCommands.owner_cmds.get_command("update")

    assert isinstance(update, app_commands.Group)
    assert {command.name for command in update.commands} == {
        "check",
        "install",
        "rollback",
        "status",
    }


async def test_discord_gets_a_group_inside_the_owner_group() -> None:
    client = Bot(intents=discord.Intents.all())
    await client.add_cog(OwnerCommands(client))
    owner = client.tree.get_command(
        "owner", guild=discord.Object(SYNC_GUILD_ID)
    )
    assert isinstance(owner, app_commands.Group)

    options = owner.to_dict(client.tree)["options"]

    (update,) = [item for item in options if item["name"] == "update"]
    assert (
        update["type"] == discord.AppCommandOptionType.subcommand_group.value
    )
    assert {
        item["name"]: item["description"] for item in update["options"]
    } == {
        "check": "Check for a newer release.",
        "install": "Install the latest release, after a confirmation.",
        "rollback": "Go back to the previous version, after a confirmation.",
        "status": "Show the running version and the update setup.",
    }
    assert all(not item["options"] for item in update["options"])


@pytest.mark.parametrize("name", ["check", "install", "rollback", "status"])
async def test_each_command_reaches_its_handler(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    handler = AsyncMock()
    monkeypatch.setattr(ui, name, handler)
    update = OwnerCommands.owner_cmds.get_command("update")
    assert isinstance(update, app_commands.Group)
    command = update.get_command(name)
    assert isinstance(command, app_commands.Command)
    cog = OwnerCommands(panel.bot)
    interaction = panel.interaction()

    await command.callback(cog, interaction)  # pyright: ignore[reportArgumentType]  # unbound here

    handler.assert_awaited_once_with(panel.bot, interaction)


@pytest.mark.parametrize("name", ["check", "status"])
async def test_check_and_status_are_for_owners_only(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    handler = AsyncMock()
    monkeypatch.setattr(ui, name, handler)
    update = OwnerCommands.owner_cmds.get_command("update")
    assert isinstance(update, app_commands.Group)
    command = update.get_command(name)
    assert isinstance(command, app_commands.Command)
    cog = OwnerCommands(panel.bot)

    await command.callback(cog, panel.interaction(STRANGER))  # pyright: ignore[reportArgumentType]  # unbound here
    handler.assert_not_awaited()

    await command.callback(cog, panel.interaction(OTHER_OWNER))  # pyright: ignore[reportArgumentType]  # unbound here
    handler.assert_awaited_once()


@pytest.mark.parametrize("action", ["install", "rollback"])
async def test_changes_are_for_update_owners_only(
    panel: Panel, action: str
) -> None:
    interaction = panel.interaction(OTHER_OWNER)

    await getattr(ui, action)(panel.bot, interaction)

    assert "UPDATE_OWNER_IDS" in _replies(interaction)
    assert "Nothing was changed" in _replies(interaction)
    assert "view" not in str(interaction.followup.send.await_args)
    assert f"<@{OTHER_OWNER}>" in panel.logged()
    panel.find.assert_not_awaited()


@pytest.mark.parametrize("action", ["install", "rollback"])
async def test_changes_need_the_launcher(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    monkeypatch.delenv("MODMAIL_LAUNCHER")
    interaction = panel.interaction()

    await getattr(ui, action)(panel.bot, interaction)

    shown = _replies(interaction)
    assert "App py file" in shown
    assert "launcher.py" in shown
    assert "Nothing was changed" in shown
    assert panel.order == ["defer"]
    assert panel.logged()


async def test_check_works_without_the_launcher(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MODMAIL_LAUNCHER")
    monkeypatch.delenv("MODMAIL_HOME")
    interaction = panel.interaction()

    await ui.check(panel.bot, interaction)

    assert "99.0.0" in _replies(interaction)
    assert panel.order == ["defer", "network"]
    interaction.response.defer.assert_awaited_once_with(
        ephemeral=True, thinking=True
    )
    assert "check" in panel.logged()
    panel.find.assert_awaited_once_with(
        TOKEN, ("ssh-ed25519 AAAA",), BotData.VERSION
    )


async def test_check_says_when_there_is_nothing_new(panel: Panel) -> None:
    panel.find.side_effect = None
    panel.find.return_value = None
    interaction = panel.interaction()

    await ui.check(panel.bot, interaction)

    assert "newest" in _replies(interaction)


@pytest.mark.parametrize("action", ["check", "install"])
async def test_a_failure_says_what_happened_and_that_nothing_changed(
    panel: Panel, action: str
) -> None:
    panel.find.side_effect = UpdateError("GitHub refused. Do the thing.")
    interaction = panel.interaction()

    await getattr(ui, action)(panel.bot, interaction)

    shown = _replies(interaction)
    assert "GitHub refused. Do the thing." in shown
    assert "Nothing was changed" in shown
    assert "GitHub refused" in panel.logged()
    panel.install.assert_not_awaited()


async def test_install_waits_for_the_button(panel: Panel) -> None:
    interaction = panel.interaction()

    await ui.install(panel.bot, interaction)

    assert "99.0.0" in _replies(interaction)
    assert _view(interaction)
    panel.install.assert_not_awaited()
    panel.bot.close.assert_not_awaited()
    assert "99.0.0" in panel.logged()


async def test_install_says_when_there_is_nothing_new(panel: Panel) -> None:
    panel.find.side_effect = None
    panel.find.return_value = None
    interaction = panel.interaction()

    await ui.install(panel.bot, interaction)

    assert "newest" in _replies(interaction)
    sent = interaction.followup.send.await_args.kwargs["view"]
    assert not isinstance(sent, ui.ConfirmView)


async def test_only_the_requester_may_confirm(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ui, "UPDATE_OWNER_IDS", {OWNER, OTHER_OWNER})
    interaction = panel.interaction()
    await ui.install(panel.bot, interaction)
    other = panel.interaction(OTHER_OWNER)

    await _press(_view(interaction), "Install", other)

    assert "not for you" in _replies(other)
    panel.install.assert_not_awaited()


async def test_a_requester_who_lost_the_right_cannot_confirm(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction = panel.interaction()
    await ui.install(panel.bot, interaction)
    monkeypatch.setattr(ui, "UPDATE_OWNER_IDS", set[int]())
    press = panel.interaction()

    await _press(_view(interaction), "Install", press)

    assert _replies(press)
    panel.install.assert_not_awaited()


async def test_confirming_installs_and_restarts_through_the_launcher(
    panel: Panel,
) -> None:
    interaction = panel.interaction()
    await ui.install(panel.bot, interaction)
    view = _view(interaction)
    press = panel.interaction()

    await _press(view, "Install", press)
    await _press(view, "Install", panel.interaction())

    panel.install.assert_awaited_once_with(panel.home, RELEASE, TOKEN, 1)
    assert panel.bot.exit_code == 75
    panel.bot.close.assert_awaited_once()
    assert "restart" in _replies(press).lower()
    assert "confirmed" in panel.logged()
    assert "restart" in panel.logged().lower()
    # The buttons are gone.
    working = press.response.edit_message.await_args.kwargs["view"]
    assert not any(
        isinstance(item, discord.ui.Button) for item in working.walk_children()
    )


async def test_a_failed_install_keeps_running(panel: Panel) -> None:
    panel.install.side_effect = UpdateError(
        f"pip failed. Try again. No space in {panel.home}."
    )
    interaction = panel.interaction()
    await ui.install(panel.bot, interaction)
    press = panel.interaction()

    await _press(_view(interaction), "Install", press)

    assert "pip failed. Try again." in _replies(press)
    assert "Nothing was changed" in _replies(press)
    assert "pip failed" in panel.logged()
    assert str(panel.home) not in _replies(press) + panel.logged()
    assert panel.bot.exit_code == 0
    panel.bot.close.assert_not_awaited()


async def test_an_installed_update_restarts_even_if_notices_fail(
    panel: Panel,
) -> None:
    interaction = panel.interaction()
    await ui.install(panel.bot, interaction)
    press = panel.interaction()
    lost = discord.HTTPException(MagicMock(status=500), "lost")
    press.edit_original_response.side_effect = lost
    panel.channel.send.side_effect = lost

    await _press(_view(interaction), "Install", press)

    assert panel.bot.exit_code == 75
    panel.bot.close.assert_awaited_once()


async def test_cancelling_changes_nothing(panel: Panel) -> None:
    interaction = panel.interaction()
    await ui.install(panel.bot, interaction)
    view = _view(interaction)
    press = panel.interaction()

    await _press(view, "Cancel", press)
    await _press(view, "Install", panel.interaction())

    assert "Nothing was changed" in _replies(press)
    assert "cancelled" in panel.logged()
    panel.install.assert_not_awaited()


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ({}, "no previous"),
        (
            {"current": "1.1.0", "previous_set": True, "trial": "1.2.0"},
            "trial",
        ),
    ],
)
async def test_rollback_is_refused_when_there_is_nothing_to_go_to(
    panel: Panel, state: dict[str, Any], reason: str
) -> None:
    set_state(panel.home, **state)
    interaction = panel.interaction()

    await ui.rollback(panel.bot, interaction)

    assert reason in _replies(interaction)
    assert "Nothing was changed" in _replies(interaction)
    sent = interaction.followup.send.await_args.kwargs["view"]
    assert not isinstance(sent, ui.ConfirmView)
    panel.rollback.assert_not_awaited()
    assert panel.logged()


@pytest.mark.parametrize(
    ("previous", "named"),
    [(None, "uploaded source"), ("1.0.1", "1.0.1")],
)
async def test_a_confirmed_rollback_restarts(
    panel: Panel, previous: str | None, named: str
) -> None:
    add_release(panel.home, "1.1.0")
    set_state(panel.home, "1.1.0", previous, previous_set=True)
    interaction = panel.interaction()
    await ui.rollback(panel.bot, interaction)
    assert named in _replies(interaction)
    panel.rollback.assert_not_awaited()
    press = panel.interaction()

    await _press(_view(interaction), "Roll back", press)

    panel.rollback.assert_awaited_once_with(panel.home)
    assert panel.bot.exit_code == 75
    panel.bot.close.assert_awaited_once()
    assert named in panel.logged()


async def test_a_failed_rollback_keeps_running(panel: Panel) -> None:
    set_state(panel.home, "1.1.0", None, previous_set=True)
    panel.rollback.side_effect = UpdateError("The folder is missing.")
    interaction = panel.interaction()
    await ui.rollback(panel.bot, interaction)
    press = panel.interaction()

    await _press(_view(interaction), "Roll back", press)

    assert "Nothing was changed" in _replies(press)
    panel.bot.close.assert_not_awaited()


async def test_status_shows_the_state_without_secrets(panel: Panel) -> None:
    set_state(panel.home, "1.1.0", None, previous_set=True, trial="1.2.0")
    interaction = panel.interaction()

    await ui.status(panel.bot, interaction)

    shown = _replies(interaction)
    for part in (BotData.VERSION, "1.1.0", "1.2.0", "uploaded source"):
        assert part in shown
    assert TOKEN not in shown + panel.logged()
    assert "status" in panel.logged()
    panel.find.assert_not_awaited()


async def test_status_without_the_launcher_says_so(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MODMAIL_LAUNCHER")
    monkeypatch.delenv("MODMAIL_HOME")
    monkeypatch.delenv("GITHUB_UPDATE_TOKEN")
    monkeypatch.setattr(ui, "UPDATE_SIGNERS", ())
    interaction = panel.interaction()

    await ui.status(panel.bot, interaction)

    shown = _replies(interaction)
    assert "launcher.py" in shown
    assert "No trusted key configured" in shown
    assert "not set" in shown


async def test_status_with_a_corrupt_state_says_so(panel: Panel) -> None:
    (panel.home / "updater").mkdir()
    (panel.home / "updater" / "state.json").write_text("{")
    interaction = panel.interaction()

    await ui.status(panel.bot, interaction)

    assert "state.json" in _replies(interaction)


async def test_a_long_failure_still_fits_and_says_nothing_changed(
    panel: Panel,
) -> None:
    panel.find.side_effect = UpdateError("[safe](https://x) " + "e" * 9000)
    interaction = panel.interaction()

    await ui.check(panel.bot, interaction)

    assert _replies(interaction).endswith("Nothing was changed.")
    assert "](" not in _replies(interaction)
    assert panel.logged().endswith("Nothing was changed.")
