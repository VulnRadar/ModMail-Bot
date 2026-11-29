"""
Database operations for ModMail tickets and messages.
"""

import logging
from datetime import datetime
from typing import TypedDict, cast

from backend.base_db import BaseData

_logger: logging.Logger = logging.getLogger(__name__)


class MessageData(TypedDict):
    """Type definition for message data."""

    author_id: str
    author_name: str
    content: str
    is_staff: bool
    created_at: datetime


async def get_next_ticket_id() -> str:
    """
    Get the next ticket ID in 0001, 0002, 0003 format.

    Returns
    -------
    str
        The next ticket ID (e.g., "0001", "0002").
    """
    try:
        # Count existing tickets to get the next number
        # Cast fetchval result to int | None to avoid Unknown type
        result = cast(
            "int | None",
            await BaseData.db_connection.fetchval(
                "SELECT COUNT(*) FROM tickets"
            ),
        )
        count: int = 0 if result is None else result
        next_num: int = count + 1
        return f"{next_num:04d}"
    except Exception as e:
        _logger.error(f"Failed to get next ticket ID: {e}")
        return "0001"


async def save_closed_ticket(
    *,
    channel_id: str,
    channel_name: str,
    user_id: str,
    user_name: str,
    closed_by: str,
    created_at: datetime,
    closed_at: datetime,
    messages: list[MessageData],
) -> bool:
    """
    Save a closed ticket with all its messages to the database.

    Everything is written in one transaction. Saving a ticket that is
    already stored replaces its messages.

    Parameters
    ----------
    channel_id : str
        The Discord channel ID (used as ticket ID).
    channel_name : str
        The name of the channel (e.g., "username-0001").
    user_id : str
        The Discord user ID who created the ticket.
    user_name : str
        The username of the ticket creator.
    closed_by : str
        The username of who closed the ticket.
    created_at : datetime
        When the ticket was created.
    closed_at : datetime
        When the ticket was closed.
    messages : list of dict
        List of message dictionaries with keys: author_id, author_name, content, is_staff, created_at

    Returns
    -------
    bool
        True if saved successfully, False otherwise.
    """
    try:
        async with (
            BaseData.db_connection.acquire() as connection,  # pyright: ignore[reportUnknownVariableType]
            connection.transaction(),
        ):
            # Insert the ticket - matching database.sql schema exactly
            await connection.execute(
                """
                INSERT INTO tickets
                (id, channel_name, user_id, user_name, closed_by, message_count, created_at, closed_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                ON CONFLICT (id) DO UPDATE SET
                    channel_name = EXCLUDED.channel_name,
                    user_name = EXCLUDED.user_name,
                    closed_by = EXCLUDED.closed_by,
                    message_count = EXCLUDED.message_count,
                    closed_at = EXCLUDED.closed_at
                """,
                channel_id,
                channel_name,
                user_id,
                user_name,
                closed_by,
                len(messages),
                created_at,
                closed_at,
            )

            # A ticket whose channel outlived an earlier save is replaced
            await connection.execute(
                "DELETE FROM ticket_messages WHERE ticket_id = $1",
                channel_id,
            )
            await connection.executemany(
                """
                INSERT INTO ticket_messages
                (id, ticket_id, content, author_id, author_name, is_staff, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                """,
                [
                    (
                        f"{channel_id}_{idx}",  # Unique message ID
                        channel_id,
                        msg["content"],
                        msg["author_id"],
                        msg["author_name"],
                        msg["is_staff"],
                        msg["created_at"],
                    )
                    for idx, msg in enumerate(messages)
                ],
            )
    except Exception:
        _logger.exception("Failed to save ticket %s", channel_name)
        return False

    _logger.info(
        "Saved ticket %s to database with %d messages",
        channel_name,
        len(messages),
    )
    return True
