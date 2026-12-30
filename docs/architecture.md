# Architecture

A single Python process using discord.py and an asyncpg connection pool.

## Layout

| Path | Contents |
| --- | --- |
| `launcher.py` | Optional start file: runs the bot, tries updates, rolls back |
| `main.py` | Reads `.env`, connects the database, runs the schema files, loads cogs |
| `core/bot.py` | The bot class and owner list |
| `core/cog.py` | The cog base class, which logs loading and unloading |
| `core/extensions/` | Command error handler and status rotation, always loaded |
| `core/slash.py` | The owner check and command suggestions |
| `core/ui/` | Layouts, relayed and note cards, the base view, page buttons and error reports |
| `core/config.py` | IDs, links, colors and log settings |
| `core/tickets.py` | Which channels are tickets, who may close them, closing state |
| `core/close.py` | The ticket permission check, and the one close routine for the command and the button |
| `core/transcript.py` | Text stored for each message |
| `core/blacklist.py` | Changing and listing both blacklists, and what is posted about it |
| `core/updater/` | Fetching, checking and unpacking releases, and `/owner update` |
| `core/functions/` | Blacklist lookups and panel text |
| `core/views/` | Ticket screens and the owner control panel |
| `cogs/commands/` | `/modmail` and `/owner` |
| `cogs/workers/` | Message, edit and typing listeners |
| `backend/` | Database pool and ticket storage |
| `schemas/` | SQL run at every start |
| `tools/` | `release.py`, which builds and signs a release on your computer |

## A ticket

1. `on_message` receives a DM. Without an open ticket, the user picks a type and
   confirms.
2. A channel named after the user and a ticket number is created. Its topic is
   the user's ID, which is how the bot finds it again.
3. A channel counts as a ticket only inside the ticket category of
   `MODMAIL_SERVER_ID`.
4. The first message in the channel describes the user, pings the staff role and
   has the **Close ticket** button. The button has a fixed ID and is registered in
   `setup_hook`, so it works after a restart.
5. `/modmail close` and the button run the same checks and the same routine in
   `core/close.py`. Relaying stops, the channel history is read, and the ticket
   and its messages are written in one transaction. The channel is deleted only
   if that succeeds.

## Messages

Every screen uses Discord's Components V2 layouts, which cannot have plain
content or embeds, so an edit replaces the whole layout. The bot pings nobody
unless a send allows it, and only the ticket header does.

A layout holds 40 components and 4000 characters. `notice` and `plain` in
`core/ui/layouts.py` cut a longer text, the blacklist lists start a new page,
and long reasons, errors and cog lists are cut where they are built. Names and
text that others wrote go through `escape` and `neutralize`.

A message is relayed as a card: the author, the text, a gallery of its images and
a link for each other file. Files are not uploaded again, so the transcript keeps
the original links. Long messages continue in further cards.

`read_relayed` in `core/ui/relay.py` is the only reader of those copies. It finds
the parts of a card by their numeric component IDs, which must not change while
tickets are open. It also reads the embeds of tickets opened before cards.
Closing and edit mirroring both use it. An invisible character between `]` and
`(` keeps text from hiding a link, and the reader removes it again.

## Staff notes

`/modmail note` opens a form and posts what was written as a card in the ticket
channel. The command and the submitted form run the same checks as closing. The
text of the card has a component ID of its own, and `read_relayed` returns
nothing for it, so a note is never stored in a transcript or changed by edit
mirroring. Nothing sends it to the user, and it is not written to the database,
because users read their transcripts on the dashboard. It is gone when the
channel is deleted.

## Errors

A failed command, button or form is answered with an apology and reported to
`LOG_CHANNEL`. A report names the command or control, the user, the error type
and the calls that led to it. It never holds the error's message, which may
quote a secret or what somebody wrote: the full traceback goes to the console.

## An update

The running bot verifies the signed manifest of the latest release, downloads and
unpacks it, and runs `launcher.py stage`, which installs its packages and records
a trial. The bot exits with code 75. The launcher starts the new version, keeps
it once it reports healthy and stays up, and otherwise goes back. Only
`launcher.py` writes `updater/state.json`. See [updating](updating.md).

## Database

PostgreSQL. The files in `schemas/` run at every start. They create missing
tables, indexes and the sequence, and replace one function and the trigger on
`users`. There are no migrations yet, so changing an existing table needs a
manual step.

| Table | Used by |
| --- | --- |
| `tickets`, `ticket_messages` | Bot writes, dashboard reads |
| `perm_blacklist`, `misc_blacklist` | Bot |
| `ticket_numbers` (sequence) | Bot |
| `users`, `sessions`, `deletion_requests`, `activity_logs`, `admin_owners` | Dashboard, created by the bot's schema files |

`tickets.id` is the Discord channel ID, and the dashboard link the bot sends
depends on it.

## Known limits

- Attached files are recorded as links, which Discord expires. The files are not
  stored.
- An edit of a message that was split over several cards is not mirrored.
- A ticket opened while the database does not answer gets number 0001. Tickets
  from before the sequence may share a number.
- The ticket category is matched by name.
- The misc blacklist is stored but nothing checks it.
