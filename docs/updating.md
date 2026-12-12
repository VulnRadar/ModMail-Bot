# Updating from Discord

The bot can install a signed GitHub release by itself. This is optional.
Uploading the source by hand with **App py file** `main.py` keeps working as
described in [deployment](deployment.md).

## How it works

`launcher.py` in the server folder starts the bot. `/owner update install`
downloads the latest release, checks it, unpacks it next to the uploaded source
and restarts. The launcher then tries the new version and goes back by itself if
it does not come up.

A release is installed only when all of this holds:

- it is signed by a key listed in `UPDATE_SIGNERS` in the code that is running,
- the downloaded code has the size and SHA-256 the signed file names,
- its version is higher than the running one,
- its title equals its tag, and it is neither a draft nor a prerelease.

Whoever holds the signing key can run code on the server. The GitHub token on the
server can only read the repository.

**Releases carry their own `core/config.py`.** Once a release is installed, IDs
and settings come from the repository, not from the files you uploaded. Make
every change there before you tag a release. `.env` stays in the server folder
and is used by every version.

## One time setup

### 1. Create the signing key

On your own computer, not on the server:

```bash
ssh-keygen -t ed25519 -a 100 -C modmail-release -f ~/.ssh/modmail-release
```

Give it a passphrase. Back up `~/.ssh/modmail-release` and the passphrase
somewhere safe and offline, such as a password manager. Never commit that file,
upload it to the server or send it to anyone. Without it you cannot publish
another update, and have to change keys by hand (see
[Changing keys](#changing-keys)).

### 2. Trust the public key

Copy the single line in `~/.ssh/modmail-release.pub` into `core/config.py`:

```python
UPDATE_SIGNERS: tuple[str, ...] = ("ssh-ed25519 AAAA... modmail-release",)
```

Only public keys belong here, one line per key. Commit this change. A release
without the key could not install the one after it.

Check `UPDATE_OWNER_IDS` below it: only those users may install or roll back.

### 3. Create the GitHub token

In GitHub, under **Settings**, **Developer settings**, **Personal access
tokens**, **Fine-grained tokens**, create a token:

- resource owner: `VulnRadar` (the organization may have to approve it),
- repository access: only `ModMail-Bot`,
- repository permissions: **Contents**, read-only, and nothing else,
- an expiry date, and a reminder to replace it.

Add it to `.env` in the server folder:

```
GITHUB_UPDATE_TOKEN="github_pat_..."
```

### 4. Switch the panel to the launcher

1. In the panel's **Files** tab, upload the current source, including
   `launcher.py` and your changed `core/config.py`. Keep `.env`.
2. Open the **Startup** tab. Set the variable **App py file** to `launcher.py`.
   Leave **Requirements file** as `requirements.txt`.
3. Open the **Console** tab and press **Restart**.
4. After the pip output, the console shows
   `[launcher] Starting the uploaded source.`, then the bot's usual start up to
   `has logged in successfully`.
5. In Discord, run `/owner update status`. It must say the launcher is used, at
   least one signing key is trusted and the token is set. Then run
   `/owner update check`.

If the new commands do not appear, press **Sync Commands** in
`/owner control-panel` and restart your Discord app.

### Switching back

Set **App py file** to `main.py` in the **Startup** tab and restart. The panel
then runs **the uploaded source**, not the last installed release, so upload the
newest source first. You may delete the `updater` folder afterwards.

## Cutting a release

1. Set the new version in `pyproject.toml`, run `uv lock`, and regenerate the
   requirements: `uv export --no-dev --frozen > requirements.txt`.
2. Move the "Unreleased" notes in `CHANGELOG.md` under a heading with the
   version, such as `## 1.1.0`.
3. If this release needs a newer `launcher.py`, raise `LAUNCHER_VERSION` in it
   and `min-launcher` under `[tool.modmail]` in `pyproject.toml`.
4. Merge, run `git switch main` and `git pull` so you tag what was merged, then
   tag and push:

   ```bash
   git tag v1.1.0
   git push origin v1.1.0
   ```

   The push starts the release job (`.github/workflows/release.yml`). It checks
   that the tag is on `main`, audits the lock file and `requirements.txt` with
   `pip-audit`, and makes the GitHub release, whose text is that version's
   changelog section. It makes no release when a package has a known
   vulnerability: fix the package and tag a new version, because tags cannot
   be moved. If the job failed for another reason, such as a service being down,
   run it again from the Actions tab: the tag stays valid. Push one tag at a
   time, because GitHub starts no job when more than three arrive together.
   The release is not marked as the latest one, so a bot that is only uploaded
   by hand, or a release that is never signed, changes nothing for Discord
   updates.

5. To install the release from Discord, build and sign it:

   ```bash
   uv run tools/release.py v1.1.0 --key ~/.ssh/modmail-release
   ```

   It builds `dist/v1.1.0/` from the tag and asks for your passphrase. It refuses
   a tag whose own `core/config.py` does not trust that key or names no update
   owner, a tag that is not pushed or differs from the pushed one, whose
   `launcher.py` is older than the release needs, or whose
   `requirements.txt` holds a package with a known vulnerability (it runs
   `pip-audit` on it, so it needs `uvx` and a network connection). To sign,
   it runs this command, which writes `release.json.sig` beside the file:

   ```bash
   ssh-keygen -Y sign -n modmail-release -f ~/.ssh/modmail-release dist/v1.1.0/release.json
   ```

   The key must be Ed25519 and the namespace must be `modmail-release`: the bot
   refuses anything else. Keep the default `sha512` hash.

6. Run the two `gh` commands the tool prints, once the job has made the
   release: the first uploads the files, the second makes it the latest release,
   which is the one bots update from. The tool itself never publishes. The release has exactly three
   files: `modmail-1.1.0.zip`,
   `release.json` and `release.json.sig`. Do not add others.

## Installing an update

1. Run `/owner update check`.
2. Run `/owner update install` and press **Install**. Only you can press it, and
   it expires after two minutes.
3. The bot keeps running while it downloads and installs packages, which can take
   some minutes. Then it restarts.
4. The log channel shows `Update on trial`. **Do not restart or stop the server
   now.** The new version is kept once it has stayed up for 30 seconds more, and
   the console shows `[launcher] Version 1.1.0 is confirmed.`

Every command and its outcome is posted to the log channel.

The new version is rolled back when it stops with an error before it is
confirmed, when it has not sent its start message within 120 seconds, or when the
server is stopped during the trial. The previous version starts again and posts
why, with the exit code and the last lines of the error output. Passwords, tokens
and keys from `.env` are replaced with `[hidden]` in that message. A restart or
shutdown asked for in Discord after the new version has reported healthy is not
an error: it keeps the update.

To be told about new releases at each start, set `UPDATE_CHECK_ON_START` to
`True`. It only posts a message and never installs.

## Rolling back

Run `/owner update rollback` and press **Roll back**. The current and the previous
version swap places, so running it again returns to the newer one. The previous
version can be the uploaded source.

Versions from before ticket messages became cards (the first release with the
**Close ticket** button) cannot read the new message cards, so close open tickets
before rolling back past that point. Otherwise what users wrote is missing from
the transcript. Such a version also cannot mirror edits onto the new cards and
does not answer the **Close ticket** button.

If the bot does not start at all, delete `updater/state.json` in the panel's
**Files** tab and restart. The launcher then runs the uploaded source and removes
the installed releases. The uploaded source may be several versions old: if the
database has changed since, upload the current source first.

## Database changes

Rolling back changes the code, never the database. **Every release must work with
the database as the next release leaves it.** Add tables and columns in a way the
previous version can ignore, for example with a default value. Rename, remove or
tighten something only in a later release, when no rollback can reach code that
still needs it. The schema files run at every start, so an older version also
puts back its own copy of the `users` function and trigger.

## What can go wrong

Failed commands say what happened and what to do. If nothing was changed, they
say so.

| Message or symptom | What to do |
| --- | --- |
| No trusted key configured | Add the public key to `UPDATE_SIGNERS` and upload the full source. If a release is installed, delete `updater/state.json`. Restart |
| Signed by a key that is not in `UPDATE_SIGNERS` | Sign with a trusted key, or follow [Changing keys](#changing-keys) |
| GitHub answered 401, 403 or 404 | Replace the token or fix its access. 404 also means no release is published |
| The release has the wrong files | Upload the files again with the printed command |
| The release has the wrong title | `gh release edit <tag> --title <tag>` |
| Needs a newer `launcher.py` | Upload the new `launcher.py` by hand, restart, install again |
| pip failed | Read the console. Every package needs a wheel for Python 3.12 on Linux. Check free disk space |
| An update was rolled back | Read the error in the log channel. If the cause has passed, install again; otherwise publish a fixed, higher version |
| `updater/state.json` cannot be used | Delete that file and restart |
| Uploaded files have no effect | An installed release is current. Delete `updater/state.json` and restart to run the upload |
| The bot keeps restarting | The launcher waits 5 seconds after a crash, doubling to 5 minutes. Read the console. A confirmed release does not fall back by itself: delete `updater/state.json` to run the uploaded source |

`launcher.py` is never written by an update. Upgrade it by uploading the new file.

## Changing keys

1. Add the new public key to `UPDATE_SIGNERS`, keeping the old one.
2. Publish that release signed with the **old** key and install it.
3. Sign later releases with the new key, and remove the old line in one of them.

If the old key is lost or someone else may have it, do not wait for a release.
Put only the new public key in `UPDATE_SIGNERS`, upload the source by hand,
delete `updater/state.json` and restart.

## Files on the server

| Path | Contents |
| --- | --- |
| `launcher.py`, `main.py` and the rest | The uploaded source. Updates never write it |
| `.env`, `bot.log`, `logs/` | Settings and logs, shared by every version |
| `updater/state.json` | Which version runs, which came before, which is on trial |
| `updater/releases/<version>/` | The code of an installed release |
| `updater/deps/<hash>/` | The packages for one `requirements.txt` |
| `updater/report.json` | A message from the launcher the bot has not posted yet |

When it starts, the launcher removes releases and packages no longer in use.
