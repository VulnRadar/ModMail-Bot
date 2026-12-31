# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/).

## Unreleased

## 1.0.6 - 2026-12-31

### Fixed

- Choosing a ticket type twice, or pressing both buttons of the confirmation,
  counts once.
- Typing by a blacklisted user is no longer shown on the other side of the
  ticket.
- Every ticket gets a number of its own. Two open tickets could share one, and
  numbers came back after tickets were deleted. The database gets a sequence,
  `ticket_numbers`, which the bot creates when it starts.

### Security

- The secret scan of the checks also reads what a merge commit adds.

### Installing

- Needs Python 3.12 and PostgreSQL. Keep a copy of the files on the server first.
- Upload the source over the old files, including `launcher.py`, and keep
  `.env`. Restart. Commands and packages need no change, and the bot adds the
  new sequence to the database itself.
  `launcher.py` is the same as in 1.0.4, but coming from an older version it has
  to be uploaded by hand.
- The first new ticket continues after the highest number used so far and may
  skip one.
- This release has no signed files, so `/owner update` cannot install it. Signed
  releases are set up as described in `docs/updating.md`.

### Rolling back

- Upload the copy you kept and restart. The database needs no change: older
  versions ignore the sequence.

## 1.0.5 - 2026-12-26

### Changed

- The README and the line under every card say that WSLATL LLC operates
  VulnRadar.

### Fixed

- Confirming twice at the same moment opens one ticket, not two.
- A lost database connection no longer makes a blacklist entry fail that was
  already saved, and counting tickets is tried again too.

### Security

- Reports of failed and rolled back updates leave out the folder of the
  server.
- The checks audit the packages every day, not weekly. A release is made by a
  job that runs when a tag of a commit on main is pushed: it audits the lock
  file and `requirements.txt` and publishes nothing if a package has a known
  vulnerability. `tools/release.py` audits too before it builds signed files,
  which are now added to the release of the tag, and only for a tag that is
  pushed. That release is the latest
  one only after its signed files are added.

### Installing

- Needs Python 3.12 and PostgreSQL. Keep a copy of the files on the server first.
- Upload the source over the old files, including `launcher.py`, and keep
  `.env`. Restart. Commands, packages and the database need no change.
  `launcher.py` is the same as in 1.0.4, but coming from an older version it has
  to be uploaded by hand.
- This release has no signed files, so `/owner update` cannot install it. Signed
  releases are set up as described in `docs/updating.md`.

### Rolling back

- Upload the copy you kept and restart. The database needs no change.

## 1.0.4 - 2026-12-06

### Changed

- Updated cryptography to 51.0.0.

### Fixed

- A full ticket category no longer stops new tickets: the bot adds another
  category with the same permissions. A ticket that cannot be opened is
  reported to the user.

### Security

- An owner who restarts or stops the bot just after an update reported
  healthy no longer undoes the update. A crash still does. Upload the new
  `launcher.py` by hand: updates never replace it.
- Transcripts leave out what other bots and webhooks posted in the ticket,
  which the user was never sent and can read on the dashboard.
- Editing a direct message or a reply no longer changes its copy for a
  blacklisted user, or while the ticket is closing, even when the close starts
  while the edit waits.

### Installing

- Needs Python 3.12 and PostgreSQL. Keep a copy of the files on the server first.
- Upload the source over the old files, including `launcher.py`, and keep
  `.env`. Updates from Discord never replace `launcher.py`, so it has to be
  uploaded by hand. Restart. Commands and the database need no change, and the
  host installs the new cryptography from `requirements.txt` at the start.
- This release has no signed files, so `/owner update` cannot install it. Signed
  releases are set up as described in `docs/updating.md`.

### Rolling back

- Upload the copy you kept and restart. The database needs no change.

## 1.0.3 - 2026-11-29

### Changed

- The license is stated as GPL-3.0-only, in `pyproject.toml` and the README.

### Fixed

- The control panel can still update itself when it has been in use for more
  than 15 minutes.
- A blacklisted user gets the notice at most once in two minutes, not for
  every direct message.
- Staff are told when Discord refuses a reply. A new ticket whose first
  message is refused is removed and the user is told, instead of leaving a
  channel that pinged nobody. A channel that already holds a message stays.
- A lost database connection is retried on the same pool. Before, each
  failure opened another pool of ten connections.

### Security

- Reports about a failed command, button or form no longer show where the
  bot's files are on the server.

### Installing

- Needs Python 3.12 and PostgreSQL. Keep a copy of the files on the server first.
- Upload the source over the old files, keep `.env` and restart. Commands and
  the database need no change.
- This release has no signed files, so `/owner update` cannot install it. Signed
  releases are set up as described in `docs/updating.md`.

### Rolling back

- Upload the copy you kept and restart. The database needs no change.

## 1.0.2 - 2026-11-29

### Changed

- Relayed messages and staff notes no longer carry the sender's picture, which
  took more room than a short message. The first message of a ticket still shows
  the user's picture.

### Installing

- Needs Python 3.12 and PostgreSQL. Keep a copy of the files on the server first.
- Upload the source over the old files, keep `.env` and restart. Commands and
  the database need no change.
- This release has no signed files, so `/owner update` cannot install it. Signed
  releases are set up as described in `docs/updating.md`.

### Rolling back

- Upload the copy you kept and restart. The database needs no change.

## 1.0.1 - 2026-11-29

### Security

- Blacklist answers and lists are shown only to the owner who asked, and only
  they can page through a list. The log channel still records each change.
- Messages check the blacklist in the database at most once every 30 seconds per
  user. A change made with the bot's commands applies at once, and one made
  elsewhere takes up to 30 seconds. Commands and buttons always check.
- `DB_SSL` sets how the database connection is encrypted and checked, and a
  reconnect keeps it. Left unset, the connection behaves as before.
- `/modmail` is offered only to members with Manage Messages and `/owner` only to
  administrators. Press **Sync Commands** after updating. Staff or owners without
  that permission are given the commands under Server Settings, Integrations.
- The apology for a failed command, button or form is shown only to the person
  who caused it.

### Installing

- Needs Python 3.12 and PostgreSQL. Keep a copy of the files on the server first.
- Upload the source over the old files and keep `.env`. The database needs no
  change. `DB_SSL` in `.env` is optional.
- Restart, then press **Sync Commands** in `/owner control-panel`.
- Give staff without Manage Messages, and owners who are not administrators, the
  commands under Server Settings, Integrations. Without that an owner cannot
  reach `/owner update rollback`.
- This release has no signed files, so `/owner update` cannot install it. Signed
  releases are set up as described in `docs/updating.md`.

### Rolling back

- Upload the copy you kept and restart. The database needs no change. Close open
  tickets first only when going back to a version older than 1.0.0.

## 1.0.0 - 2026-11-29

### Security

- Owner IDs come only from `core/config.py`, and an empty list stops the bot.
- Tickets exist only in the ticket category of the ModMail server. Closing one
  needs an administrator or a staff role.
- The example environment file holds placeholders only.
- Updated aiohttp, idna and python-dotenv for published advisories.
- Updated propcache, typing-extensions, ruff and basedpyright.
- Updated asyncpg, aiohappyeyeballs, attrs, frozenlist and multidict.
- Releases installed from Discord must be signed with a trusted key. Added
  cryptography, with cffi and pycparser, to check the signature.
- Owner commands are refused when the owner list is empty.
- Error reports never ping anyone, leave out the error's message, which may
  quote a token, a password or a message, and fit within Discord's limits.
- The bot pings nobody, except the staff role when a ticket opens. A relayed
  message can no longer ping with `@everyone`, a role or a user.
- A relayed message cannot hide a link behind other text: `[text](link)` is
  shown as written, with the address visible.

### Changed

- The bot exits with code 1 after an error, not 0.
- Under the launcher, logs are written to the server folder and the restart
  buttons exit with code 75.
- The disckit package is replaced by the bot's own embeds, views, paginator,
  error handler and status rotation.
- The status shows the version and asks people to send a direct message for
  support. It no longer names `/bugreport` and `/suggest`, which do not exist.
- Ticket screens, relayed messages and ticket notices use Discord's new message
  layouts. Close open tickets before rolling back to an earlier version.
- The blacklist notice of a slash command uses the same layout as the one in
  direct messages.
- Every other screen uses the new layouts too: the control panel, blacklist
  answers, messages, posts and lists, update commands, log file answers, error
  replies and reports, refusals and cooldowns.
- A blacklist list shows fewer than ten users on a page when long reasons need
  the room, and a reason longer than 1024 characters is cut.
- Blacklist reasons are shown with any hidden link written out.
- Only PNG, JPEG, GIF and WebP images are shown in a relayed message. Other
  files are linked.
- The aiofiles package, which nothing used, is no longer installed.

### Fixed

- A failed `/owner reset-sequences` no longer posts the database error in the
  channel. The caller is told privately, and the error is logged.
- A superscript digit typed as a page number is refused instead of raising an
  error.
- Long reasons, errors and cog lists no longer stop a message from being sent.
- A user is told when Discord refuses all or part of their message, and staff
  when only part of a reply arrived.
- A spoiler image stays a spoiler in the relayed message.
- Notices about an invalid or unknown ticket user are shown only to the person
  closing the ticket.
- A ticket stays open when its transcript cannot be saved.
- Replies and attachment links are kept in transcripts.
- Messages sent while a ticket closes are refused instead of being lost.
- The footer spells VulnRadar correctly and credits RejectModders and WSLATL.
- A command that fails in a direct message is answered, not ignored.
- A failed button or form gets one apology, and its report is posted.
- Continue and Cancel on restart and shutdown answer the press instead of showing an interaction failure.
- Every image of a message reaches the ticket, not only the last one.
- The blacklist notice is no longer sent for messages in servers, and a closed
  DM no longer raises an error.
- Staff are told when a reply cannot be delivered because the user's direct
  messages are closed.
- A member with many roles no longer breaks the ticket's first message.
- Someone who is not in the server is told why no ticket was opened.

### Added

- `/modmail note` writes a private staff note in a ticket channel. The user never
  sees it, it is stored in no transcript or database, and it is removed when the
  ticket closes. The first message of a new ticket mentions the command.
- A **Close ticket** button on the first message of each new ticket. It asks to
  confirm, applies the same checks as `/modmail close`, the blacklist included,
  and works after a restart.
- Optional updating from Discord: `launcher.py`, `/owner update` and
  `tools/release.py`, with automatic and manual rollback. Uploading the source
  and starting `main.py` works as before.
- A documented version, architecture and deployment notes and a security policy.
- Tests, stricter lint and type checks, and scheduled GitHub checks.

### Installing

- Needs Python 3.12 and PostgreSQL. Keep a copy of the files on the server first.
- In `core/config.py`, check `OWNER_IDS` and `MODMAIL_STAFF_ROLE_IDS`.
- Upload the source over the old files and keep `.env`. Neither `.env` nor the
  database needs a change. **App py file** stays `main.py`.
- Restart, then press **Sync Commands** in `/owner control-panel`.
- This release has no signed files, so `/owner update` cannot install it. Signed
  releases are set up as described in `docs/updating.md`.

### Rolling back

- Close open tickets, upload the copy you kept and restart. The database needs no
  change.
