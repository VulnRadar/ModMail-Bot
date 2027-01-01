# Contributing

## Setup

```bash
uv sync
```

## Checks

All of these must pass before a pull request is merged:

```bash
uv run ruff check
uv run ruff format --check
uv run basedpyright
uv run pytest
```

Tests use stand-ins for Discord and the database and refuse to reach the
network. Never point them, or a development bot, at the production token.

`tests/test_postgres.py` runs the schema files and queries on a real PostgreSQL
server. It is skipped unless `TEST_DATABASE_URL` names one on your own machine,
and runs on GitHub for every pull request. Its tests of the encrypted connection
also need `TEST_DATABASE_CA`, the file with that server's certificate, made out to
`localhost`.

Older files do not meet every rule yet. Their lint findings are listed in
`pyproject.toml` and their type findings in `.basedpyright/baseline.json`. Do not
add to either. When you rewrite a file, remove its lint entry and run
`uv run basedpyright --writebaseline` to drop the type findings you fixed.

## Packages

Add packages with `uv add`, then regenerate the file used by hosts that install
with pip:

```bash
uv export --no-dev > requirements.txt
```

The bot's host installs `requirements.txt` with pip, so it must always match the
lock file. Dependabot does not touch it: run the command on its branch when a pull
request changes a package the bot needs to run. Do not take a release that is less
than three days old.

## Changes

- Branch from `main` as `type/short-topic`, for example `fix/ticket-close`.
- Write commit messages as
  [Conventional Commits](https://www.conventionalcommits.org/).
- Sign your commits.
- One topic per pull request. Say what changed, why and how you tested it.
- Add a line to `CHANGELOG.md` under "Unreleased".
- The `tickets`, `ticket_messages` and account tables are shared with the
  dashboard. Agree schema changes with it first.
