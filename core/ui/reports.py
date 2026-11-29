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


def _cause(error: BaseException) -> str:
    """
    Name an error and the calls that led to it, without its message.

    A message may quote a token, a password or what somebody wrote, so it is
    never posted.
    """
    if isinstance(error, app_commands.CommandInvokeError):
        error = error.original
    lines = [f"{type(error).__qualname__} (the message is in the console)"]
    for call in traceback.extract_tb(error.__traceback__)[-_CALLS:]:
        where = "/".join(Path(call.filename).parts[-3:])
        lines.append(f"{where}:{call.lineno} in {call.name}")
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
    trace = error.__traceback__
    text = (
        f"{context}\nError caused by-\nAuthor Name: {interaction.user}"
        f"\nAuthor ID: {interaction.user.id}\n"
        f"\nError Type-\n{type(error)}\n"
        f"\nError Type Description-\n{trace.tb_frame if trace else None}\n"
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
