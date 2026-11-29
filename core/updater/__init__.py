"""Install signed releases of the bot, see docs/updating.md."""


class UpdateError(Exception):
    """
    Why an update step was refused or failed, and what to do about it.

    The message is shown to the person who ran the command and posted to the
    log channel, so it never holds a secret.
    """
