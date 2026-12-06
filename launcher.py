"""
Start the bot, try updates and go back when one fails.

Set the host's App py file to this file to install updates from Discord. It
uses the standard library only, never imports the bot's code and is never
written by an update: to upgrade it, upload the new file by hand. See
docs/updating.md.

``python launcher.py`` runs the bot. The bot itself calls
``launcher.py stage DIRECTORY VERSION`` and ``launcher.py rollback``, so
that only this file writes ``updater/state.json``.
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import sysconfig
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import FrameType
from typing import IO, cast

# Raise this when a release needs something new from the launcher.
LAUNCHER_VERSION = 1
# The bot's way of asking to be started again.
RESTART_EXIT_CODE = 75
PIP_TIMEOUT = 600
REPORT_LINES = 30
_LINE_LENGTH = 500
# Shorter values cannot be told apart from ordinary text.
_SHORTEST_HIDDEN = 4
_VERSION = re.compile(r"(0|[1-9][0-9]{0,8})(\.(0|[1-9][0-9]{0,8})){2}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
# Settings named like this are secrets: left out of reports entirely and not
# passed on to the processes that install an update.
SECRET_WORDS = ("TOKEN", "PASSWORD", "SECRET", "KEY", "DSN")

_logger: logging.Logger = logging.getLogger("launcher")

type _Installed = tuple[Path, Path]


class LauncherError(Exception):
    """Something the launcher cannot do, and why."""


@dataclass(frozen=True)
class Trial:
    """
    A release waiting to prove itself.

    Attributes
    ----------
    version : str
        The release being tried.
    attempts : int
        How often it was started. It is started only once.
    """

    version: str
    attempts: int = 0


@dataclass(frozen=True)
class State:
    """
    What the launcher runs.

    A version of None means the uploaded source in the server folder.

    Attributes
    ----------
    current : str or None
        The confirmed version.
    previous : str or None
        The version to roll back to, if ``previous_set`` is true.
    previous_set : bool
        Whether there is anything to roll back to.
    trial : Trial or None
        A release waiting to be tried.
    """

    current: str | None = None
    previous: str | None = None
    previous_set: bool = False
    trial: Trial | None = None


@dataclass(frozen=True)
class Timings:
    """
    How long the launcher waits, in seconds.

    Attributes
    ----------
    health : float
        How long a trial has to report healthy.
    soak : float
        How long a healthy trial must keep running.
    grace : float
        How long a bot has to stop before it is killed.
    first_delay : float
        The wait before the first restart after a crash.
    max_delay : float
        The longest wait between restarts.
    stable : float
        A run this long starts the waits over.
    poll : float
        How often the launcher looks.
    """

    health: float = 120
    soak: float = 30
    grace: float = 15
    first_delay: float = 5
    max_delay: float = 300
    stable: float = 600
    poll: float = 0.5


def parse_version(text: str) -> tuple[int, int, int] | None:
    """
    Read a version written as three numbers, such as 1.2.3.

    Parameters
    ----------
    text : str
        The version.

    Returns
    -------
    tuple of int or None
        The three numbers, or None if the text is anything else.
    """
    if _VERSION.fullmatch(text) is None:
        return None
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        message = "an object was expected"
        raise TypeError(message)
    return cast("dict[str, object]", value)


def _version(value: object) -> str:
    if not isinstance(value, str) or parse_version(value) is None:
        message = "a version was expected"
        raise ValueError(message)
    return value


def _parse_state(data: object) -> State:
    fields = _object(data)
    previous_set = fields["previous_set"]
    if fields["schema"] != 1 or not isinstance(previous_set, bool):
        message = "unknown layout"
        raise ValueError(message)
    current, previous = (
        None if fields[name] is None else _version(fields[name])
        for name in ("current", "previous")
    )
    trial = None
    if fields["trial"] is not None:
        entry = _object(fields["trial"])
        attempts = entry["attempts"]
        if not isinstance(attempts, int) or attempts < 0:
            message = "attempts must be a whole number"
            raise ValueError(message)
        trial = Trial(_version(entry["version"]), attempts)
    return State(current, previous, previous_set, trial)


def read_state(home: Path) -> State:
    """
    Read ``updater/state.json``.

    Parameters
    ----------
    home : Path
        The server folder.

    Returns
    -------
    State
        The saved state, or the uploaded source if there is no file.

    Raises
    ------
    LauncherError
        If the file cannot be read or makes no sense.
    """
    path = home / "updater" / "state.json"
    try:
        text = path.read_text(encoding="utf-8")
        return _parse_state(cast("object", json.loads(text)))
    except FileNotFoundError:
        return State()
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        message = (
            f"updater/state.json cannot be used ({type(error).__name__}: "
            f"{error}). Delete it to go back to the uploaded source."
        )
        raise LauncherError(message) from error


def _sync_folder(folder: Path) -> None:
    # Makes a rename last through a power cut. Windows cannot do this.
    with contextlib.suppress(OSError):
        handle = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)


def _replace(source: Path, target: Path) -> None:
    # Windows refuses while another process has the target open, which
    # passes in a moment. Linux allows it.
    for _ in range(40):
        try:
            source.replace(target)
        except PermissionError:
            time.sleep(0.05)
        else:
            return
    source.replace(target)


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
        _replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    _sync_folder(path.parent)


def write_state(home: Path, state: State) -> None:
    """
    Replace ``updater/state.json`` in one step.

    Parameters
    ----------
    home : Path
        The server folder.
    state : State
        What to save.
    """
    _write_json(
        home / "updater" / "state.json", {"schema": 1, **asdict(state)}
    )


def _report(home: Path, outcome: str, message: str, **details: object) -> None:
    # The bot posts this to its log channel at its next start.
    _logger.warning(message)
    try:
        _write_json(
            home / "updater" / "report.json",
            {"outcome": outcome, "message": message, **details},
        )
    except OSError:
        _logger.exception("Could not write the report.")


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def _packages_name(release: Path) -> str | None:
    try:
        text = (release / "meta.json").read_text(encoding="utf-8")
        meta = _object(cast("object", json.loads(text)))
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    digest = meta.get("deps")
    if isinstance(digest, str) and _DIGEST.fullmatch(digest):
        return digest
    return None


def _installed(home: Path, version: str) -> _Installed | None:
    release = home / "updater" / "releases" / version
    digest = _packages_name(release)
    if digest is None:
        return None
    packages = home / "updater" / "deps" / digest
    if not (release / "main.py").is_file() or not packages.is_dir():
        return None
    try:
        # Packages built for another Python cannot be used.
        if packages_digest(release / "requirements.txt") != digest:
            return None
    except OSError:
        return None
    return release, packages


def platform_tag() -> str:
    """
    Name the Python and the system that installed packages are built for.

    Returns
    -------
    str
        Such as ``cpython-312-linux-x86_64``.
    """
    return f"{sys.implementation.cache_tag}-{sysconfig.get_platform()}"


def packages_digest(requirements: Path) -> str:
    """
    Name the folder holding one list of packages for this Python.

    Parameters
    ----------
    requirements : Path
        The list of packages.

    Returns
    -------
    str
        A SHA-256 of the list and the platform.
    """
    content = requirements.read_bytes() + b"\0" + platform_tag().encode()
    return hashlib.sha256(content).hexdigest()


def install_dependencies(home: Path, release: Path) -> str:
    """
    Install a release's packages into a folder named after the list.

    The folder is never changed once it exists.

    Parameters
    ----------
    home : Path
        The server folder.
    release : Path
        The unpacked release.

    Returns
    -------
    str
        The name of the folder, from :func:`packages_digest`.

    Raises
    ------
    LauncherError
        If pip fails. Nothing is left behind.
    """
    requirements = release / "requirements.txt"
    digest = packages_digest(requirements)
    folder = home / "updater" / "deps"
    target = folder / digest
    if target.is_dir():
        return digest
    temporary = folder / f"{digest}.tmp"
    _remove(temporary)
    folder.mkdir(parents=True, exist_ok=True)
    command = [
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
        str(temporary),
        "-r",
        str(requirements),
    ]
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != "PYTHONPATH"
    }
    try:
        done = subprocess.run(  # noqa: S603 (fixed command, no shell)
            command,
            cwd=folder,
            env=environment,
            timeout=PIP_TIMEOUT,
            check=False,
        )
        if done.returncode == 0:
            temporary.mkdir(exist_ok=True)
            temporary.replace(target)
    except subprocess.TimeoutExpired as error:
        message = f"pip did not finish within {PIP_TIMEOUT} seconds."
        raise LauncherError(message) from error
    except OSError as error:
        message = f"pip could not install the packages ({error})."
        raise LauncherError(message) from error
    finally:
        _remove(temporary)
    if done.returncode != 0:
        message = f"pip failed with exit code {done.returncode}."
        raise LauncherError(message)
    return digest


def _settled_state(home: Path) -> State:
    state = read_state(home)
    if state.trial is not None:
        message = (
            f"Version {state.trial.version} is still waiting for its trial. "
            "Try again once it is confirmed or rolled back."
        )
        raise LauncherError(message)
    return state


def _move_into_place(new: Path, release: Path) -> None:
    old = release.with_name(f"{release.name}.old.tmp")
    _remove(old)
    if release.exists():
        release.replace(old)
    try:
        new.replace(release)
    except OSError:
        if old.exists():
            old.replace(release)
        raise
    _remove(old)


def stage(home: Path, source: Path, version: str) -> None:
    """
    Install unpacked code as a release and ask for it to be tried.

    Writing the trial into the state is the last step. Until then, a failure
    changes nothing the launcher runs.

    Parameters
    ----------
    home : Path
        The server folder.
    source : Path
        Checked code inside ``updater/staging``.
    version : str
        Its version.

    Raises
    ------
    LauncherError
        If the release cannot be installed.
    """
    if parse_version(version) is None:
        message = f"{version!r} is not a version such as 1.2.3."
        raise LauncherError(message)
    state = _settled_state(home)
    if version == state.current:
        message = f"Version {version} is already the current one."
        raise LauncherError(message)
    staging = (home / "updater" / "staging").resolve()
    source = source.resolve()
    if source == staging or not source.is_relative_to(staging):
        message = "Only code inside updater/staging can be installed."
        raise LauncherError(message)
    for name in ("main.py", "requirements.txt"):
        if not (source / name).is_file():
            message = f"The release has no {name}."
            raise LauncherError(message)
    releases = home / "updater" / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    temporary = releases / f"{version}.tmp"
    _remove(temporary)
    source.replace(temporary)
    try:
        digest = install_dependencies(home, temporary)
        _write_json(temporary / "meta.json", {"deps": digest})
        _move_into_place(temporary, releases / version)
    finally:
        _remove(temporary)
    # Installing takes minutes, so look again before committing.
    write_state(home, replace(_settled_state(home), trial=Trial(version)))


def rollback(home: Path) -> str | None:
    """
    Swap the current and the previous version.

    Parameters
    ----------
    home : Path
        The server folder.

    Returns
    -------
    str or None
        The version that is current now, None for the uploaded source.

    Raises
    ------
    LauncherError
        If there is nothing to roll back to.
    """
    state = _settled_state(home)
    if not state.previous_set:
        message = "There is no previous version to roll back to."
        raise LauncherError(message)
    if state.previous is not None and not _installed(home, state.previous):
        message = f"The files of version {state.previous} are missing."
        raise LauncherError(message)
    write_state(home, State(state.previous, state.current, previous_set=True))
    return state.previous


def clean(home: Path) -> None:
    """
    Remove scratch files and the releases and packages nothing uses.

    Run only while no bot is running. With an unusable state file, releases
    and packages are all kept.

    Parameters
    ----------
    home : Path
        The server folder.
    """
    updater = home / "updater"
    releases = updater / "releases"
    packages = updater / "deps"
    _remove(updater / "staging")
    _remove(updater / "health")
    # A power cut while replacing a release can leave only the one set aside.
    for aside in releases.glob("*.old.tmp"):
        target = releases / aside.name.removesuffix(".old.tmp")
        if not target.exists():
            with contextlib.suppress(OSError):
                aside.replace(target)
    for folder in (updater, releases, packages):
        for leftover in folder.glob("*.tmp"):
            _remove(leftover)
    try:
        state = read_state(home)
    except LauncherError:
        return
    trial = state.trial.version if state.trial else None
    keep = {v for v in (state.current, state.previous, trial) if v}
    for release in releases.glob("*"):
        if release.name not in keep:
            _remove(release)
    used = {release: _packages_name(release) for release in releases.glob("*")}
    if None in used.values():
        # Some release cannot say which packages it needs.
        return
    for folder in packages.glob("*"):
        if folder.name not in used.values():
            _remove(folder)


def next_delay(
    previous: float | None, uptime: float, timings: Timings
) -> float:
    """
    Choose how long to wait before restarting a crashed bot.

    Parameters
    ----------
    previous : float or None
        The last wait, None before the first.
    uptime : float
        How long the bot ran this time.
    timings : Timings
        The limits.

    Returns
    -------
    float
        Seconds to wait.
    """
    if previous is None or uptime >= timings.stable:
        return timings.first_delay
    return min(previous * 2, timings.max_delay)


def _unquoted(value: str) -> str:
    if value[:1] in {'"', "'"}:
        return value[1:].partition(value[0])[0]
    return value.split(" #", 1)[0].strip()


def _env_file(home: Path) -> list[tuple[str, str]]:
    settings: list[tuple[str, str]] = []
    with contextlib.suppress(OSError, UnicodeError):
        for line in (home / ".env").read_text(encoding="utf-8").splitlines():
            name, found, value = (
                line.strip().removeprefix("export ").partition("=")
            )
            if found and not name.startswith("#"):
                settings.append((name.strip(), _unquoted(value.strip())))
    return settings


def _hidden_patterns(home: Path) -> list[str]:
    # Secrets are hidden wherever they appear. Other settings from .env are
    # hidden as whole words, so that a database named after the bot does not
    # blank out its file names.
    in_file = _env_file(home)
    patterns: list[str] = []
    for name, value in sorted(
        [*os.environ.items(), *in_file], key=lambda item: -len(item[1])
    ):
        if len(value) < _SHORTEST_HIDDEN:
            continue
        if any(word in name.upper() for word in SECRET_WORDS):
            patterns.append(re.escape(value))
        elif (name, value) in in_file:
            patterns.append(rf"(?<![\w./-]){re.escape(value)}(?![\w/-]|\.\w)")
    return patterns


def _redacted(home: Path, lines: Iterable[bytes]) -> str:
    text = "\n".join(
        line.decode(errors="replace").rstrip("\r\n") for line in lines
    )
    for pattern in _hidden_patterns(home):
        text = re.sub(pattern, "[hidden]", text)
    return "\n".join(line[:_LINE_LENGTH] for line in text.split("\n"))


def _pass_through(stream: IO[bytes], tail: deque[bytes]) -> None:
    # Keeps the bot's errors on the console and remembers the last of them.
    with stream:
        while line := stream.readline(65536):
            tail.append(line)
            with contextlib.suppress(OSError, ValueError):
                sys.stderr.buffer.write(line)
                sys.stderr.flush()


def _send(child: subprocess.Popen[bytes], number: int) -> None:
    try:
        child.send_signal(number)
    except (OSError, ValueError):
        # Windows cannot send an interrupt to another process.
        child.terminate()


class Supervisor:
    """
    Run the bot until it ends normally or the host asks to stop.

    Parameters
    ----------
    home : Path
        The server folder.
    timings : Timings or None
        How long to wait for things.
    pause : callable or None
        How to wait between restarts after a crash.
    """

    def __init__(
        self,
        home: Path,
        timings: Timings | None = None,
        pause: Callable[[float], None] | None = None,
    ) -> None:
        """Prepare to run the bot of this server folder."""
        self.home: Path = home.resolve()
        self._timings: Timings = timings or Timings()
        self._pause: Callable[[float], None] = pause or self._wait
        self._child: subprocess.Popen[bytes] | None = None
        self._stop: int | None = None
        self._ignore_trial: bool = False

    def run(self) -> int:
        """
        Clean up, then keep the bot running.

        Returns
        -------
        int
            The launcher's exit code.
        """
        clean(self.home)
        handlers = {
            number: signal.signal(number, self._on_signal)
            for number in (signal.SIGINT, signal.SIGTERM)
        }
        try:
            self._supervise()
        finally:
            for number, handler in handlers.items():
                signal.signal(number, handler)
        return 0

    def _on_signal(self, number: int, _frame: FrameType | None) -> None:
        self._stop = number
        if self._child is not None:
            _send(self._child, number)

    def _supervise(self) -> None:
        delay: float | None = None
        while self._stop is None:
            state = self._state()
            started = time.monotonic()
            child = None
            if state.trial is not None and not self._ignore_trial:
                child = self._try(state, state.trial)
                if child is None:
                    continue
            else:
                try:
                    child = self._start(self._current(state))
                except OSError:
                    _logger.exception("Could not start the bot.")
            code = 1 if child is None else self._finish(child)
            if self._stop is not None or code == 0:
                return
            if code != RESTART_EXIT_CODE:
                delay = next_delay(
                    delay, time.monotonic() - started, self._timings
                )
                _logger.warning(
                    "The bot ended with exit code %s. Waiting %g seconds.",
                    code,
                    delay,
                )
                self._pause(delay)

    def _state(self) -> State:
        try:
            return read_state(self.home)
        except LauncherError as error:
            _report(
                self.home,
                "bad_state",
                f"{error} Starting the uploaded source.",
            )
            return State()

    def _current(self, state: State) -> _Installed | None:
        if state.current is None:
            return None
        installed = _installed(self.home, state.current)
        if installed is None:
            problem = f"The files of version {state.current} are missing or"
            problem += " damaged. Starting the uploaded source."
            _report(self.home, "missing_release", problem)
        return installed

    def _start(
        self, installed: _Installed | None, nonce: str | None = None
    ) -> subprocess.Popen[bytes]:
        environment = {
            name: value
            for name, value in os.environ.items()
            if name != "MODMAIL_HEALTH_NONCE"
        }
        environment["MODMAIL_HOME"] = str(self.home)
        environment["MODMAIL_LAUNCHER"] = str(LAUNCHER_VERSION)
        if nonce:
            environment["MODMAIL_HEALTH_NONCE"] = nonce
        if installed is None:
            # The uploaded source, with the packages the host installed.
            command = [sys.executable, "-B", str(self.home / "main.py")]
            folder = self.home
            running = "the uploaded source"
        else:
            folder, packages = installed
            command = [sys.executable, "-s", "-B", "main.py"]
            environment["PYTHONPATH"] = str(packages)
            environment["PYTHONNOUSERSITE"] = "1"
            running = f"version {folder.name}"
        _logger.info("Starting %s%s.", running, " on trial" if nonce else "")
        # A session of its own: a stop reaches the bot once, through here.
        child = subprocess.Popen(  # noqa: S603 (fixed command, no shell)
            command,
            cwd=folder,
            env=environment,
            stderr=subprocess.PIPE if nonce else None,
            start_new_session=True,
        )
        self._child = child
        if self._stop is not None:
            _send(child, self._stop)
        return child

    def _try(
        self, state: State, trial: Trial
    ) -> subprocess.Popen[bytes] | None:
        """
        Start a waiting release and watch it.

        Returns the bot if it is to be left running, or None once the
        release has been dropped.
        """
        installed = None
        if trial.attempts == 0:
            installed = _installed(self.home, trial.version)
        if installed is None:
            self._drop(
                state,
                trial,
                "was interrupted before it was confirmed"
                if trial.attempts
                else "has missing or damaged files",
            )
            return None
        # Recorded first, so that a release is never tried twice.
        try:
            write_state(
                self.home, replace(state, trial=replace(trial, attempts=1))
            )
        except OSError:
            _logger.exception("Could not record the trial, so it must wait.")
            self._ignore_trial = True
            return None
        nonce = secrets.token_hex(16)
        health = self.home / "updater" / "health" / nonce
        try:
            health.parent.mkdir(parents=True, exist_ok=True)
            child = self._start(installed, nonce)
        except OSError as error:
            self._drop(state, trial, f"could not be started ({error})")
            return None
        tail: deque[bytes] = deque(maxlen=REPORT_LINES)
        reader = threading.Thread(
            target=_pass_through,
            args=(cast("IO[bytes]", child.stderr), tail),
            daemon=True,
        )
        reader.start()
        problem = self._watch(child, health)
        if self._stop is not None:
            # The next start finds the unfinished trial and drops it.
            return child
        if problem is None:
            self._promote(state, trial.version)
            return child
        self._end(child)
        reader.join(self._timings.grace)
        self._drop(state, trial, problem, child.returncode, tail)
        return None

    def _watch(
        self, child: subprocess.Popen[bytes], health: Path
    ) -> str | None:
        deadline = time.monotonic() + self._timings.health
        healthy = False
        while self._stop is None:
            if child.poll() is not None:
                # Stopped or restarted on purpose after it reported healthy.
                if (
                    child.returncode in (0, RESTART_EXIT_CODE)
                    and health.exists()
                ):
                    return None
                return (
                    f"ended with exit code {child.returncode} before it was "
                    "confirmed"
                )
            if not healthy and health.exists():
                healthy = True
                deadline = time.monotonic() + self._timings.soak
            elif time.monotonic() >= deadline:
                if healthy:
                    return None
                return (
                    "did not report healthy within "
                    f"{self._timings.health:g} seconds"
                )
            time.sleep(self._timings.poll)
        return None

    def _promote(self, state: State, version: str) -> None:
        try:
            write_state(
                self.home, State(version, state.current, previous_set=True)
            )
        except OSError:
            _logger.exception(
                "Could not confirm %s, so the next start drops it.", version
            )
        else:
            _logger.info("Version %s is confirmed.", version)

    def _drop(
        self,
        state: State,
        trial: Trial,
        problem: str,
        exit_code: int | None = None,
        tail: Iterable[bytes] = (),
    ) -> None:
        try:
            write_state(self.home, replace(state, trial=None))
        except OSError:
            _logger.exception("Could not clear the trial.")
            self._ignore_trial = True
        back = (
            f"version {state.current}"
            if state.current
            else "the uploaded source"
        )
        message = f"Update {trial.version} {problem}."
        message += f" It was rolled back and {back} is starting."
        _report(
            self.home,
            "rolled_back",
            message,
            version=trial.version,
            exit_code=exit_code,
            stderr=_redacted(self.home, tail),
        )

    def _end(self, child: subprocess.Popen[bytes]) -> None:
        if child.poll() is None:
            _send(child, signal.SIGINT)
        try:
            child.wait(self._timings.grace)
        except subprocess.TimeoutExpired:
            _logger.warning("The bot did not stop, so it is killed.")
            child.kill()
            child.wait()

    def _finish(self, child: subprocess.Popen[bytes]) -> int:
        kill_at: float | None = None
        while child.poll() is None:
            if self._stop is not None:
                kill_at = kill_at or time.monotonic() + self._timings.grace
                if time.monotonic() >= kill_at:
                    child.kill()
            time.sleep(self._timings.poll)
        return child.wait()

    def _wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while self._stop is None and (left := end - time.monotonic()) > 0:
            time.sleep(min(self._timings.poll, left))


def main(argv: Sequence[str] | None = None, home: Path | None = None) -> int:
    """
    Run the bot, or one of the two commands the bot uses.

    Parameters
    ----------
    argv : sequence of str or None
        The arguments, by default those of the process.
    home : Path or None
        The server folder, by default the folder of this file.

    Returns
    -------
    int
        The exit code.
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    folder = (home or Path(__file__).parent).resolve()
    logging.basicConfig(
        level=logging.INFO, format="[launcher] %(message)s", stream=sys.stdout
    )
    try:
        match arguments:
            case []:
                return Supervisor(folder).run()
            case ["stage", source, version]:
                stage(folder, Path(source), version)
            case ["rollback"]:
                rollback(folder)
            case _:
                sys.stderr.write(
                    "usage: launcher.py [stage DIRECTORY VERSION | rollback]\n"
                )
                return 2
    except (LauncherError, OSError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
