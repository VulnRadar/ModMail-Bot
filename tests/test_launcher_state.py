"""The state file, staging a release, rolling back and cleaning up."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import launcher
from tests.launcher_helpers import (
    add_release,
    make_home,
    set_state,
    staged_source,
)

ROOT = Path(__file__).resolve().parent.parent


def _fake_pip(
    monkeypatch: pytest.MonkeyPatch, code: int = 0
) -> list[list[str]]:
    """Replace pip with one that writes a file into its target."""
    calls: list[list[str]] = []

    def run(
        command: list[str], **_: object
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        target = Path(command[command.index("--target") + 1])
        target.mkdir(parents=True, exist_ok=True)
        (target / "package.py").write_text("")
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def _contents(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted(path.name for path in folder.iterdir())


def test_the_launcher_uses_the_standard_library_only() -> None:
    tree = ast.parse((ROOT / "launcher.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            imported.add(str(node.module).split(".")[0])

    assert imported <= set(sys.stdlib_module_names)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.2.3", (1, 2, 3)),
        ("0.0.0", (0, 0, 0)),
        ("1.2", None),
        ("v1.2.3", None),
        ("1.2.3\n", None),
        ("01.2.3", None),
        ("1.2.3/..", None),
        ("..", None),
        (f"{chr(0x661)}.2.3", None),  # an Arabic-Indic digit
    ],
)
def test_only_plain_versions_are_understood(
    text: str, expected: tuple[int, int, int] | None
) -> None:
    assert launcher.parse_version(text) == expected


def test_no_state_file_means_the_uploaded_source(tmp_path: Path) -> None:
    assert launcher.read_state(tmp_path) == launcher.State()


def test_the_state_survives_a_round_trip(tmp_path: Path) -> None:
    state = launcher.State(
        current="1.1.0",
        previous=None,
        previous_set=True,
        trial=launcher.Trial("1.2.0", 1),
    )

    launcher.write_state(tmp_path, state)

    assert launcher.read_state(tmp_path) == state
    saved = json.loads((tmp_path / "updater" / "state.json").read_text())
    assert saved == {
        "schema": 1,
        "current": "1.1.0",
        "previous": None,
        "previous_set": True,
        "trial": {"version": "1.2.0", "attempts": 1},
    }
    assert _contents(tmp_path / "updater") == ["state.json"]


GOOD = {
    "schema": 1,
    "current": None,
    "previous": None,
    "previous_set": False,
    "trial": None,
}


@pytest.mark.parametrize(
    "text",
    [
        b"",
        b"{",
        b"\xff",
        b"[]",
        b"{}",
        b"[" * 100_000,
        *[
            json.dumps({**GOOD, **change}).encode()
            for change in (
                {"schema": 2},
                {"current": "../.."},
                {"current": 1},
                {"previous": "x"},
                {"previous_set": "yes"},
                {"trial": "1.0.0"},
                {"trial": {"version": "x", "attempts": 0}},
                {"trial": {"version": "1.0.0", "attempts": -1}},
                {"trial": {"version": "1.0.0", "attempts": "0"}},
                {"trial": {"version": "1.0.0"}},
            )
        ],
    ],
)
def test_a_corrupt_state_file_is_reported(tmp_path: Path, text: bytes) -> None:
    (tmp_path / "updater").mkdir()
    (tmp_path / "updater" / "state.json").write_bytes(text)

    with pytest.raises(launcher.LauncherError, match=r"state\.json"):
        launcher.read_state(tmp_path)


def test_an_unreadable_state_file_is_reported(tmp_path: Path) -> None:
    (tmp_path / "updater" / "state.json").mkdir(parents=True)

    with pytest.raises(launcher.LauncherError, match=r"state\.json"):
        launcher.read_state(tmp_path)


def test_a_failed_replace_keeps_the_old_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_state(tmp_path, "1.1.0")

    def broken(*_: object) -> None:
        message = "disk full"
        raise OSError(message)

    monkeypatch.setattr(os, "replace", broken)

    with pytest.raises(OSError, match="disk full"):
        set_state(tmp_path, "1.2.0")

    assert launcher.read_state(tmp_path).current == "1.1.0"
    assert _contents(tmp_path / "updater") == ["state.json"]


@pytest.mark.parametrize(("refusals", "saved"), [(3, True), (1000, False)])
def test_a_file_held_open_for_a_moment_is_waited_for(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refusals: int,
    saved: bool,
) -> None:
    set_state(tmp_path, "1.1.0")
    real = os.replace
    left = [refusals]

    def held(old: Path, new: Path) -> None:
        # What Windows does while another process has the file open.
        if left[0]:
            left[0] -= 1
            message = "in use"
            raise PermissionError(message)
        real(old, new)

    monkeypatch.setattr(os, "replace", held)

    if saved:
        set_state(tmp_path, "1.2.0")
    else:
        with pytest.raises(PermissionError):
            set_state(tmp_path, "1.2.0")

    expected = "1.2.0" if saved else "1.1.0"
    assert launcher.read_state(tmp_path).current == expected
    assert _contents(tmp_path / "updater") == ["state.json"]


def test_the_new_state_is_flushed_before_it_replaces_the_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    real_sync, real_replace = os.fsync, os.replace

    def sync(handle: int) -> None:
        order.append("fsync")
        real_sync(handle)

    def replace(old: Path, new: Path) -> None:
        order.append("replace")
        real_replace(old, new)

    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(os, "replace", replace)

    set_state(tmp_path, "1.1.0")

    assert order[:2] == ["fsync", "replace"]
    if sys.platform != "win32":
        assert order == ["fsync", "replace", "fsync"]


def test_staging_installs_a_release_and_records_the_trial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_pip(monkeypatch)
    home = make_home(tmp_path)
    source = staged_source(home)

    launcher.stage(home, source, "1.1.0")

    release = home / "updater" / "releases" / "1.1.0"
    deps = json.loads((release / "meta.json").read_text())["deps"]
    assert (release / "main.py").read_text() == "print('new')\n"
    assert (home / "updater" / "deps" / deps / "package.py").is_file()
    assert not source.exists()
    assert len(calls) == 1
    assert launcher.read_state(home) == launcher.State(
        trial=launcher.Trial("1.1.0", 0)
    )
    assert _contents(home / "updater" / "releases") == ["1.1.0"]


def test_staging_over_the_previous_release_replaces_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_pip(monkeypatch)
    home = make_home(tmp_path)
    add_release(home, "1.0.1")
    add_release(home, "1.1.0")
    set_state(home, "1.0.1", "1.1.0", previous_set=True)

    launcher.stage(home, staged_source(home), "1.1.0")

    release = home / "updater" / "releases" / "1.1.0"
    assert (release / "main.py").read_text() == "print('new')\n"
    assert _contents(home / "updater" / "releases") == ["1.0.1", "1.1.0"]
    assert launcher.read_state(home).previous == "1.1.0"


def test_a_failed_install_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_pip(monkeypatch, code=1)
    home = make_home(tmp_path)
    old = add_release(home, "1.1.0")
    add_release(home, "1.0.1")
    set_state(home, "1.0.1", "1.1.0", previous_set=True)
    before = (home / "updater" / "state.json").read_bytes()
    kept = (old / "main.py").read_bytes()
    packages = _contents(home / "updater" / "deps")

    with pytest.raises(launcher.LauncherError, match="pip"):
        launcher.stage(home, staged_source(home), "1.1.0")

    assert (home / "updater" / "state.json").read_bytes() == before
    assert (old / "main.py").read_bytes() == kept
    assert _contents(home / "updater" / "releases") == ["1.0.1", "1.1.0"]
    assert _contents(home / "updater" / "deps") == packages


def test_a_failed_state_write_leaves_the_state_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_pip(monkeypatch)
    home = make_home(tmp_path)

    def broken(*_: object) -> None:
        message = "disk full"
        raise OSError(message)

    monkeypatch.setattr(launcher, "write_state", broken)

    assert (
        launcher.main(["stage", str(staged_source(home)), "1.1.0"], home) == 1
    )
    assert launcher.read_state(home) == launcher.State()


@pytest.mark.parametrize(
    ("state", "version", "reason"),
    [
        ({"trial": "1.0.5"}, "1.1.0", "trial"),
        ({"current": "1.1.0"}, "1.1.0", "already"),
        ({}, "1.1", "version"),
        ({}, "../1.1.0", "version"),
    ],
)
def test_staging_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    state: dict[str, Any],
    version: str,
    reason: str,
) -> None:
    calls = _fake_pip(monkeypatch)
    home = make_home(tmp_path)
    set_state(home, **state)
    source = staged_source(home)

    with pytest.raises(launcher.LauncherError, match=reason):
        launcher.stage(home, source, version)

    assert source.is_dir()
    assert not calls


def test_staging_takes_code_from_the_staging_folder_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_pip(monkeypatch)
    home = make_home(tmp_path)

    for source in (home, home / "updater" / "staging" / ".." / ".."):
        with pytest.raises(launcher.LauncherError, match="staging"):
            launcher.stage(home, source, "1.1.0")

    assert (home / "main.py").is_file()


@pytest.mark.parametrize("missing", ["main.py", "requirements.txt"])
def test_staging_needs_a_complete_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    _fake_pip(monkeypatch)
    home = make_home(tmp_path)
    source = staged_source(home)
    (source / missing).unlink()

    with pytest.raises(launcher.LauncherError, match=missing):
        launcher.stage(home, source, "1.1.0")


@pytest.mark.parametrize("command", [["stage"], ["rollback"]])
def test_a_corrupt_state_stops_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: list[str]
) -> None:
    _fake_pip(monkeypatch)
    home = make_home(tmp_path)
    source = staged_source(home)
    (home / "updater" / "state.json").write_text("{")
    if command == ["stage"]:
        command = ["stage", str(source), "1.1.0"]

    assert launcher.main(command, home) == 1
    assert (home / "updater" / "state.json").read_text() == "{"


def test_rolling_back_swaps_current_and_previous(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.1.0")
    set_state(home, "1.1.0", None, previous_set=True)

    assert launcher.rollback(home) is None
    assert launcher.read_state(home) == launcher.State(
        current=None, previous="1.1.0", previous_set=True
    )

    assert launcher.rollback(home) == "1.1.0"
    assert launcher.read_state(home) == launcher.State(
        current="1.1.0", previous=None, previous_set=True
    )


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ({}, "no previous"),
        ({"current": "1.1.0"}, "no previous"),
        (
            {"current": "1.1.0", "previous_set": True, "trial": "1.2.0"},
            "trial",
        ),
        (
            {"current": "1.1.0", "previous": "1.0.1", "previous_set": True},
            "missing",
        ),
    ],
)
def test_rolling_back_is_refused(
    tmp_path: Path, state: dict[str, Any], reason: str
) -> None:
    home = make_home(tmp_path)
    set_state(home, **state)
    before = (home / "updater" / "state.json").read_bytes()

    with pytest.raises(launcher.LauncherError, match=reason):
        launcher.rollback(home)

    assert (home / "updater" / "state.json").read_bytes() == before


def test_the_commands_report_through_their_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _fake_pip(monkeypatch)
    home = make_home(tmp_path)

    assert launcher.main(["rollback"], home) == 1
    assert "no previous" in capsys.readouterr().err
    assert (
        launcher.main(["stage", str(staged_source(home)), "1.1.0"], home) == 0
    )
    assert launcher.main(["nonsense"], home) == 2
    assert launcher.main(["stage"], home) == 2


def test_cleaning_never_removes_folders_in_use(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    for version in ("0.9.0", "1.0.1", "1.1.0", "1.2.0"):
        add_release(home, version)
    add_release(home, "0.8.0", requirements="# 1.1.0\n")
    set_state(home, "1.1.0", "1.0.1", previous_set=True, trial="1.2.0")
    updater = home / "updater"
    used = {
        json.loads((updater / "releases" / v / "meta.json").read_text())[
            "deps"
        ]
        for v in ("1.0.1", "1.1.0", "1.2.0")
    }
    for scratch in (
        updater / "releases" / "1.3.0.tmp",
        updater / "releases" / "1.1.0.old.tmp",
        updater / "deps" / f"{'a' * 64}.tmp",
        updater / "staging" / "x",
    ):
        scratch.mkdir(parents=True)
        (scratch / "file").write_text("")
    (updater / "health").mkdir()
    (updater / "health" / "0123").write_text("")
    (updater / "state.json.99.tmp").write_text("")

    launcher.clean(home)

    assert _contents(updater / "releases") == ["1.0.1", "1.1.0", "1.2.0"]
    assert _contents(updater / "deps") == sorted(used)
    assert _contents(updater / "staging") == []
    assert _contents(updater / "health") == []
    assert sorted(p.name for p in updater.glob("*.tmp")) == []
    assert (home / "main.py").is_file()


def test_cleaning_with_a_corrupt_state_keeps_releases(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.1.0")
    (home / "updater" / "state.json").write_text("{")
    (home / "updater" / "staging" / "x").mkdir(parents=True)
    packages = _contents(home / "updater" / "deps")

    launcher.clean(home)

    assert _contents(home / "updater" / "releases") == ["1.1.0"]
    assert _contents(home / "updater" / "deps") == packages
    assert _contents(home / "updater" / "staging") == []


def test_packages_are_kept_when_a_release_cannot_name_its_own(
    tmp_path: Path,
) -> None:
    home = make_home(tmp_path)
    release = add_release(home, "1.1.0")
    set_state(home, "1.1.0")
    (release / "meta.json").write_text("{")
    packages = _contents(home / "updater" / "deps")

    launcher.clean(home)

    assert _contents(home / "updater" / "deps") == packages


def test_packages_are_named_for_the_python_that_installed_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requirements = tmp_path / "requirements.txt"
    requirements.write_bytes(b"# same list\n")
    here = launcher.packages_digest(requirements)

    monkeypatch.setattr(launcher, "platform_tag", lambda: "another-python")

    assert launcher.packages_digest(requirements) != here


def test_a_release_installed_for_another_python_counts_as_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = make_home(tmp_path)
    add_release(home, "1.0.1")
    add_release(home, "1.1.0")
    set_state(home, "1.1.0", "1.0.1", previous_set=True)

    monkeypatch.setattr(launcher, "platform_tag", lambda: "another-python")

    with pytest.raises(launcher.LauncherError, match="missing"):
        launcher.rollback(home)


def test_cleaning_restores_a_release_a_power_cut_left_aside(
    tmp_path: Path,
) -> None:
    home = make_home(tmp_path)
    release = add_release(home, "1.2.0")
    add_release(home, "1.1.0")
    set_state(home, "1.1.0", "1.2.0", previous_set=True)
    release.rename(release.with_name("1.2.0.old.tmp"))

    launcher.clean(home)

    assert (release / "main.py").is_file()
    assert launcher.rollback(home) == "1.2.0"
