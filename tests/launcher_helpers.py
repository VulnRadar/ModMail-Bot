"""A small server folder whose bots are scripts of a few lines."""

import json
import textwrap
from pathlib import Path
from typing import Any

import launcher

# Long limits where a test does not wait for them: the machine may be busy.
FAST = launcher.Timings(health=60, soak=0.3, grace=5, poll=0.05)

_CHILD = """\
import json, os, signal, sys, time
from pathlib import Path

NAME = {name!r}
home = Path(os.environ["MODMAIL_HOME"])
with (home / "runs.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({{
        "name": NAME,
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "env": {{
            key: value
            for key, value in os.environ.items()
            if key.startswith(("MODMAIL_", "PYTHON"))
        }},
        "no_user_site": bool(sys.flags.no_user_site),
        "no_bytecode": bool(sys.dont_write_bytecode),
        "state": (home / "updater" / "state.json").read_text()
        if (home / "updater" / "state.json").is_file() else None,
    }}) + "\\n")

def count():
    lines = (home / "runs.jsonl").read_text().splitlines()
    return sum(json.loads(line)["name"] == NAME for line in lines)

def healthy():
    nonce = os.environ["MODMAIL_HEALTH_NONCE"]
    (home / "updater" / "health" / nonce).write_text("ok")

def state():
    return json.loads((home / "updater" / "state.json").read_text())

def wait_for_promotion():
    end = time.monotonic() + 60
    while time.monotonic() < end:
        try:
            if state()["current"] == NAME and state()["trial"] is None:
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.05)
    sys.exit(9)

"""


def script(name: str, body: str) -> str:
    """Build a stand-in bot."""
    return _CHILD.format(name=name) + textwrap.dedent(body)


def make_home(folder: Path, body: str = "sys.exit(0)") -> Path:
    """Create a server folder holding an uploaded source."""
    home = folder / "home"
    home.mkdir()
    (home / "main.py").write_text(script("source", body), encoding="utf-8")
    return home


def add_release(
    home: Path,
    version: str,
    body: str = "sys.exit(0)",
    requirements: str | None = None,
) -> Path:
    """Add an unpacked release with its packages folder."""
    release = home / "updater" / "releases" / version
    release.mkdir(parents=True)
    (release / "main.py").write_text(script(version, body), encoding="utf-8")
    text = requirements or f"# {version}\n"
    (release / "requirements.txt").write_bytes(text.encode())
    deps = launcher.packages_digest(release / "requirements.txt")
    (home / "updater" / "deps" / deps).mkdir(parents=True, exist_ok=True)
    (release / "meta.json").write_text(json.dumps({"deps": deps}))
    return release


def set_state(
    home: Path,
    current: str | None = None,
    previous: str | None = None,
    *,
    previous_set: bool = False,
    trial: str | None = None,
) -> None:
    """Write the state file."""
    launcher.write_state(
        home,
        launcher.State(
            current=current,
            previous=previous,
            previous_set=previous_set,
            trial=launcher.Trial(trial) if trial else None,
        ),
    )


def runs(home: Path) -> list[dict[str, Any]]:
    """List the bot starts, oldest first."""
    path = home / "runs.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def names(home: Path) -> list[str]:
    """List which code each start ran."""
    return [run["name"] for run in runs(home)]


def report(home: Path) -> dict[str, Any]:
    """Read the launcher's last report."""
    return json.loads((home / "updater" / "report.json").read_text())


def staged_source(home: Path, version: str = "1.1.0") -> Path:
    """Create unpacked code waiting in the staging folder."""
    source = home / "updater" / "staging" / "random" / "code"
    source.mkdir(parents=True)
    (source / "main.py").write_text("print('new')\n")
    (source / "requirements.txt").write_bytes(f"# new {version}\n".encode())
    return source
