"""Packages are installed from hashes into a folder of their own."""

import hashlib
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import launcher

REQUIREMENTS = b"package==1.0 --hash=sha256:00\n"
DIGEST = hashlib.sha256(
    REQUIREMENTS + b"\0" + launcher.platform_tag().encode()
).hexdigest()


class Pip:
    """Stand in for the pip process."""

    def __init__(
        self,
        code: int = 0,
        error: BaseException | None = None,
        *,
        writes: bool = True,
    ) -> None:
        """Choose how the run ends."""
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.code: int = code
        self.error: BaseException | None = error
        self.writes: bool = writes

    def __call__(
        self, command: list[str], **options: object
    ) -> subprocess.CompletedProcess[str]:
        """Write into the target, then end as chosen."""
        self.calls.append((command, dict(options)))
        target = Path(command[command.index("--target") + 1])
        if self.writes:
            target.mkdir(parents=True, exist_ok=True)
            (target / "package.py").write_text("")
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, self.code)


@pytest.fixture
def release(tmp_path: Path) -> Path:
    folder = tmp_path / "updater" / "releases" / "1.1.0"
    folder.mkdir(parents=True)
    (folder / "requirements.txt").write_bytes(REQUIREMENTS)
    return folder


def _packages(home: Path) -> list[str]:
    folder = home / "updater" / "deps"
    if not folder.is_dir():
        return []
    return sorted(path.name for path in folder.iterdir())


def test_pip_runs_with_exactly_these_options(
    tmp_path: Path, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pip = Pip()
    monkeypatch.setattr(subprocess, "run", pip)
    monkeypatch.setenv("PYTHONPATH", "elsewhere")

    digest = launcher.install_dependencies(tmp_path, release)

    command, options = pip.calls[0]
    assert command == [
        sys.executable,
        "-s",
        "-m",
        "pip",
        "install",
        "--isolated",
        "--no-input",
        "--disable-pip-version-check",
        "--require-hashes",
        "--no-deps",
        "--only-binary=:all:",
        "--target",
        str(tmp_path / "updater" / "deps" / f"{DIGEST}.tmp"),
        "-r",
        str(release / "requirements.txt"),
    ]
    assert options["timeout"] == 600
    assert "PYTHONPATH" not in options["env"]
    assert Path(options["cwd"]).is_relative_to(tmp_path / "updater")
    assert digest == DIGEST
    assert _packages(tmp_path) == [DIGEST]
    assert (tmp_path / "updater" / "deps" / DIGEST / "package.py").is_file()


def test_an_installed_folder_is_reused_untouched(
    tmp_path: Path, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pip = Pip()
    monkeypatch.setattr(subprocess, "run", pip)
    ready = tmp_path / "updater" / "deps" / DIGEST
    ready.mkdir(parents=True)

    assert launcher.install_dependencies(tmp_path, release) == DIGEST

    assert not pip.calls
    assert not list(ready.iterdir())


def test_a_folder_exists_even_when_nothing_is_needed(
    tmp_path: Path, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", Pip(writes=False))

    launcher.install_dependencies(tmp_path, release)

    assert _packages(tmp_path) == [DIGEST]


def test_a_leftover_attempt_is_cleared_first(
    tmp_path: Path, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", Pip())
    leftover = tmp_path / "updater" / "deps" / f"{DIGEST}.tmp"
    leftover.mkdir(parents=True)
    (leftover / "half").write_text("")

    launcher.install_dependencies(tmp_path, release)

    assert not (tmp_path / "updater" / "deps" / DIGEST / "half").exists()


@pytest.mark.parametrize(
    "pip",
    [
        Pip(code=1),
        Pip(error=subprocess.TimeoutExpired("pip", 600)),
        Pip(error=OSError("cannot start")),
        Pip(error=KeyboardInterrupt()),
    ],
    ids=["failed", "timeout", "not-started", "interrupted"],
)
def test_a_failed_install_leaves_nothing(
    tmp_path: Path,
    release: Path,
    monkeypatch: pytest.MonkeyPatch,
    pip: Pip,
) -> None:
    monkeypatch.setattr(subprocess, "run", pip)
    expected = (
        KeyboardInterrupt
        if isinstance(pip.error, KeyboardInterrupt)
        else launcher.LauncherError
    )

    with pytest.raises(expected):
        launcher.install_dependencies(tmp_path, release)

    assert _packages(tmp_path) == []
