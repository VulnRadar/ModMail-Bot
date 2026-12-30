# Deployment

The bot runs on a Pterodactyl panel with the Python generic egg and the Python
3.12 image. At every start that egg:

1. installs the **Requirements file** with pip, under `.local`,
2. runs the **App py file** with Python.

The source is uploaded by hand. The server has no git checkout and nobody has a
shell on it.

## First install

1. Create a server with the Python generic egg and select Python 3.12.
2. Set **App py file** to `main.py` and **Requirements file** to
   `requirements.txt`.
3. Set the IDs in `core/config.py` in the repository.
4. Upload the source in the **Files** tab.
5. Create `.env` in the server's main folder from `.env.example`.
6. Start the server.

The bot exits with code 1 after an error. With its default settings the panel's
daemon restarts a stop you did not ask for, but not when the last one was less
than 60 seconds earlier.

To install releases from Discord instead of uploading them, set **App py file**
to `launcher.py` and follow [updating](updating.md). The launcher then restarts
the bot itself.

### Registering commands

The bot does not register its slash commands by itself. Syncing is a button in
`/owner control-panel`, which needs that command to exist already. For a new
Discord application, enable the commented sync lines in `setup_hook`
(`core/bot.py`) for one start, then comment them out again.

### Another host

Install Python 3.12 and uv, then run `uv sync --no-dev` and
`uv run --no-dev main.py` from the repository root. Use something that restarts
the bot after a non-zero exit. The updater is written for a panel that installs
packages with pip; its launcher needs `pip` in the Python that runs it.

## Database

Use a login that only the bot and the dashboard know, allow the database port
only from their hosts, and keep backups.

The bot runs `schemas/` at every start. That creates missing tables, indexes
and a sequence, and replaces the `update_updated_at_column` function and the
trigger on `users`.
So the bot's login must be allowed to create tables and must own the `users`
table and that function, or the bot fails to start.

`DB_SSL` in `.env` sets how the connection is encrypted:

| Value | Meaning |
| --- | --- |
| unset | As `PGSSLMODE` says, otherwise `prefer`, or `disable` over a Unix socket |
| `disable` | Never encrypted |
| `allow`, `prefer` | Encrypted when the server asks for it or offers it. Who answers is not checked |
| `require` | Always encrypted. The certificate is checked only if a root certificate file is found, and a `PGSSLROOTCERT` that names a missing file stops the start |
| `verify-ca` | Encrypted, and the certificate must come from your certificate authority |
| `verify-full` | As `verify-ca`, and the certificate must name `DB_HOST` |

Use `verify-full` when the database is on another machine. The two `verify`
values need the certificate authority in a file: name it in `PGSSLROOTCERT`, or
put it at `~/.postgresql/root.crt`. The system's own certificates are not used
unless you name them, for example
`PGSSLROOTCERT="/etc/ssl/certs/ca-certificates.crt"` for a public authority. The
bot does not start when the file is missing or the certificate does not match.

## Updating

With **App py file** `launcher.py`, run `/owner update install`, see
[updating](updating.md). While a release installed that way is current, files
you upload are not used.

With `main.py`, upload the new files, keeping `.env`, and restart.

Watch the console until the bot reports that it has logged in, then open a test
ticket and close it.

## Releases

- [ ] Set the new version in `pyproject.toml`, run `uv lock`, and regenerate
      `requirements.txt` if it changed. The bot shows the version in its status.
- [ ] Move the "Unreleased" notes in `CHANGELOG.md` under the version.
- [ ] Merge, tag the merge commit `v<version>` and push the tag. The release job
      audits the packages and makes the release: the title is the tag alone and
      the text is that version's changelog section. It makes none when a
      package has a known vulnerability.
- [ ] To install it from Discord, build and sign:
      `uv run tools/release.py v<version> --key <path>`. It runs
      `ssh-keygen -Y sign -n modmail-release` with your Ed25519 key.
- [ ] Add the three files it built and make the release the latest one with
      the two `gh` commands it prints.

## Rollback

With the launcher, run `/owner update rollback`. Otherwise upload the files of
the previous release and restart.

The schema files do not remove tables or columns, so an older version runs
against the same database. It does put back its own copy of the `users` function
and trigger. Every release must keep working with the database as the next
release leaves it. Before releasing anything that changes a table, write down how
to undo it here.
