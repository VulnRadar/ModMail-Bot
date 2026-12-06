"""The launcher starts the bot, tries updates and goes back when they fail."""

import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import launcher
from tests.launcher_helpers import (
    FAST,
    add_release,
    make_home,
    names,
    report,
    runs,
    set_state,
)

ROOT = Path(__file__).resolve().parent.parent


def _run(
    home: Path,
    timings: launcher.Timings = FAST,
    pauses: list[float] | None = None,
) -> int:
    waited: list[float] = [] if pauses is None else pauses
    return launcher.Supervisor(home, timings, pause=waited.append).run()


def _trial(tmp_path: Path, body: str) -> Path:
    """Make a home with a release waiting to be tried."""
    home = make_home(tmp_path)
    add_release(home, "1.1.0", body)
    set_state(home, trial="1.1.0")
    return home


def _rolled_back(home: Path) -> dict[str, Any]:
    """Check the update was dropped and the old code ran, once."""
    assert names(home)[-1] == "source"
    assert names(home).count("source") == 1
    assert launcher.read_state(home) == launcher.State()
    found = report(home)
    assert found["outcome"] == "rolled_back"
    assert found["version"] == "1.1.0"
    return found


def test_the_uploaded_source_runs_without_any_state(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    home = make_home(tmp_path)

    with caplog.at_level("INFO", logger="launcher"):
        assert _run(home) == 0

    assert "Starting the uploaded source." in caplog.messages

    (run,) = runs(home)
    assert run["argv"] == [str(home / "main.py")]
    assert Path(run["cwd"]) == home
    assert run["no_bytecode"]
    assert not run["no_user_site"]
    assert run["env"]["MODMAIL_HOME"] == str(home)
    assert run["env"]["MODMAIL_LAUNCHER"] == "1"
    assert "MODMAIL_HEALTH_NONCE" not in run["env"]
    assert "PYTHONNOUSERSITE" not in run["env"]
    assert not (home / "updater" / "state.json").exists()


def test_a_release_runs_with_its_own_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "panel"))
    monkeypatch.setenv("MODMAIL_HEALTH_NONCE", "stale")
    home = make_home(tmp_path)
    release = add_release(home, "1.1.0")
    set_state(home, "1.1.0")

    assert _run(home) == 0

    (run,) = runs(home)
    deps = list((home / "updater" / "deps").iterdir())
    assert run["argv"] == ["main.py"]
    assert Path(run["cwd"]) == release
    assert run["no_bytecode"]
    assert run["no_user_site"]
    assert run["env"]["PYTHONPATH"] == str(deps[0])
    assert run["env"]["PYTHONNOUSERSITE"] == "1"
    assert run["env"]["MODMAIL_HOME"] == str(home)
    assert "MODMAIL_HEALTH_NONCE" not in run["env"]
    assert not list(release.rglob("__pycache__"))


def test_a_healthy_trial_is_promoted(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    home = _trial(
        tmp_path,
        """
        print("trial on stdout", flush=True)
        print("trial on stderr", file=sys.stderr, flush=True)
        healthy()
        (home / "early").write_text(json.dumps(state()))
        wait_for_promotion()
        """,
    )

    with caplog.at_level("INFO", logger="launcher"):
        assert _run(home) == 0

    assert "Starting version 1.1.0 on trial." in caplog.messages
    assert "Version 1.1.0 is confirmed." in caplog.messages
    assert names(home) == ["1.1.0"]
    assert launcher.read_state(home) == launcher.State(
        current="1.1.0", previous=None, previous_set=True
    )
    (run,) = runs(home)
    assert len(run["env"]["MODMAIL_HEALTH_NONCE"]) >= 16
    assert '"attempts": 1' in run["state"]
    assert "1.1.0" in (home / "early").read_text()
    assert not (home / "updater" / "report.json").exists()
    output = capfd.readouterr()
    assert "trial on stdout" in output.out
    assert "trial on stderr" in output.err


def test_each_trial_gets_a_new_nonce(tmp_path: Path) -> None:
    body = "healthy()\nwait_for_promotion()\n"
    home = _trial(tmp_path, body)
    _run(home)
    add_release(home, "1.2.0", body)
    set_state(home, "1.1.0", trial="1.2.0")
    _run(home)

    first, second = (run["env"]["MODMAIL_HEALTH_NONCE"] for run in runs(home))
    assert first != second
    assert launcher.read_state(home) == launcher.State(
        current="1.2.0", previous="1.1.0", previous_set=True
    )


@pytest.mark.parametrize("code", [0, 1, 75])
def test_a_trial_that_ends_early_is_rolled_back(
    tmp_path: Path, code: int
) -> None:
    home = _trial(tmp_path, f"sys.exit({code})")

    assert _run(home) == 0

    found = _rolled_back(home)
    assert found["exit_code"] == code
    assert str(code) in found["message"]


def test_a_healthy_trial_that_is_stopped_is_kept(tmp_path: Path) -> None:
    # An owner may stop the bot at any time: that is not a failed update.
    home = _trial(tmp_path, "healthy()\nsys.exit(0)")

    assert _run(home) == 0

    state = launcher.read_state(home)
    assert (state.current, state.trial) == ("1.1.0", None)
    assert names(home) == ["1.1.0"]


def test_a_healthy_trial_that_is_restarted_is_kept(tmp_path: Path) -> None:
    home = _trial(
        tmp_path,
        """
        if count() == 1:
            healthy()
            sys.exit(75)
        sys.exit(0)
        """,
    )

    assert _run(home) == 0

    state = launcher.read_state(home)
    assert (state.current, state.trial) == ("1.1.0", None)
    assert names(home) == ["1.1.0", "1.1.0"]


def test_a_healthy_trial_that_crashes_is_rolled_back(tmp_path: Path) -> None:
    home = _trial(tmp_path, "healthy()\nsys.exit(1)")

    assert _run(home) == 0

    assert _rolled_back(home)["exit_code"] == 1


def test_an_import_error_is_reported_with_its_traceback(
    tmp_path: Path,
) -> None:
    home = _trial(tmp_path, "import a_package_that_is_not_there")

    assert _run(home) == 0

    found = _rolled_back(home)
    assert found["exit_code"] == 1
    assert "ModuleNotFoundError" in found["stderr"]


def test_only_the_last_thirty_lines_are_reported(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    home = _trial(
        tmp_path,
        """
        for number in range(50):
            print(f"line {number:02}", file=sys.stderr)
        sys.exit(1)
        """,
    )

    _run(home)

    lines = report(home)["stderr"].splitlines()
    assert lines == [f"line {number:02}" for number in range(20, 50)]
    assert "line 00" in capfd.readouterr().err


def test_secrets_are_left_out_of_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DB_PASSWORD", "aaaa-panel-aaaa")
    home = _trial(
        tmp_path,
        """
        print("a bbbb-file-bbbb b", file=sys.stderr)
        print("c aaaa-panel-aaaa d", file=sys.stderr)
        print("e cccc-quoted-cccc f", file=sys.stderr)
        sys.exit(1)
        """,
    )
    settings = (
        'DEVELOPER_TOKEN="bbbb-file-bbbb"  # comment',
        "export GITHUB_UPDATE_TOKEN='cccc-quoted-cccc'",
    )
    (home / ".env").write_text("\n".join(settings))

    _run(home)

    stderr = report(home)["stderr"]
    assert not any(word in stderr for word in ("aaaa", "bbbb", "cccc"))
    assert stderr.splitlines() == [
        "a [hidden] b",
        "c [hidden] d",
        "e [hidden] f",
    ]


def test_other_settings_from_env_are_left_out_too(tmp_path: Path) -> None:
    home = _trial(
        tmp_path,
        """
        print('database "modmail" refused user bot_login', file=sys.stderr)
        print("cannot reach db.internal.test.", file=sys.stderr)
        print('File "cogs/modmail.py", modmail-1.1.0', file=sys.stderr)
        sys.exit(1)
        """,
    )
    settings = (
        "DB_NAME=modmail",
        'DB_USER="bot_login"',
        "DB_HOST=db.internal.test  # comment",
    )
    (home / ".env").write_text("\n".join(settings))

    _run(home)

    assert report(home)["stderr"].splitlines() == [
        'database "[hidden]" refused user [hidden]',
        "cannot reach [hidden].",
        'File "cogs/modmail.py", modmail-1.1.0',
    ]


def test_a_trial_that_never_reports_is_stopped(tmp_path: Path) -> None:
    home = _trial(tmp_path, "time.sleep(120)")

    assert _run(home, replace(FAST, health=1.0)) == 0

    assert "healthy" in _rolled_back(home)["message"]


def test_a_trial_that_ignores_the_interrupt_is_killed(tmp_path: Path) -> None:
    home = _trial(
        tmp_path,
        """
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        time.sleep(120)
        """,
    )
    started = time.monotonic()

    assert _run(home, replace(FAST, health=3.0, grace=0.5)) == 0

    _rolled_back(home)
    assert time.monotonic() - started < 60


def test_a_trial_that_dies_while_watched_is_rolled_back(
    tmp_path: Path,
) -> None:
    home = _trial(tmp_path, "healthy()\ntime.sleep(0.3)\nsys.exit(3)\n")

    assert _run(home, replace(FAST, soak=60)) == 0

    assert _rolled_back(home)["exit_code"] == 3


def test_an_interrupted_trial_is_not_started_again(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.1.0")
    launcher.write_state(
        home, launcher.State(trial=launcher.Trial("1.1.0", attempts=1))
    )

    assert _run(home) == 0

    assert names(home) == ["source"]
    assert "interrupted" in _rolled_back(home)["message"]


def test_a_trial_without_its_files_is_rolled_back(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    set_state(home, trial="1.1.0")

    assert _run(home) == 0

    _rolled_back(home)


def test_a_rolled_back_trial_starts_the_current_release(
    tmp_path: Path,
) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.1.0")
    add_release(home, "1.2.0", "sys.exit(1)")
    set_state(home, "1.1.0", None, previous_set=True, trial="1.2.0")

    assert _run(home) == 0

    assert names(home) == ["1.2.0", "1.1.0"]
    assert launcher.read_state(home) == launcher.State(
        current="1.1.0", previous=None, previous_set=True
    )


def test_exit_0_ends_the_launcher(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    pauses: list[float] = []

    assert _run(home, pauses=pauses) == 0

    assert names(home) == ["source"]
    assert not pauses


def test_exit_75_reads_the_state_again(tmp_path: Path) -> None:
    home = make_home(
        tmp_path,
        """
        (home / "updater").mkdir(exist_ok=True)
        (home / "updater" / "state.json").write_text(json.dumps({
            "schema": 1, "current": "1.1.0", "previous": None,
            "previous_set": True, "trial": None,
        }))
        sys.exit(75)
        """,
    )
    set_state(home, None, "1.1.0", previous_set=True)
    add_release(home, "1.1.0")
    pauses: list[float] = []

    assert _run(home, pauses=pauses) == 0

    assert names(home) == ["source", "1.1.0"]
    assert not pauses


def test_exit_75_starts_the_trial_the_bot_staged(tmp_path: Path) -> None:
    home = make_home(
        tmp_path,
        """
        (home / "updater" / "state.json").write_text(json.dumps({
            "schema": 1, "current": None, "previous": None,
            "previous_set": False,
            "trial": {"version": "1.1.0", "attempts": 0},
        }))
        sys.exit(75)
        """,
    )
    # Listed as previous, so that cleaning at start keeps the folder.
    set_state(home, None, "1.1.0", previous_set=True)
    add_release(home, "1.1.0", "healthy()\nwait_for_promotion()\n")

    assert _run(home) == 0

    assert names(home) == ["source", "1.1.0"]
    assert launcher.read_state(home).current == "1.1.0"


def test_crashes_are_restarted_ever_more_slowly(tmp_path: Path) -> None:
    home = make_home(tmp_path, "sys.exit(0 if count() > 8 else 1)")
    pauses: list[float] = []

    assert _run(home, pauses=pauses) == 0

    assert pauses == [5, 10, 20, 40, 80, 160, 300, 300]
    assert len(runs(home)) == 9


@pytest.mark.parametrize(
    ("previous", "uptime", "expected"),
    [
        (None, 0, 5),
        (5, 1, 10),
        (160, 599, 300),
        (300, 1, 300),
        (300, 600, 5),
        (40, 4000, 5),
    ],
)
def test_the_wait_resets_after_ten_minutes_up(
    previous: float | None, uptime: float, expected: float
) -> None:
    assert (
        launcher.next_delay(previous, uptime, launcher.Timings()) == expected
    )


def test_the_real_timings() -> None:
    assert launcher.Timings() == launcher.Timings(
        health=120,
        soak=30,
        grace=15,
        first_delay=5,
        max_delay=300,
        stable=600,
        poll=0.5,
    )


@pytest.mark.parametrize("text", ["{", '{"schema": 9}'])
def test_a_corrupt_state_runs_the_uploaded_source(
    tmp_path: Path, text: str
) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.1.0")
    (home / "updater" / "state.json").write_text(text)

    assert _run(home) == 0

    assert names(home) == ["source"]
    assert (home / "updater" / "state.json").read_text() == text
    assert (home / "updater" / "releases" / "1.1.0").is_dir()
    assert "state.json" in report(home)["message"]


def test_a_missing_release_runs_the_uploaded_source(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    set_state(home, "1.1.0")

    assert _run(home) == 0

    assert names(home) == ["source"]
    assert "1.1.0" in report(home)["message"]


def test_missing_packages_run_the_uploaded_source(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.1.0")
    set_state(home, "1.1.0")
    shutil.rmtree(home / "updater" / "deps")

    assert _run(home) == 0

    assert names(home) == ["source"]


def test_starting_cleans_up_first(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    add_release(home, "0.9.0")

    _run(home)

    assert not (home / "updater" / "releases" / "0.9.0").exists()


def test_a_trial_is_not_started_when_it_cannot_be_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _trial(tmp_path, "sys.exit(1)")

    def broken(*_: object) -> None:
        message = "disk full"
        raise OSError(message)

    monkeypatch.setattr(launcher, "write_state", broken)

    assert _run(home) == 0

    assert names(home) == ["source"]


def test_a_failed_rollback_write_does_not_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _trial(tmp_path, "sys.exit(1)")
    real = launcher.write_state
    writes: list[launcher.State] = []

    def once(folder: Path, state: launcher.State) -> None:
        writes.append(state)
        if len(writes) > 1:
            message = "disk full"
            raise OSError(message)
        real(folder, state)

    monkeypatch.setattr(launcher, "write_state", once)

    assert _run(home) == 0

    assert names(home) == ["1.1.0", "source"]


posix_only = pytest.mark.skipif(
    os.name == "nt", reason="Windows cannot send these signals to a process"
)


def _start_launcher(home: Path) -> subprocess.Popen[bytes]:
    shutil.copy(ROOT / "launcher.py", home / "launcher.py")
    command = [sys.executable, str(home / "launcher.py")]
    return subprocess.Popen(command)  # noqa: S603 (the launcher under test)


def _wait_for(path: Path) -> None:
    end = time.monotonic() + 60
    while not path.exists():
        assert time.monotonic() < end, f"{path.name} never appeared"
        time.sleep(0.05)


_STOPPABLE = """
def stop(number, frame):
    (home / "got").write_text(signal.Signals(number).name)
    sys.exit(1)

signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
(home / "ready").write_text("")
time.sleep(120)
"""


@posix_only
@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM"])
def test_a_stop_is_passed_on_and_ends_the_launcher(
    tmp_path: Path, name: str
) -> None:
    home = make_home(tmp_path, _STOPPABLE)
    process = _start_launcher(home)
    try:
        _wait_for(home / "ready")
        process.send_signal(getattr(signal, name))
        assert process.wait(60) == 0
    finally:
        process.kill()

    assert (home / "got").read_text() == name
    assert len(runs(home)) == 1


@posix_only
def test_the_bot_is_not_in_the_terminals_process_group(
    tmp_path: Path,
) -> None:
    home = make_home(
        tmp_path, "(home / 'group').write_text(str(os.getpgrp()))"
    )
    process = _start_launcher(home)
    try:
        assert process.wait(60) == 0
    finally:
        process.kill()

    assert int((home / "group").read_text()) != os.getpgrp()


@posix_only
def test_a_stop_during_a_trial_leaves_it_to_the_next_start(
    tmp_path: Path,
) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.1.0", _STOPPABLE)
    set_state(home, trial="1.1.0")
    process = _start_launcher(home)
    try:
        _wait_for(home / "ready")
        process.send_signal(signal.SIGTERM)
        assert process.wait(60) == 0
    finally:
        process.kill()

    assert launcher.read_state(home).trial == launcher.Trial("1.1.0", 1)
    assert names(home) == ["1.1.0"]


@posix_only
def test_a_stop_ends_the_wait_between_restarts(tmp_path: Path) -> None:
    home = make_home(tmp_path, "(home / 'ready').write_text('')\nsys.exit(1)")
    process = _start_launcher(home)
    try:
        _wait_for(home / "ready")
        time.sleep(1)
        process.send_signal(signal.SIGTERM)
        assert process.wait(3) == 0
    finally:
        process.kill()

    assert len(runs(home)) == 1
