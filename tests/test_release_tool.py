"""Cutting a release, and installing what was cut, all on this machine."""

import asyncio
import hashlib
import os
import shutil
import subprocess
import tomllib
import zipfile
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import cast

import pytest

import launcher
from core.updater import extract, flow, github, manifest, signature
from tests.launcher_helpers import FAST, script
from tests.updater_helpers import FakeGitHub, make_key
from tools import release

ROOT = Path(__file__).resolve().parent.parent

CHANGELOG = """\
# Changelog

## Unreleased

- Not yet.

## [1.1.0] - 2026-12-01

### Added

- The thing in this release.

## 1.0.0

- The first release.
"""


def _config(public: str, owners: str = "{1}") -> str:
    return (
        f"UPDATE_SIGNERS: tuple[str, ...] = ({public!r},)\n"
        f"UPDATE_OWNER_IDS: set[int] = {owners}\n"
    )


def _git(repo: Path, *args: str) -> None:
    git = shutil.which("git")
    assert git
    subprocess.run(  # noqa: S603 (fixed program, test arguments)
        [git, "-C", str(repo), *args], check=True, capture_output=True
    )


# The real check, kept apart from the stand-in every other test gets.
AUDIT = release._audit  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
PUSHED = release._pushed  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]


@pytest.fixture(autouse=True)
def audited(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Skip the network: a release is audited by the tests below."""
    seen: list[str] = []

    def audit(_root: Path, tag: str) -> None:
        seen.append(tag)

    def pushed(_root: Path, _tag: str) -> None:
        return None

    monkeypatch.setattr(release, "_audit", audit)
    monkeypatch.setattr(release, "_pushed", pushed)
    return seen


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a repository with a tagged version 1.1.0."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    for name, value in {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }.items():
        monkeypatch.setenv(name, value)
    folder = tmp_path / "repo"
    folder.mkdir()
    project = '[project]\nname = "modmail"\nversion = "1.1.0"\n'
    files = {
        "pyproject.toml": f"{project}\n[tool.modmail]\nmin-launcher = 1\n",
        "CHANGELOG.md": CHANGELOG,
        "main.py": script("1.1.0", "healthy()\nwait_for_promotion()\n"),
        "requirements.txt": "# nothing to install\n",
        "launcher.py": "LAUNCHER_VERSION = 1\n",
        "core/config.py": _config("ssh-ed25519 AAAA-not-yet-trusted"),
        ".gitignore": "dist/\n",
    }
    for name, text in files.items():
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_bytes(text.encode())
    _git(folder, "init", "--quiet")
    # As on a Windows machine, where checkouts use other line ends.
    _git(folder, "config", "core.autocrlf", "true")
    _git(folder, "add", ".")
    _git(folder, "commit", "--quiet", "-m", "release")
    _git(folder, "tag", "v1.1.0")
    return folder


def _cut(repo: Path, key: Path, tag: str = "v1.1.0") -> int:
    return release.main([tag, "--key", str(key)], root=repo)


def _trust(repo: Path, public: str, owners: str = "{1}") -> None:
    """Retag version 1.1.0 with a configuration that trusts the key."""
    (repo / "core" / "config.py").write_bytes(_config(public, owners).encode())
    _git(repo, "commit", "--quiet", "-am", "trust")
    _git(repo, "tag", "-f", "v1.1.0")


def test_a_release_is_built_signed_and_never_published(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    key, public = make_key(tmp_path)
    ran: list[list[str]] = []
    real = subprocess.run

    def record(command: list[str], **options: object) -> object:
        ran.append(command)
        # The options are passed on as they came, so they have no types here.
        return real(command, **options)  # pyright: ignore[reportCallIssue, reportArgumentType, reportUnknownVariableType]

    _trust(repo, public)
    monkeypatch.setattr(subprocess, "run", record)
    (repo / "main.py").write_text("changed after the tag")

    assert _cut(repo, key) == 0
    assert _cut(repo, key) == 0

    out = repo / "dist" / "v1.1.0"
    assert sorted(path.name for path in out.iterdir()) == [
        "modmail-1.1.0.zip",
        "notes.md",
        "release.json",
        "release.json.sig",
    ]
    data = (out / "release.json").read_bytes()
    signature.verify(data, (out / "release.json.sig").read_bytes(), [public])
    described = manifest.parse(data)
    archive = (out / "modmail-1.1.0.zip").read_bytes()
    assert described.version == "1.1.0"
    assert described.min_launcher == 1
    assert described.size == len(archive)
    assert described.sha256 == hashlib.sha256(archive).hexdigest()
    with zipfile.ZipFile(out / "modmail-1.1.0.zip") as built:
        assert b"\r" not in built.read("modmail-1.1.0/requirements.txt")
        assert b"changed after" not in built.read("modmail-1.1.0/main.py")
    extract.unpack(out / "modmail-1.1.0.zip", tmp_path / "code", "1.1.0")
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert notes == "### Added\n\n- The thing in this release.\n"
    shown = capsys.readouterr().out
    # The tag's release is made by the release job; the files join it.
    assert "gh release upload v1.1.0" in shown
    assert "--clobber" in shown
    # One line: the release only becomes the latest if the upload worked.
    assert " && gh release edit v1.1.0" in shown
    assert shown.rstrip().endswith("--latest")
    for name in ("modmail-1.1.0.zip", "release.json", "release.json.sig"):
        assert name in shown
    assert all(
        Path(command[0]).stem in {"git", "ssh-keygen"} for command in ran
    )
    signing = next(command for command in ran if "-Y" in command)
    assert signing[1:5] == ["-Y", "sign", "-n", "modmail-release"]


@pytest.fixture
def origin(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Stand in for GitHub with a repository that holds the tag v1.1.0."""
    remote = tmp_path / "github.git"
    _git(tmp_path, "init", "--quiet", "--bare", remote.name)
    _git(repo, "push", "--quiet", str(remote), "v1.1.0")
    monkeypatch.setattr(release, "REMOTE", str(remote))
    return repo


def test_a_tag_that_is_pushed_may_be_built(origin: Path) -> None:
    PUSHED(origin, "v1.1.0")


def test_an_annotated_tag_that_is_pushed_may_be_built(origin: Path) -> None:
    _git(origin, "tag", "-a", "-m", "release", "v1.1.1")
    _git(origin, "push", "--quiet", release.REMOTE, "v1.1.1")

    PUSHED(origin, "v1.1.1")


def test_a_tag_that_is_not_pushed_is_refused(origin: Path) -> None:
    _git(origin, "tag", "v1.2.0")

    with pytest.raises(release.ReleaseError, match="not pushed"):
        PUSHED(origin, "v1.2.0")


def test_a_tag_moved_since_the_push_is_refused(origin: Path) -> None:
    # What gets signed must be what the release job audited.
    _git(origin, "commit", "--quiet", "--allow-empty", "-m", "another")
    _git(origin, "tag", "-f", "v1.1.0")

    with pytest.raises(release.ReleaseError, match="GitHub has it at"):
        PUSHED(origin, "v1.1.0")


def test_a_remote_that_cannot_be_read_is_refused(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(release, "REMOTE", str(tmp_path / "missing.git"))

    with pytest.raises(release.ReleaseError, match="could not read"):
        PUSHED(repo, "v1.1.0")


def test_the_tag_is_looked_up_in_the_repository_of_the_release() -> None:
    # Not in whatever remote is called origin: that may be a fork.
    assert f"https://github.com/{release.REPOSITORY}.git" == release.REMOTE


def test_a_release_is_audited_before_it_is_built(
    repo: Path, tmp_path: Path, audited: list[str]
) -> None:
    key, public = make_key(tmp_path)
    _trust(repo, public)

    assert _cut(repo, key) == 0

    assert audited == ["v1.1.0"]


def test_a_release_with_a_known_vulnerability_is_not_built(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    key, public = make_key(tmp_path)
    _trust(repo, public)

    def refuse(_root: Path, _tag: str) -> None:
        message = "pip-audit found a known vulnerability."
        raise release.ReleaseError(message)

    monkeypatch.setattr(release, "_audit", refuse)

    assert _cut(repo, key) == 1

    assert "pip-audit found" in capsys.readouterr().err
    assert not (repo / "dist").exists()


@pytest.mark.parametrize(("code", "refused"), [(0, False), (1, True)])
def test_the_audit_checks_the_requirements_of_the_tag(
    code: int,
    refused: bool,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[tuple[str, ...], str]] = []
    real = release._run  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]

    def audit(
        program: str, *arguments: str
    ) -> subprocess.CompletedProcess[bytes]:
        if program != "uvx":
            return real(program, *arguments)
        file = Path(arguments[arguments.index("-r") + 1])
        asked.append(((program, *arguments), file.read_text("utf-8")))
        return subprocess.CompletedProcess([], code)

    monkeypatch.setattr(release, "_run", audit)
    # The working tree changes after the tag: only the tag counts.
    (repo / "requirements.txt").write_text("something else\n")

    if refused:
        with pytest.raises(release.ReleaseError, match="never ships"):
            AUDIT(repo, "v1.1.0")
    else:
        AUDIT(repo, "v1.1.0")

    ((command, text),) = asked
    assert text == "# nothing to install\n"
    assert command[0] == "uvx"
    assert "pip-audit==2.10.1" in command
    assert {"--strict", "--require-hashes", "--disable-pip"} <= set(command)


def _publishing(
    monkeypatch: pytest.MonkeyPatch, code: int = 0
) -> list[tuple[list[str], str]]:
    """Record the gh commands instead of running them."""
    made: list[tuple[list[str], str]] = []
    real = release._run  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]

    def run(
        program: str, *arguments: str
    ) -> subprocess.CompletedProcess[bytes]:
        if program != "gh":
            return real(program, *arguments)
        notes = Path(arguments[arguments.index("--notes-file") + 1])
        made.append(([program, *arguments], notes.read_text("utf-8")))
        return subprocess.CompletedProcess([], code)

    monkeypatch.setattr(release, "_run", run)
    return made


def test_publishing_audits_and_then_makes_the_release(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    audited: list[str],
) -> None:
    made = _publishing(monkeypatch)

    assert release.main(["v1.1.0", "--publish"], root=repo) == 0

    assert audited == ["v1.1.0"]
    ((command, notes),) = made
    assert command == [
        "gh",
        "release",
        "create",
        "v1.1.0",
        "--repo",
        release.REPOSITORY,
        "--verify-tag",
        "--title",
        "v1.1.0",
        "--notes-file",
        command[command.index("--notes-file") + 1],
        # Without files it must not become the release a bot updates from.
        "--latest=false",
    ]
    assert notes == "### Added\n\n- The thing in this release.\n"
    assert "Published v1.1.0." in capsys.readouterr().out
    assert not (repo / "dist").exists()


def test_only_gh_gets_the_github_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # pip-audit fetches its own packages: they must never see the token.
    seen: dict[str, dict[str, str] | None] = {}

    def record(
        command: list[str], **options: dict[str, str] | None
    ) -> subprocess.CompletedProcess[bytes]:
        seen[Path(command[0]).stem] = options.get("env")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setenv("GH_TOKEN", "first-value")
    monkeypatch.setenv("GITHUB_TOKEN", "second-value")

    def which(program: str) -> str:
        return f"/bin/{program}"

    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setattr(subprocess, "run", record)

    release._run("uvx", "pip-audit")  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    release._run("gh", "release", "list")  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]

    audit_env = seen["uvx"]
    assert audit_env is not None
    assert "GH_TOKEN" not in audit_env
    assert "GITHUB_TOKEN" not in audit_env
    assert seen["gh"] is None


def test_a_vulnerable_release_is_not_published(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    made = _publishing(monkeypatch)

    def refuse(_root: Path, _tag: str) -> None:
        message = "pip-audit found a known vulnerability."
        raise release.ReleaseError(message)

    monkeypatch.setattr(release, "_audit", refuse)

    assert release.main(["v1.1.0", "--publish"], root=repo) == 1

    assert not made
    assert "pip-audit found" in capsys.readouterr().err


@pytest.mark.parametrize("tag", ["v9.9.9", "1.1.0"])
def test_only_a_real_tag_is_published(
    tag: str, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _publishing(monkeypatch)

    assert release.main([tag, "--publish"], root=repo) == 1

    assert not made


def test_a_failed_publish_is_reported(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _publishing(monkeypatch, code=1)

    assert release.main(["v1.1.0", "--publish"], root=repo) == 1

    assert "was not published" in capsys.readouterr().err


def test_a_release_is_made_with_a_key_or_published_not_both(
    repo: Path, tmp_path: Path
) -> None:
    with pytest.raises(SystemExit):
        release.main(
            ["v1.1.0", "--publish", "--key", str(tmp_path)], root=repo
        )
    with pytest.raises(SystemExit):
        release.main(["v1.1.0"], root=repo)


@pytest.mark.parametrize(
    ("tag", "reason"),
    [
        ("v9.9.9", "does not exist"),
        ("1.1.0", "like v1.2.3"),
        ("v1.1", "like v1.2.3"),
        ("--help-me", None),
    ],
)
def test_a_bad_tag_is_refused(
    repo: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    tag: str,
    reason: str | None,
) -> None:
    key = tmp_path / "unused"
    key.write_text("")

    if reason is None:
        with pytest.raises(SystemExit):
            _cut(repo, key, tag)
    else:
        assert _cut(repo, key, tag) == 1
        assert reason in capsys.readouterr().err
    assert not (repo / "dist").exists()


def test_a_branch_is_not_a_tag(repo: Path, tmp_path: Path) -> None:
    _git(repo, "branch", "v1.2.0")
    key = tmp_path / "unused"
    key.write_text("")

    assert _cut(repo, key, "v1.2.0") == 1


@pytest.mark.parametrize(
    ("name", "text", "reason"),
    [
        ("pyproject.toml", '[project]\nversion = "1.0.0"\n', "pyproject"),
        (
            "pyproject.toml",
            '[project]\nversion = "1.2.0"\n',
            "min-launcher",
        ),
        ("CHANGELOG.md", "# Changelog\n\n## Unreleased\n", "CHANGELOG"),
        ("CHANGELOG.md", "## 1.2.0\n\n## 1.1.0\n\n- Old.\n", "CHANGELOG"),
    ],
)
def test_a_tag_that_is_not_ready_is_refused(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    text: str,
    reason: str,
) -> None:
    if name == "CHANGELOG.md":
        (repo / "pyproject.toml").write_text(
            '[project]\nversion = "1.2.0"\n[tool.modmail]\nmin-launcher = 1\n'
        )
    (repo / name).write_text(text)
    _git(repo, "commit", "--quiet", "-am", "next")
    _git(repo, "tag", "v1.2.0")
    key = repo.parent / "unused"
    key.write_text("")

    assert _cut(repo, key, "v1.2.0") == 1

    assert reason in capsys.readouterr().err
    assert not (repo / "dist").exists()


def test_a_missing_key_is_refused(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _cut(repo, tmp_path / "no-such-key") == 1

    assert "key" in capsys.readouterr().err
    assert not (repo / "dist").exists()


def test_a_failed_signature_prints_no_publish_command(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = tmp_path / "not-a-key"
    key.write_text("nonsense")
    if shutil.which("ssh-keygen") is None:
        pytest.skip("ssh-keygen is not installed")

    assert _cut(repo, key) == 1

    output = capsys.readouterr()
    assert "gh release create" not in output.out
    assert "sign" in output.err


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        pytest.param((False, "{1}"), "UPDATE_SIGNERS", id="other-key"),
        pytest.param((True, "set()"), "UPDATE_OWNER_IDS", id="no-owner"),
    ],
)
def test_a_release_that_could_not_update_itself_is_refused(
    repo: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    setup: tuple[bool, str],
    reason: str,
) -> None:
    trusted, owners = setup
    key, public = make_key(tmp_path)
    other = make_key(tmp_path, "other")[1]
    _trust(repo, public if trusted else other, owners)

    assert _cut(repo, key) == 1

    output = capsys.readouterr()
    assert reason in output.err
    assert "gh release create" not in output.out
    assert not (repo / "dist" / "v1.1.0" / "release.json.sig").exists()


def test_a_release_needing_a_newer_launcher_than_it_ships_is_refused(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key, public = make_key(tmp_path)
    (repo / "pyproject.toml").write_bytes(
        b'[project]\nversion = "1.1.0"\n[tool.modmail]\nmin-launcher = 2\n'
    )
    _trust(repo, public)

    assert _cut(repo, key) == 1

    assert "LAUNCHER_VERSION" in capsys.readouterr().err
    assert not (repo / "dist").exists()


def test_the_tool_agrees_with_the_updater() -> None:
    assert release.NAMESPACE == signature.NAMESPACE
    assert release.REPOSITORY == github.REPOSITORY
    assert release.MAX_ARCHIVE == manifest.MAX_ARCHIVE


def test_the_project_names_the_launcher_it_needs() -> None:
    assert release.min_launcher(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    ) in range(1, launcher.LAUNCHER_VERSION + 1)


def test_the_project_changelog_has_notes_for_its_version() -> None:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    pyproject = tomllib.loads(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    version = cast("dict[str, str]", pyproject["project"])["version"]

    assert release.changelog_section(text, "999.0.0") is None
    assert release.changelog_section(text, version)


@pytest.fixture
async def server(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[FakeGitHub]:
    fake = FakeGitHub()
    await fake.start(monkeypatch)
    yield fake
    await fake.stop()


async def test_end_to_end_from_a_tag_to_a_trial_and_promotion(
    repo: Path, tmp_path: Path, server: FakeGitHub
) -> None:
    key, public = make_key(tmp_path)
    _trust(repo, public)
    assert await asyncio.to_thread(_cut, repo, key) == 0
    out = repo / "dist" / "v1.1.0"
    server.publish(
        {path.name: path.read_bytes() for path in out.iterdir()}, "1.1.0"
    )
    home = tmp_path / "home"
    home.mkdir()
    shutil.copy(ROOT / "launcher.py", home / "launcher.py")
    (home / "main.py").write_text("raise SystemExit(0)\n")
    listed = tmp_path / "listed.txt"
    listed.write_bytes(b"# nothing to install\n")
    digest = launcher.packages_digest(listed)
    (home / "updater" / "deps" / digest).mkdir(parents=True)

    found = await flow.find_update("test-token", [public], "1.0.0")
    assert found
    await flow.install(home, found, "test-token", launcher.LAUNCHER_VERSION)

    assert launcher.read_state(home) == launcher.State(
        trial=launcher.Trial("1.1.0", 0)
    )
    assert launcher.Supervisor(home, FAST).run() == 0
    assert launcher.read_state(home) == launcher.State(
        current="1.1.0", previous_set=True
    )
