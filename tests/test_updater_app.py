"""The bot under the launcher: where it writes and how it stops."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import discord
import discord.utils
import pytest

import core.utils
from backend.base_db import BaseData
from core import Bot
from core.views import owner_views
from tests.test_startup import FakeDiscord, serve

ROOT = Path(__file__).resolve().parent.parent

_PRINT_SETTING = """\
import os
from dotenv import load_dotenv
load_dotenv()
print(os.getenv("UPDATER_TEST_VALUE"), end="")
"""
# Runs main.py as the panel would, without reading any .env file.
_RUN_MAIN = """\
import dotenv, runpy, sys
dotenv.load_dotenv = lambda *args, **kwargs: False
sys.path.insert(0, ".")
runpy.run_path("main.py", run_name="__main__")
"""


def _python(
    code: str, cwd: Path, **env: str
) -> subprocess.CompletedProcess[str]:
    clean = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("MODMAIL_")
    }
    return subprocess.run(  # noqa: S603 (this interpreter, test code)
        [sys.executable, "-B", "-c", code],
        cwd=cwd,
        env={**clean, **env},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


_PATHS = "import core.config as c; print(c.LOG_DIR); print(c.LOG_FILE, end='')"


def test_without_the_launcher_logs_stay_where_they_were() -> None:
    done = _python(_PATHS, ROOT)

    assert done.stdout.splitlines() == ["logs", "bot.log"], done.stderr


def test_under_the_launcher_logs_go_to_the_server_folder(
    tmp_path: Path,
) -> None:
    done = _python(
        "from core.utils import setup_logging; setup_logging()",
        ROOT,
        MODMAIL_HOME=str(tmp_path),
    )

    assert done.returncode == 0, done.stderr
    assert (tmp_path / "bot.log").is_file()
    assert (tmp_path / "logs").is_dir()


def test_env_is_found_by_walking_up_from_a_release(tmp_path: Path) -> None:
    release = tmp_path / "updater" / "releases" / "1.1.0"
    release.mkdir(parents=True)
    (tmp_path / ".env").write_text('UPDATER_TEST_VALUE="found it"\n')
    (release / "main.py").write_text(_PRINT_SETTING)

    done = subprocess.run(
        [sys.executable, "-B", "main.py"],
        cwd=release,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert done.stdout == "found it", done.stderr


def test_an_error_makes_main_exit_non_zero(tmp_path: Path) -> None:
    # The database address has nothing listening.
    done = _python(
        _RUN_MAIN,
        ROOT,
        MODMAIL_HOME=str(tmp_path),
        DB_HOST="127.0.0.1",
        DB_PORT="1",
        DB_NAME="none",
        DB_USER="none",
        DB_PASSWORD="none",  # noqa: S106 (nothing listens there)
    )

    assert done.returncode == 1, done.stderr
    assert "An error occurred" in (tmp_path / "bot.log").read_text(
        encoding="utf-8"
    )


@pytest.fixture
def replaced(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    execv = MagicMock()
    monkeypatch.setattr(os, "execv", execv)
    return execv


def _bot() -> MagicMock:
    client = MagicMock()
    client.close = AsyncMock()
    client.exit_code = 0
    return client


async def test_restarting_without_the_launcher_works_as_before(
    monkeypatch: pytest.MonkeyPatch, replaced: MagicMock
) -> None:
    monkeypatch.delenv("MODMAIL_LAUNCHER", raising=False)
    client = _bot()

    await owner_views.restart_process(client)

    replaced.assert_called_once_with(sys.executable, ["python", *sys.argv])
    client.close.assert_not_awaited()


async def test_restarting_under_the_launcher_exits_75(
    monkeypatch: pytest.MonkeyPatch, replaced: MagicMock
) -> None:
    monkeypatch.setenv("MODMAIL_LAUNCHER", "1")
    client = _bot()

    await owner_views.restart_process(client)

    assert client.exit_code == 75
    client.close.assert_awaited_once()
    replaced.assert_not_called()


async def test_the_restart_button_uses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    restart = AsyncMock()
    monkeypatch.setattr(owner_views, "restart_process", restart)
    client = _bot()
    original = MagicMock()
    original.edit_original_response = AsyncMock()
    view = owner_views.RestartConfirmationView(client, original)
    view.notification_manager.send_restart_notification = AsyncMock()

    press = MagicMock()
    press.response.edit_message = AsyncMock()
    await view.continue_action(press)

    press.response.edit_message.assert_awaited_once()
    restart.assert_awaited_once_with(client)


async def test_the_current_log_button_sends_the_server_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    log = tmp_path / "bot.log"
    log.write_text("from the server folder")
    monkeypatch.setattr(owner_views, "LOG_FILE", str(log))
    sent: list[bytes] = []

    async def send(*, file: discord.File) -> None:
        sent.append(file.fp.read())
        file.close()

    press = MagicMock()
    press.response.defer = AsyncMock()
    press.followup.send = AsyncMock()
    press.user.send = send
    view = owner_views.ControlPanelView(_bot(), 1, "### Control Panel")

    await view.current_logs(press)

    assert sent == [b"from the server folder"]


async def test_main_returns_75_after_a_restart_under_the_launcher(
    monkeypatch: pytest.MonkeyPatch, outside_lookups: list[str]
) -> None:
    fake = FakeDiscord()
    runner = await serve(fake, monkeypatch)
    monkeypatch.setattr(core.utils, "setup_logging", lambda: None)
    monkeypatch.setattr(discord.utils, "setup_logging", lambda: None)
    monkeypatch.setattr(BaseData, "db_connection", BaseData.db_connection)
    monkeypatch.setattr("dotenv.load_dotenv", lambda: False)
    monkeypatch.setenv("MODMAIL_LAUNCHER", "1")
    monkeypatch.delenv("MODMAIL_HOME", raising=False)

    import main  # noqa: PLC0415 (reads the environment when imported)

    pool = MagicMock()
    pool.acquire.return_value.__aenter__.return_value.execute = AsyncMock()
    bots: list[Bot] = []

    class SpyBot(Bot):
        def __init__(self, intents: discord.Intents) -> None:
            super().__init__(intents)
            bots.append(self)

    monkeypatch.setattr(main, "TOKEN", "offline-test-token")
    monkeypatch.setattr(main, "create_base_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr(main, "Bot", SpyBot)
    monkeypatch.setattr(main, "ALL_COGS", list[str]())
    task = asyncio.create_task(main.main())
    try:
        async with asyncio.timeout(30):
            while not (bots and bots[0].is_ready() and fake.status_updates):
                if task.done():
                    task.result()
                await asyncio.sleep(0.05)
            await owner_views.restart_process(bots[0])
            assert await task == 75
        assert not outside_lookups
    finally:
        if bots:
            await bots[0].close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runner.cleanup()
