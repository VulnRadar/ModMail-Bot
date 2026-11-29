# Security policy

## Reporting a problem

Please report security problems privately: use **Report a vulnerability** on
this repository's Security tab, email security@vulnradar.dev, or write through
[vulnradar.dev/contact](https://vulnradar.dev/contact). Do not open a public
issue, and do not post details in a Discord channel.

Say what you found, how to reproduce it and what it affects. Do not read, change
or delete other people's tickets while testing.

## Supported versions

Fixes go to `main` and to the latest release.

## Handling secrets

- The bot token and database login live in `.env` or in the host's environment.
  They never go into git.
- The same holds for the GitHub token used for [updating](docs/updating.md). It
  can only read this repository.
- The private release signing key stays on its owner's computer, protected by a
  passphrase. It never goes into git or onto the server: whoever holds it can
  run code there.
- If a secret is ever committed or shared, replace it first, then remove it.
- Ticket transcripts contain personal data. Give database access only to the bot
  and the dashboard.
