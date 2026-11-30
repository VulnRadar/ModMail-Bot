"""Reports of unexpected errors, posted to LOG_CHANNEL."""

import logging
import sys
import traceback
from pathlib import Path

import discord
from discord import app_commands

from core.config import LOG_CHANNEL
from core.ui.layouts import FOOTER, TEXT_LIMIT, heading, notice

_logger: logging.Logger = logging.getLogger(__name__)

_TITLE_LIMIT = 250
_FENCE = "```"
# The innermost calls, where the error happened.
_CALLS = 8
_ROOT = Path(__file__).resolve().parents[2]


def print_error(heading: str, error: BaseException) -> None:
    """
    Write the whole error to the console, which only the host can read.

    Parameters
    ----------
    heading : str
        What was running.
    error : BaseException
        What it raised.
    """
    _ = sys.stderr.write(f"{heading}\n")
    traceback.print_exception(error, file=sys.stderr)


def place(filename: str) -> str:
    """
    Name a source file without the folders of the server.

    Parameters
    ----------
    filename : str
        The path of the file.

    Returns
    -------
    str
        The path inside a library or the bot, otherwise its last two parts.
    """
    path = Path(filename)
    parts = path.parts
    if "site-packages" in parts:
        return "/".join(parts[parts.index("site-packages") + 1 :])
    if path.is_relative_to(_ROOT):
        return path.relative_to(_ROOT).as_posix()
    return "/".join(parts[-2:])


def _cause(error: BaseException) -> str:
    """
    Name an error and the calls that led to it, without its message.

    A message may quote a token, a password or what somebody wrote, so it is
    never posted.
    """
    if isinstance(error, app_commands.CommandInvokeError):
        error = error.original
    lines = [f"{type(error).__qualname__} (the message is in the console)"]
    lines.extend(
        f"{place(call.filename)}:{call.lineno} in {call.name}"
        for call in traceback.extract_tb(error.__traceback__)[-_CALLS:]
    )
    return "\n".join(lines)


async def send_report(
    title: str,
    interaction: discord.Interaction,
    error: BaseException,
    context: str = "",
) -> None:
    """
    Post who ran into an error, and where, to LOG_CHANNEL.

    Parameters
    ----------
    title : str
        What failed.
    interaction : discord.Interaction
        What the user did.
    error : BaseException
        What was raised.
    context : str, optional
        Lines to put in front of the report.
    """
    client = interaction.client
    channel = client.get_channel(LOG_CHANNEL) or await client.fetch_channel(
        LOG_CHANNEL
    )
    if not isinstance(channel, discord.abc.Messageable):
        _logger.warning("LOG_CHANNEL takes no messages: %s", title)
        return
    text = (
        f"{context}\nError caused by-\nAuthor Name: {interaction.user}"
        f"\nAuthor ID: {interaction.user.id}\n"
        f"\nError Type-\n{type(error)}\n"
        f"\nCause-\n{_cause(error)}"
    )
    title = title[:_TITLE_LIMIT]
    around = heading(title, _FENCE * 2, error=True)
    # A name or a label must not end the code block early.
    text = text.replace(_FENCE, "'''")
    text = text[: TEXT_LIMIT - len(FOOTER) - len(around)]
    _ = await channel.send(
        view=notice(title, f"{_FENCE}{text}{_FENCE}", error=True),
        allowed_mentions=discord.AllowedMentions.none(),
    )
