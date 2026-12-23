"""What the bot does once it is ready: report in, pass on, check."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core import Bot
from core.config import LOG_CHANNEL, BotData
from core.updater import UpdateError, flow, ui
from tests.ui_helpers import shown

NONCE = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def bot() -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock()
    client = MagicMock()
    client.get_channel.return_value = channel
    return client


@pytest.fixture
def find(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    found = AsyncMock(
        return_value=flow.Release(
            flow.Manifest("99.0.0", "modmail-99.0.0.zip", "0" * 64, 1, 1), 1
        )
    )
    monkeypatch.setattr(flow, "find_update", found)
    monkeypatch.setattr(
        flow, "install", AsyncMock(side_effect=AssertionError("never"))
    )
    return found


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MODMAIL_HOME", str(tmp_path))
    monkeypatch.setenv("MODMAIL_LAUNCHER", "1")
    monkeypatch.delenv("MODMAIL_HEALTH_NONCE", raising=False)
    (tmp_path / "updater").mkdir()
    return tmp_path


def _sent(bot: MagicMock) -> list[str]:
    send = bot.get_channel.return_value.send
    return [shown(call) for call in send.await_args_list]


def _health(home: Path) -> list[str]:
    folder = home / "updater" / "health"
    return [path.name for path in folder.glob("*")] if folder.is_dir() else []


def _write_report(home: Path, **data: object) -> Path:
    path = home / "updater" / "report.json"
    path.write_text(json.dumps(data))
    return path


async def test_without_the_launcher_nothing_new_happens(
    bot: MagicMock, find: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MODMAIL_HOME", raising=False)
    monkeypatch.delenv("MODMAIL_HEALTH_NONCE", raising=False)

    await ui.announce_startup(bot)

    assert not _sent(bot)
    find.assert_not_awaited()


async def test_a_normal_start_under_the_launcher_stays_quiet(
    bot: MagicMock, find: AsyncMock, home: Path
) -> None:
    await ui.announce_startup(bot)

    assert not _sent(bot)
    assert not _health(home)
    find.assert_not_awaited()


async def test_a_trial_reports_healthy_after_its_message(
    bot: MagicMock, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MODMAIL_HEALTH_NONCE", NONCE)
    before: list[list[str]] = []
    send = bot.get_channel.return_value.send
    send.side_effect = lambda **_: before.append(_health(home))

    await ui.announce_startup(bot)

    bot.get_channel.assert_any_call(LOG_CHANNEL)
    assert before == [[]]
    assert _health(home) == [NONCE]
    assert BotData.VERSION in _sent(bot)[0]


@pytest.mark.parametrize("problem", ["no channel", "send fails"])
async def test_without_the_message_the_trial_is_not_healthy(
    bot: MagicMock,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    monkeypatch.setenv("MODMAIL_HEALTH_NONCE", NONCE)
    if problem == "no channel":
        bot.get_channel.return_value = None
    else:
        bot.get_channel.return_value.send.side_effect = discord.HTTPException(
            MagicMock(status=403), "no"
        )

    await ui.announce_startup(bot)

    assert not _health(home)


@pytest.mark.parametrize("nonce", ["../escaped", "a/b", "", "ABC"])
async def test_a_strange_nonce_writes_nothing(
    bot: MagicMock,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    nonce: str,
) -> None:
    monkeypatch.setenv("MODMAIL_HEALTH_NONCE", nonce)

    await ui.announce_startup(bot)

    assert not _health(home)
    assert not (home / "updater" / "escaped").exists()


async def test_a_report_is_posted_once(bot: MagicMock, home: Path) -> None:
    path = _write_report(
        home,
        outcome="rolled_back",
        message="Update 1.1.0 was rolled back.",
        stderr="Traceback ``` here",
    )

    await ui.announce_startup(bot)
    await ui.announce_startup(bot)

    (posted,) = _sent(bot)
    assert "Update 1.1.0 was rolled back." in posted
    assert "Traceback" in posted
    assert posted.count("```") == 2
    assert not path.exists()


async def test_a_report_leaves_out_the_folders_of_the_server(
    bot: MagicMock, home: Path
) -> None:
    release = home / "updater" / "releases" / "1.1.0" / "main.py"
    _write_report(
        home,
        message=f"Update 1.1.0 could not be started ({release}).",
        stderr=f'File "{release}", line 3, in main',
    )

    await ui.announce_startup(bot)

    (posted,) = _sent(bot)
    assert str(home) not in posted
    assert posted.count("main.py") == 2
    assert "line 3, in main" in posted


async def test_a_long_report_fits_in_one_message(
    bot: MagicMock, home: Path
) -> None:
    _write_report(
        home, message="m" * 5000, stderr="x\n" * 10_000 + "the last line"
    )

    await ui.announce_startup(bot)

    text = _sent(bot)[0]
    assert text.count("```") == 2
    assert "the last line" in text


async def test_an_unsent_report_is_kept(bot: MagicMock, home: Path) -> None:
    path = _write_report(home, message="keep me")
    bot.get_channel.return_value = None

    await ui.announce_startup(bot)

    assert path.exists()


@pytest.mark.parametrize("text", ["{", "[]", "{}"])
async def test_a_broken_report_is_dropped(
    bot: MagicMock, home: Path, text: str
) -> None:
    path = home / "updater" / "report.json"
    path.write_text(text)

    await ui.announce_startup(bot)

    assert not _sent(bot)
    assert not path.exists()


async def test_the_start_check_only_notifies(
    bot: MagicMock, find: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MODMAIL_HOME", raising=False)
    monkeypatch.setattr(ui, "UPDATE_CHECK_ON_START", True)
    bot.close = AsyncMock()

    await ui.announce_startup(bot)

    find.assert_awaited_once()
    assert "99.0.0" in _sent(bot)[0]
    bot.close.assert_not_awaited()


async def test_the_start_check_is_quiet_when_up_to_date(
    bot: MagicMock, find: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ui, "UPDATE_CHECK_ON_START", True)
    monkeypatch.delenv("MODMAIL_HOME", raising=False)
    find.return_value = None

    await ui.announce_startup(bot)

    assert not _sent(bot)


async def test_a_failed_start_check_is_reported(
    bot: MagicMock, find: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ui, "UPDATE_CHECK_ON_START", True)
    monkeypatch.delenv("MODMAIL_HOME", raising=False)
    find.side_effect = UpdateError("The token ran out.")

    await ui.announce_startup(bot)

    assert "The token ran out." in _sent(bot)[0]


async def test_the_ready_listener_runs_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    announce = AsyncMock()
    monkeypatch.setattr(ui, "announce_startup", announce)
    client = Bot(intents=discord.Intents.all())

    ui.watch_startup(client)
    (listener,) = client.extra_events["on_ready"]
    await listener()

    announce.assert_awaited_once_with(client)
    assert not client.extra_events.get("on_ready")
