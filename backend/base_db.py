from __future__ import annotations

import json
import logging
import traceback
from typing import TYPE_CHECKING, Any, TypeVar

from discord.utils import MISSING

from backend.errors import DBConnectionException

if TYPE_CHECKING:
    from datetime import datetime
    from typing import Self

    from backend.base_pg import BasePool

    _T = TypeVar("_T", str, bytes, bytearray)

_logger: logging.Logger = logging.getLogger(__name__)


class BaseData:
    """
    Base class for all databases connected via PostgreSQL.

    Attributes
    ----------
    db_connection
        An active database pool connection. Remains `None` if not connected.
    """

    db_connection: BasePool = MISSING

    def __new__(cls, *args: Any, **kwargs: Any) -> Self:
        if not cls.db_connection:
            if cls.db_connection.is_closing():
                stack_trace = "".join(traceback.format_stack())
                _logger.warning(
                    "Connection to database is closing.\nStack trace:\n%s",
                    stack_trace,
                )
        else:
            _logger.info("Database is not connected.")

        if cls.db_connection is MISSING:
            error_code = 1
            raise DBConnectionException(
                f"Database is not connected [{error_code=}]",
                error_code=error_code,
            )

        if cls.db_connection.is_closing():
            error_code = 2
            raise DBConnectionException(
                f"Database connection is closed / closing [{error_code=}]",
                error_code=error_code,
            )

        return super().__new__(cls)

    @staticmethod
    def _json_loader(obj: _T) -> _T | dict[str, Any]:
        if not isinstance(obj, (str, bytes, bytearray)):
            return obj  # pyright: ignore[reportUnreachable]
        try:
            loaded_obj = json.loads(obj)
        except (TypeError, json.decoder.JSONDecodeError):
            return obj
        return loaded_obj

    @staticmethod
    def _parse_datetime_for_db(datetime: datetime) -> str:
        """
        Format a datetime object to a naive datetime string suitable for database insertion.

        Parameters
        ----------
        datetime : datetime
            The datetime object to format.

        Returns
        -------
        str
            A naive datetime string formatted as '%Y-%m-%d %H:%M:%S'.
        """
        # Removes the hassle of having to deal with asyncpg demanding for naive
        # datetimes.
        return datetime.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
