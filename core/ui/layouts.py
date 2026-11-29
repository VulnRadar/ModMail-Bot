"""The Components V2 boxes the bot's messages are built from."""

import re
from typing import Any

import discord

from core.config import (
    APPEAL_URL,
    ERROR_COLOR,
    FOOTER_TEXT,
    MAIN_COLOR,
    SUCCESS_COLOR,
    BotData,
)
from core.emojis import GREEN_CHECK, RED_CROSS

# Where an embed had a footer, a layout has this small line.
FOOTER: str = f"-# {FOOTER_TEXT}"
# All the text of one Components V2 message.
TEXT_LIMIT = 4000
# As much of a reason or a state error as one screen shows.
REASON_LIMIT = 1024
_SPECIAL = r"[\\`*_~|\[\]]"


def neutralize(text: str) -> str:
    """
    Make Discord show a hidden link as it was written.

    Parameters
    ----------
    text : str
        Text somebody else wrote.

    Returns
    -------
    str
        The text, where "[text](link)" no longer hides the link.
    """
    # "[text](link)" shows only the text. An invisible character between the
    # brackets makes Discord show the whole thing, link included.
    return text.replace("](", "]\u200b(")


def escape(text: str) -> str:
    """
    Keep a name from being read as markdown.

    Parameters
    ----------
    text : str
        A name.

    Returns
    -------
    str
        The name with a backslash before each markdown character.
    """
    return re.sub(f"({_SPECIAL})", r"\\\1", text)


def unescape(text: str) -> str:
    """
    Undo :func:`escape`.

    Parameters
    ----------
    text : str
        An escaped name.

    Returns
    -------
    str
        The name.
    """
    return re.sub(rf"\\({_SPECIAL})", r"\1", text)


def clip(text: str, limit: int) -> str:
    """
    Cut a text that is longer than the limit, and mark the cut.

    Parameters
    ----------
    text : str
        The text.
    limit : int
        The most characters to return, at least three.

    Returns
    -------
    str
        The text, or its start followed by three dots.
    """
    return text if len(text) <= limit else f"{text[: limit - 3]}..."


def box(
    *items: discord.ui.Item[Any],  # pyright: ignore[reportExplicitAny]  # discord.py's type
    error: bool = False,
    success: bool = False,
) -> discord.ui.Container[discord.ui.LayoutView]:
    """
    Put items in a colored container that ends with the bot's footer.

    Parameters
    ----------
    *items : discord.ui.Item
        What the container shows, from top to bottom.
    error : bool, optional
        Whether to use the color of refusals and failures.
    success : bool, optional
        Whether to use the color of what worked.

    Returns
    -------
    discord.ui.Container
        The container.
    """
    color = SUCCESS_COLOR if success else MAIN_COLOR
    return discord.ui.Container(
        *items,
        discord.ui.TextDisplay(FOOTER),
        accent_colour=ERROR_COLOR if error else color,
    )


def profile(
    text: str, avatar_url: str, *, text_id: int | None = None
) -> discord.ui.Section[discord.ui.LayoutView]:
    """
    Put somebody's picture beside a text.

    Parameters
    ----------
    text : str
        The text.
    avatar_url : str
        The picture.
    text_id : int, optional
        The component ID of the text.

    Returns
    -------
    discord.ui.Section
        The text with the picture as its thumbnail.
    """
    words: discord.ui.TextDisplay[discord.ui.LayoutView] = (
        discord.ui.TextDisplay(text, id=text_id)
    )
    picture: discord.ui.Thumbnail[discord.ui.LayoutView] = (
        discord.ui.Thumbnail(avatar_url)
    )
    return discord.ui.Section(words, accessory=picture)


def heading(
    title: str, text: str, *, error: bool = False, success: bool = False
) -> str:
    """
    Write a title and the text below it.

    Parameters
    ----------
    title : str
        The title.
    text : str
        The text.
    error : bool, optional
        Whether to put the error mark in front of the title.
    success : bool, optional
        Whether to put the success mark in front of the title.

    Returns
    -------
    str
        Markdown for one text component.
    """
    if error:
        title = f"{RED_CROSS} {title}"
    elif success:
        title = f"{GREEN_CHECK} {title}"
    return f"### {title}\n{text}"


def _boxed(text: str, *, error: bool, success: bool) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView()
    words: discord.ui.TextDisplay[discord.ui.LayoutView] = (
        discord.ui.TextDisplay(clip(text, TEXT_LIMIT - len(FOOTER)))
    )
    view.add_item(box(words, error=error, success=success))
    return view


def notice(
    title: str, text: str, *, error: bool = False, success: bool = False
) -> discord.ui.LayoutView:
    """
    Build a message that only tells somebody something.

    A text too long for one message is cut.

    Parameters
    ----------
    title : str
        The title.
    text : str
        The text.
    error : bool, optional
        Whether it is about something refused or gone wrong.
    success : bool, optional
        Whether it is about something that worked.

    Returns
    -------
    discord.ui.LayoutView
        The message.
    """
    return _boxed(
        heading(title, text, error=error, success=success),
        error=error,
        success=success,
    )


def plain(
    text: str, *, error: bool = False, success: bool = False
) -> discord.ui.LayoutView:
    """
    Build a message of one text without a title.

    A text too long for one message is cut.

    Parameters
    ----------
    text : str
        The text.
    error : bool, optional
        Whether it is about something refused or gone wrong.
    success : bool, optional
        Whether it is about something that worked.

    Returns
    -------
    discord.ui.LayoutView
        The message.
    """
    return _boxed(text, error=error, success=success)


def blacklist_notice() -> discord.ui.LayoutView:
    """
    Tell somebody on the blacklist that the bot will not serve them.

    Returns
    -------
    discord.ui.LayoutView
        The notice.
    """
    text = (
        "You are blacklisted from using this bot.\n\n"
        "**Appeal**\n"
        "You may appeal this decision by visiting our website and clicking "
        f"[this link]({APPEAL_URL}). Please provide a detailed explanation "
        "of your situation.\n\n"
        "**More Information**\n"
        "If you think this is a mistake, please join our "
        f"[support server]({BotData.SUPPORT_SERVER})."
    )
    return notice("Sorry...", text, error=True)
