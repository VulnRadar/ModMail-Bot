"""Rules for which channels are tickets and who may handle them."""

import asyncio
from collections import defaultdict
from collections.abc import Generator
from contextlib import contextmanager

import discord

from core.config import (
    MODMAIL_CATEGORY_NAME,
    MODMAIL_SERVER_ID,
    MODMAIL_STAFF_ROLE_IDS,
)

_closing: set[int] = set()
_delivery_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


def delivery_lock(channel_id: int) -> asyncio.Lock:
    """
    Get the lock held while a message is delivered into a ticket.

    Closing takes the same lock, so a delivery that has already started
    reaches the channel before the transcript is read.

    Parameters
    ----------
    channel_id : int
        The ticket channel.

    Returns
    -------
    asyncio.Lock
        The lock of that channel.
    """
    return _delivery_locks[channel_id]


def is_closing(channel_id: int) -> bool:
    """
    Check whether a ticket is being closed right now.

    Parameters
    ----------
    channel_id : int
        The ticket channel.

    Returns
    -------
    bool
        True while a close is in progress.
    """
    return channel_id in _closing


@contextmanager
def closing(channel_id: int) -> Generator[None]:
    """
    Mark a ticket as closing for the length of the block.

    Parameters
    ----------
    channel_id : int
        The ticket channel.

    Yields
    ------
    None
        Control, while the ticket counts as closing.
    """
    _closing.add(channel_id)
    try:
        yield
    finally:
        _closing.discard(channel_id)


def is_ticket_channel(channel: discord.TextChannel) -> bool:
    """
    Check that a channel sits where ModMail tickets live.

    Parameters
    ----------
    channel : discord.TextChannel
        The channel to check.

    Returns
    -------
    bool
        True if the channel is in the ModMail category of the ModMail
        server.
    """
    category = channel.category
    return (
        channel.guild.id == MODMAIL_SERVER_ID
        and category is not None
        and category.name == MODMAIL_CATEGORY_NAME
    )


def ticket_user_id(channel: discord.TextChannel) -> int | None:
    """
    Get the ID of the user a ticket channel belongs to.

    Parameters
    ----------
    channel : discord.TextChannel
        The channel to read.

    Returns
    -------
    int or None
        The user ID from the channel topic, or None if the channel is not a
        ticket.
    """
    topic = channel.topic
    if topic is None or not topic.isdecimal():
        return None
    if not is_ticket_channel(channel):
        return None
    return int(topic)


def find_ticket_channel(
    guild: discord.Guild, user_id: int
) -> discord.TextChannel | None:
    """
    Find the open ticket channel of a user.

    Parameters
    ----------
    guild : discord.Guild
        The ModMail server.
    user_id : int
        The user whose ticket to find.

    Returns
    -------
    discord.TextChannel or None
        The ticket channel, or None if the user has no open ticket.
    """
    return next(
        (
            channel
            for channel in guild.text_channels
            if ticket_user_id(channel) == user_id
        ),
        None,
    )


def can_handle_tickets(member: discord.Member) -> bool:
    """
    Check whether a member may handle tickets.

    Parameters
    ----------
    member : discord.Member
        The member to check.

    Returns
    -------
    bool
        True for administrators and members with a ModMail staff role.
    """
    return member.guild_permissions.administrator or any(
        role.id in MODMAIL_STAFF_ROLE_IDS for role in member.roles
    )
