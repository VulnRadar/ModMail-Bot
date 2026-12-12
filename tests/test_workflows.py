"""The release job runs on tags only, with the least it needs."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASE = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")


def test_it_runs_on_version_tags_only() -> None:
    triggers = RELEASE.split("\npermissions:", 1)[0]

    assert re.search(
        r"^on:\n  push:\n    tags: \[\"v\*\"\]\n", triggers, re.MULTILINE
    )
    assert "branches" not in triggers
    assert "pull_request" not in RELEASE


def test_only_the_job_may_write() -> None:
    top, job = RELEASE.split("\njobs:", 1)

    assert "contents: read" in top
    assert "write" not in top
    assert job.count("contents: write") == 1
    assert "id-token" not in RELEASE


def test_every_action_is_pinned_and_keeps_no_credentials() -> None:
    uses = re.findall(r"uses: (\S+)", RELEASE)

    assert uses
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", name) for name in uses)
    assert RELEASE.count("persist-credentials: false") == len(
        re.findall(r"actions/checkout@", RELEASE)
    )


def test_it_checks_the_tag_the_lock_and_the_release() -> None:
    lines = [line.strip() for line in RELEASE.splitlines()]

    assert 'git merge-base --is-ancestor "$GITHUB_SHA" origin/main' in lines
    assert (
        'run: uv run --frozen --no-dev tools/release.py "$GITHUB_REF_NAME"'
        " --publish"
    ) in lines
    assert any(
        "pip-audit==2.10.1 --strict --require-hashes --disable-pip" in line
        for line in lines
    )
    # Nothing may turn a failed check into a pass.
    assert "||" not in RELEASE
    assert "continue-on-error" not in RELEASE


def test_no_script_takes_text_from_the_event() -> None:
    for line in RELEASE.splitlines():
        if "${{" in line:
            assert re.match(r"\s*(version|group|GH_TOKEN): ", line), line


def test_no_step_can_be_skipped_or_forced() -> None:
    assert "if:" not in RELEASE


def test_the_steps_run_in_order_on_the_right_files() -> None:
    lines = [line.strip() for line in RELEASE.splitlines()]

    assert "uv export --frozen --all-groups --no-emit-project \\" in lines
    assert '-r "$RUNNER_TEMP/requirements.txt"' in lines
    assert (
        RELEASE.index("merge-base")
        < RELEASE.index("pip-audit")
        < RELEASE.index("tools/release.py")
    )
