"""
Build the files of a release and sign them. Publishing stays a manual step.

Run from the repository root, after tagging::

    uv run tools/release.py v1.1.0 --key ~/.ssh/modmail-release

The files come from the tag, not from the working tree. See docs/updating.md.
"""

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parent.parent
# Run as a script, Python only looks in tools/ for the bot's modules.
sys.path.insert(0, str(ROOT))

from core.updater import UpdateError, signature  # noqa: E402

REPOSITORY = "VulnRadar/ModMail-Bot"
NAMESPACE = "modmail-release"
MAX_ARCHIVE = 50 * 1024 * 1024
# The version CI audits with, so both give the same answer.
_PIP_AUDIT = "pip-audit==2.10.1"
_TAG = re.compile(r"v(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}")


class ReleaseError(Exception):
    """Why no release was built."""


def _run(program: str, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    found = shutil.which(program)
    if found is None:
        message = f"{program} is not installed."
        raise ReleaseError(message)
    # Output is captured for git only: ssh-keygen may ask for a passphrase.
    return subprocess.run(  # noqa: S603 (git or ssh-keygen, no shell)
        [found, *arguments], capture_output=program == "git", check=False
    )


def _git(root: Path, *arguments: str) -> bytes:
    done = _run("git", "-C", str(root), *arguments)
    if done.returncode != 0:
        message = f"git failed: {done.stderr.decode(errors='replace').strip()}"
        raise ReleaseError(message)
    return done.stdout


def _tagged_file(root: Path, tag: str, name: str) -> str:
    return _git(root, "show", f"refs/tags/{tag}:{name}").decode("utf-8")


def _assigned(source: str, name: str) -> object:
    # The value a module gives a name, read without running the module.
    for node in ast.parse(source).body:
        if isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        elif isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        else:
            continue
        if value is None or not any(
            isinstance(target, ast.Name) and target.id == name
            for target in targets
        ):
            continue
        try:
            return cast("object", ast.literal_eval(value))
        except ValueError:
            return None
    return None


def _stated_version(pyproject: str) -> object:
    try:
        project = cast("object", tomllib.loads(pyproject)["project"])
        return cast("dict[str, object]", project).get("version")
    except (ValueError, KeyError, AttributeError):
        return None


def min_launcher(pyproject: str) -> int:
    """
    Read the oldest launcher a release can run under.

    Parameters
    ----------
    pyproject : str
        The text of pyproject.toml.

    Returns
    -------
    int
        ``min-launcher`` from ``[tool.modmail]``.

    Raises
    ------
    ReleaseError
        If it is not there.
    """
    try:
        tool = cast("dict[str, object]", tomllib.loads(pyproject)["tool"])
        value = cast("dict[str, object]", tool["modmail"])["min-launcher"]
    except (ValueError, KeyError, TypeError):
        value = None
    if type(value) is not int or value < 1:
        message = "pyproject.toml needs min-launcher under [tool.modmail]."
        raise ReleaseError(message)
    return value


def changelog_section(text: str, version: str) -> str | None:
    """
    Find the notes of one version.

    Parameters
    ----------
    text : str
        The text of CHANGELOG.md.
    version : str
        The version, such as 1.1.0.

    Returns
    -------
    str or None
        The text under that version's heading, or None if there is none.
    """
    heading = rf"^## \[?v?{re.escape(version)}\]?(?=\s|$)"
    parts = re.split(heading, text, maxsplit=1, flags=re.MULTILINE)
    if len(parts) == 1:
        return None
    # Drop the rest of the heading line, stop at the next version.
    body = parts[1].partition("\n")[2]
    notes = re.split("^## ", body, maxsplit=1, flags=re.MULTILINE)[0]
    return notes.strip() or None


def _audit(root: Path, tag: str) -> None:
    # What the host installs is requirements.txt of the tag: a release never
    # ships a package with a known vulnerability.
    with tempfile.TemporaryDirectory() as folder:
        requirements = Path(folder) / "requirements.txt"
        requirements.write_bytes(
            _tagged_file(root, tag, "requirements.txt").encode("utf-8")
        )
        # Not the newest tools of the last three days, as in CI.
        cutoff = datetime.now(UTC) - timedelta(days=3)
        done = _run(
            "uvx",
            "--exclude-newer",
            cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
            _PIP_AUDIT,
            "--strict",
            "--require-hashes",
            "--disable-pip",
            "-r",
            str(requirements),
        )
    if done.returncode != 0:
        message = (
            f"pip-audit found a known vulnerability in requirements.txt at "
            f"{tag}, or could not run. A release never ships one."
        )
        raise ReleaseError(message)


def _signers_of_a_usable_release(
    root: Path, tag: str, needed: int
) -> Sequence[str]:
    # A release runs its own launcher check and its own configuration, so a
    # mistake in either would stop all later updates.
    shipped = _assigned(
        _tagged_file(root, tag, "launcher.py"), "LAUNCHER_VERSION"
    )
    if not isinstance(shipped, int) or shipped < needed:
        message = (
            f"min-launcher is {needed}, but launcher.py at {tag} states "
            f"LAUNCHER_VERSION {shipped!r}, so it could never be installed."
        )
        raise ReleaseError(message)
    config = _tagged_file(root, tag, "core/config.py")
    if not _assigned(config, "UPDATE_OWNER_IDS"):
        message = (
            f"UPDATE_OWNER_IDS in core/config.py at {tag} is empty, so nobody "
            "could install the release after this one."
        )
        raise ReleaseError(message)
    signers = _assigned(config, "UPDATE_SIGNERS")
    if not isinstance(signers, (tuple, list)):
        message = f"UPDATE_SIGNERS in core/config.py at {tag} is not a list."
        raise ReleaseError(message)
    return cast("Sequence[str]", signers)


def build(root: Path, tag: str, key: Path) -> list[str]:
    """
    Write the release files into ``dist/<tag>`` and sign the manifest.

    Parameters
    ----------
    root : Path
        The repository.
    tag : str
        The version tag, such as v1.1.0.
    key : Path
        The private signing key.

    Returns
    -------
    list of str
        The command that would publish the release.

    Raises
    ------
    ReleaseError
        If the tag or the key is not ready, or signing fails.
    """
    if not _TAG.fullmatch(tag):
        message = f"{tag!r} is not a tag like v1.2.3."
        raise ReleaseError(message)
    version = tag.removeprefix("v")
    exists = _run(
        "git",
        "-C",
        str(root),
        "rev-parse",
        "--verify",
        "--quiet",
        f"refs/tags/{tag}",
    )
    if exists.returncode != 0:
        message = f"The tag {tag} does not exist."
        raise ReleaseError(message)
    pyproject = _tagged_file(root, tag, "pyproject.toml")
    stated = _stated_version(pyproject)
    if stated != version:
        message = f"pyproject.toml at {tag} states version {stated!r}."
        raise ReleaseError(message)
    needed = min_launcher(pyproject)
    notes = changelog_section(_tagged_file(root, tag, "CHANGELOG.md"), version)
    if notes is None:
        message = f"CHANGELOG.md at {tag} has no notes for {version}."
        raise ReleaseError(message)
    signers = _signers_of_a_usable_release(root, tag, needed)
    _audit(root, tag)
    key = key.expanduser().resolve()
    if not key.is_file():
        message = f"The key file {key} does not exist."
        raise ReleaseError(message)

    folder = root / "dist" / tag
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / f"modmail-{version}.zip"
    manifest = folder / "release.json"
    signed_file = folder / "release.json.sig"
    written = folder / "notes.md"
    signed_file.unlink(missing_ok=True)
    _git(
        root,
        # The same bytes on every machine, whatever it checks out.
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.eol=lf",
        "archive",
        "--format=zip",
        f"--prefix=modmail-{version}/",
        f"--output={archive.resolve()}",
        f"refs/tags/{tag}",
    )
    data = archive.read_bytes()
    if len(data) > MAX_ARCHIVE:
        message = f"The archive is over {MAX_ARCHIVE} bytes."
        raise ReleaseError(message)
    manifest.write_bytes(
        (
            json.dumps(
                {
                    "name": "modmail",
                    "version": version,
                    "tag": tag,
                    "asset": archive.name,
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "size": len(data),
                    "min_launcher": needed,
                },
                indent=2,
            )
            + "\n"
        ).encode()
    )
    written.write_bytes(f"{notes}\n".encode())
    signed = _run(
        "ssh-keygen",
        "-Y",
        "sign",
        "-n",
        NAMESPACE,
        "-f",
        str(key),
        str(manifest.resolve()),
    )
    if signed.returncode != 0 or not signed_file.is_file():
        message = "ssh-keygen could not sign release.json."
        raise ReleaseError(message)
    try:
        signature.verify(
            manifest.read_bytes(), signed_file.read_bytes(), signers
        )
    except UpdateError as error:
        signed_file.unlink()
        message = (
            "The release would not trust its own signature: the key used is "
            f"not in UPDATE_SIGNERS in core/config.py at {tag}. {error}"
        )
        raise ReleaseError(message) from error
    files = [
        path.relative_to(root).as_posix()
        for path in (archive, manifest, signed_file)
    ]
    return [
        "gh",
        "release",
        "create",
        tag,
        *files,
        "--repo",
        REPOSITORY,
        "--verify-tag",
        "--title",
        tag,
        "--notes-file",
        written.relative_to(root).as_posix(),
    ]


def main(argv: Sequence[str] | None = None, root: Path = ROOT) -> int:
    """
    Build a release and print the command that publishes it.

    Parameters
    ----------
    argv : sequence of str or None
        The arguments, by default those of the process.
    root : Path
        The repository.

    Returns
    -------
    int
        The exit code.
    """
    parser = argparse.ArgumentParser(
        description="Build and sign a release. Nothing is published."
    )
    parser.add_argument("tag", help="the version tag, such as v1.1.0")
    parser.add_argument(
        "--key", required=True, type=Path, help="the private signing key"
    )
    options = parser.parse_args(argv)
    tag = cast("str", options.tag)
    try:
        command = build(root.resolve(), tag, cast("Path", options.key))
    except (ReleaseError, OSError, ValueError) as error:
        sys.stderr.write(f"No release was built: {error}\n")
        return 1
    advice = "Check the files, push the tag, then run this from the"
    lines = (
        f"Built dist/{tag}. Nothing has been published.",
        f"{advice} repository root:",
        "",
        " ".join(command),
    )
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
