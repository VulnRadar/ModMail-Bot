"""
The schema files and queries on a real PostgreSQL server.

Skipped unless TEST_DATABASE_URL names a server on this machine. Each test
works in a schema of its own and removes it afterwards.
"""

import os
import secrets
import ssl
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from discord import app_commands

from backend.base_db import BaseData
from backend.base_pg import BasePool, create_base_pool
from backend.tickets_db import get_next_ticket_id, save_closed_ticket
from cogs.commands.owner import OwnerCommands
from core.blacklist import MISC, PERMANENT, Blacklist
from tests.ui_helpers import interaction, shown

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

URL = os.getenv("TEST_DATABASE_URL", "")
PORT = urlsplit(URL).port
# The certificate of that server, made out to localhost.
CA = os.getenv("TEST_DATABASE_CA", "")
SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"

pytestmark = pytest.mark.skipif(not URL, reason="needs TEST_DATABASE_URL")


async def _start(pool: BasePool) -> None:
    """Run the schema files, as every start of the bot does."""
    for file in sorted(SCHEMAS.iterdir()):
        await pool.execute(file.read_text("utf-8"))


async def _save(channel_id: str, name: str, *texts: str) -> bool:
    now = datetime.now(UTC)
    return await save_closed_ticket(
        channel_id=channel_id,
        channel_name=name,
        user_id="5",
        user_name="user",
        closed_by="staff",
        created_at=now,
        closed_at=now,
        messages=[
            {
                "author_id": "5",
                "author_name": "user",
                "content": text,
                "is_staff": False,
                "created_at": now,
            }
            for text in texts
        ],
    )


@pytest_asyncio.fixture
async def pool(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[BasePool]:
    """Connect the bot to an empty schema."""
    assert urlsplit(URL).hostname in {"localhost", "127.0.0.1"}
    name = f"test_{secrets.token_hex(8)}"
    async with create_base_pool(
        URL, min_size=1, max_size=2, server_settings={"search_path": name}
    ) as connected:
        await connected.execute(f"CREATE SCHEMA {name}")
        # Before a test deletes anything.
        assert await connected.fetchval("SELECT current_schema()") == name
        monkeypatch.setattr(BaseData, "db_connection", connected)
        try:
            yield connected
        finally:
            await connected.execute(f"DROP SCHEMA {name} CASCADE")


async def test_numbers_start_at_one_and_go_on_after_a_restart(
    pool: BasePool,
) -> None:
    await _start(pool)

    assert [await get_next_ticket_id() for _ in range(2)] == ["0001", "0002"]

    await _start(pool)

    assert await get_next_ticket_id() == "0003"


async def test_numbers_catch_up_with_an_older_version(
    pool: BasePool,
) -> None:
    await _start(pool)
    await _save("10", "user-0001")
    await _save("11", "user-0002")

    # A ticket that was open during the update may have number 3.
    await _start(pool)
    await _start(pool)
    assert await get_next_ticket_id() == "0004"

    # The same after going back to that version for a while.
    for number in range(12, 16):
        await _save(str(number), f"user-{number}")
    await _start(pool)
    assert await get_next_ticket_id() == "0008"

    # And when that version's next number is also the next one here.
    for number in range(16, 18):
        await _save(str(number), f"user-{number}")
    await _start(pool)
    assert await get_next_ticket_id() == "0010"


async def test_numbers_follow_the_highest_one_used_before(
    pool: BasePool,
) -> None:
    await _start(pool)
    # The others were deleted.
    await _save("10", "user-0007")
    await _save("11", "order-20261230")

    await _start(pool)
    assert await get_next_ticket_id() == "0009"

    # A channel renamed by staff.
    await _save("12", "bug-2026")
    await _start(pool)
    assert await get_next_ticket_id() == "0010"


async def test_a_deleted_ticket_does_not_free_its_number(
    pool: BasePool,
) -> None:
    await _start(pool)
    number = await get_next_ticket_id()
    await _save("10", f"user-{number}")
    await pool.execute("DELETE FROM tickets")

    await _start(pool)

    assert await get_next_ticket_id() == "0002"


async def test_saving_a_ticket_again_replaces_its_messages(
    pool: BasePool,
) -> None:
    await _start(pool)

    assert await _save("10", "user-0001", "one", "two")
    assert await _save("10", "user-0001", "three")

    rows = cast(
        "list[dict[str, object]]",
        await pool.fetch("SELECT content FROM ticket_messages"),
    )
    assert [row["content"] for row in rows] == ["three"]
    assert await pool.fetchval("SELECT message_count FROM tickets") == 1


@pytest.mark.parametrize("blacklist", [PERMANENT, MISC])
async def test_the_blacklist_statements(
    pool: BasePool, blacklist: Blacklist
) -> None:
    await _start(pool)
    user_id = 555555555555555555

    await pool.execute(blacklist.add, user_id, "first")
    await pool.execute(blacklist.add, user_id, "second")

    rows = cast("list[dict[str, object]]", await pool.fetch(blacklist.fetch))
    assert [dict(row) for row in rows] == [
        {"user_id": user_id, "reason": "first"}
    ]
    assert await pool.fetchrow(blacklist.find, user_id)

    await pool.execute(blacklist.remove, user_id)

    assert await pool.fetchrow(blacklist.find, user_id) is None


async def test_resetting_the_sequences_goes_on_after_the_highest_id(
    pool: BasePool,
) -> None:
    await _start(pool)
    await get_next_ticket_id()
    # Copied from another database, so the sequence does not know it.
    await pool.execute(
        "INSERT INTO deletion_requests (id, user_id) VALUES (41, '5')"
    )
    item = interaction(1)
    item.client.owner_ids = {1}
    command = OwnerCommands.owner_cmds.get_command("reset-sequences")
    assert isinstance(command, app_commands.Command)

    await cast("Callable[..., Awaitable[None]]", command.callback)(
        OwnerCommands(MagicMock()), item
    )

    assert shown(item.followup.send.await_args) == (
        "Sequences have been reset successfully."
    )
    request = await pool.fetchval(
        "INSERT INTO deletion_requests (user_id) VALUES ('5') RETURNING id"
    )
    assert request == 42
    # A table without rows still starts at one.
    log = await pool.fetchval(
        """
        INSERT INTO activity_logs (admin_id, admin_username, action_type)
        VALUES ('1', 'admin', 'test') RETURNING id
        """
    )
    assert log == 1
    assert await get_next_ticket_id() == "0002"


@pytest.mark.skipif(not CA, reason="needs TEST_DATABASE_CA")
@pytest.mark.parametrize(
    ("setting", "host", "encrypted"),
    [
        ("disable", "localhost", False),
        ("prefer", "localhost", True),
        ("require", "localhost", True),
        ("verify-ca", "127.0.0.1", True),
        ("verify-full", "localhost", True),
    ],
)
async def test_the_connection_is_encrypted_as_set(
    setting: str,
    host: str,
    encrypted: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PGSSLROOTCERT", CA)

    async with create_base_pool(
        URL, host=host, port=PORT, min_size=1, max_size=1, ssl=setting
    ) as pool:
        assert (
            await pool.fetchval(
                "SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
            )
            is encrypted
        )


@pytest.mark.skipif(not CA, reason="needs TEST_DATABASE_CA")
@pytest.mark.parametrize(
    ("setting", "host", "authority"),
    [
        # The certificate names another host.
        ("verify-full", "127.0.0.1", CA),
        # It comes from another authority.
        ("verify-ca", "localhost", "/etc/ssl/certs/ISRG_Root_X1.pem"),
    ],
)
async def test_a_server_that_cannot_prove_itself_is_refused(
    setting: str,
    host: str,
    authority: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PGSSLROOTCERT", authority)

    with pytest.raises(ssl.SSLCertVerificationError):
        await create_base_pool(
            URL, host=host, port=PORT, min_size=1, max_size=1, ssl=setting
        )
