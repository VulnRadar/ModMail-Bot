from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast

from asyncpg import ConnectionDoesNotExistError, Pool, connection, protocol

if TYPE_CHECKING:
    from asyncpg import Connection

from typing import override

_logger: logging.Logger = logging.getLogger(__name__)


class BasePool(Pool):
    """A connection pool that tries a query again after a lost connection."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # asyncpg ships no types for the pool's arguments
        super().__init__(*args, **kwargs)  # pyright: ignore[reportAny]

    async def __retry_once(  # pyright: ignore[reportAny]  # no types
        self,
        method: Callable[..., Awaitable[Any]],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """|coro|

        Calls and awaits the method with passed args & kwargs.
        If the connection was lost, it waits a moment and calls it once more.
        The pool opens a new connection in place of the lost one.

        Parameters
        ----------
        method: Callable[..., Awaitable[Any]]
            The method associated with :class:`asyncpg.Pool`.
        """
        try:
            return await method(*args, **kwargs)
        except ConnectionDoesNotExistError:
            _logger.warning(
                "Lost the database connection in %s. Trying once more.",
                method.__name__,
            )
            await asyncio.sleep(3)
            return await method(*args, **kwargs)  # pyright: ignore[reportAny]

    @override
    async def execute(
        self, query: str, *args: Any, timeout: float | None = None
    ) -> str:
        """
        Execute a command (such as an INSERT or UPDATE) with optional parameters.

        Parameters
        ----------
        query : str
            The SQL query to execute.
        *args : Any
            Positional arguments for the query.
        timeout : float | None, optional
            Timeout for the execution, by default None.

        Returns
        -------
        str
            The status string returned by the database.
        """
        return await self.__retry_once(
            super().execute,  # pyright: ignore[reportUnknownArgumentType]
            query,
            *args,
            timeout=timeout,
        )

    @override
    async def fetch(
        self,
        query: str,
        *args: Any,
        timeout: float | None = None,
        record_class: type[Any] | None = None,
    ) -> list[Any]:
        """
        Fetch multiple records for the given query.

        Parameters
        ----------
        query : str
            The SQL query to execute.
        *args : Any
            Positional arguments for the query.
        timeout : float | None, optional
            Timeout for the fetch, by default None.
        record_class : type[Any] | None, optional
            Class to use for returned records, by default None.

        Returns
        -------
        list[Any]
            A list of records fetched from the database.
        """
        return await self.__retry_once(
            super().fetch,  # pyright: ignore[reportUnknownArgumentType]
            query,
            *args,
            timeout=timeout,
            record_class=record_class,
        )

    @override
    async def fetchrow(
        self,
        query: str,
        *args: Any,
        timeout: float | None = None,
        record_class: type[Any] | None = None,
    ) -> Any:
        """
        Fetch a single record for the given query.

        Parameters
        ----------
        query : str
            The SQL query to execute.
        *args : Any
            Positional arguments for the query.
        timeout : float | None, optional
            Timeout for the fetch, by default None.
        record_class : type[Any] | None, optional
            Class to use for the returned record, by default None.

        Returns
        -------
        Any
            A single record fetched from the database.
        """
        return await self.__retry_once(
            super().fetchrow,  # pyright: ignore[reportUnknownArgumentType]
            query,
            *args,
            timeout=timeout,
            record_class=record_class,
        )

    @override
    async def fetchval(
        self,
        query: str,
        *args: object,
        column: int = 0,
        timeout: float | None = None,
    ) -> object:
        """
        Fetch a single value for the given query.

        Parameters
        ----------
        query : str
            The SQL query to execute.
        *args : object
            Positional arguments for the query.
        column : int, optional
            Which column of the record to return, by default the first.
        timeout : float | None, optional
            Timeout for the fetch, by default None.

        Returns
        -------
        object
            The value, or None if there is no record.
        """
        return cast(
            "object",
            await self.__retry_once(
                super().fetchval,  # pyright: ignore[reportUnknownArgumentType, reportUnknownMemberType]  # no types
                query,
                *args,
                column=column,
                timeout=timeout,
            ),
        )


def create_base_pool(
    dsn: str | None = None,
    *,
    min_size: int = 10,
    max_size: int = 10,
    max_queries: int = 50000,
    max_inactive_connection_lifetime: float = 300.0,
    setup: Callable[..., Awaitable[None]] | None = None,
    init: Callable[..., Awaitable[None]] | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
    connection_class: type[Connection] = connection.Connection,
    record_class: type[protocol.Record] = protocol.Record,
    **connect_kwargs: Any,
) -> BasePool:
    r"""
    Create a connection pool.

    Can be used either with an ``async with`` block:

    .. code-block:: python

        async with asyncpg.create_pool(user='postgres',
                                       command_timeout=60) as pool:
            await pool.fetch('SELECT 1')

    Or to perform multiple operations on a single connection:

    .. code-block:: python

        async with asyncpg.create_pool(user='postgres',
                                       command_timeout=60) as pool:
            async with pool.acquire() as con:
                await con.execute('''
                   CREATE TABLE names (
                      id serial PRIMARY KEY,
                      name VARCHAR (255) NOT NULL)
                ''')
                await con.fetch('SELECT 1')

    Or directly with ``await`` (not recommended):

    .. code-block:: python

        pool = await asyncpg.create_pool(user='postgres', command_timeout=60)
        con = await pool.acquire()
        try:
            await con.fetch('SELECT 1')
        finally:
            await pool.release(con)

    .. warning::
        Prepared statements and cursors returned by
        :meth:`Connection.prepare() <asyncpg.connection.Connection.prepare>`
        and :meth:`Connection.cursor() <asyncpg.connection.Connection.cursor>`
        become invalid once the connection is released.  Likewise, all
        notification and log listeners are removed, and ``asyncpg`` will
        issue a warning if there are any listener callbacks registered on a
        connection that is being released to the pool.

    :param str dsn:
        Connection arguments specified using as a single string in
        the following format:
        ``postgres://user:pass@host:port/database?option=value``.

    :param \*\*connect_kwargs:
        Keyword arguments for the :func:`~asyncpg.connection.connect`
        function.

    :param Connection connection_class:
        The class to use for connections.  Must be a subclass of
        :class:`~asyncpg.connection.Connection`.

    :param type record_class:
        If specified, the class to use for records returned by queries on
        the connections in this pool.  Must be a subclass of
        :class:`~asyncpg.Record`.

    :param int min_size:
        Number of connection the pool will be initialized with.

    :param int max_size:
        Max number of connections in the pool.

    :param int max_queries:
        Number of queries after a connection is closed and replaced
        with a new connection.

    :param float max_inactive_connection_lifetime:
        Number of seconds after which inactive connections in the
        pool will be closed.  Pass ``0`` to disable this mechanism.

    :param coroutine setup:
        A coroutine to prepare a connection right before it is returned
        from :meth:`Pool.acquire() <pool.Pool.acquire>`.  An example use
        case would be to automatically set up notifications listeners for
        all connections of a pool.

    :param coroutine init:
        A coroutine to initialize a connection when it is created.
        An example use case would be to setup type codecs with
        :meth:`Connection.set_builtin_type_codec() <\
        asyncpg.connection.Connection.set_builtin_type_codec>`
        or :meth:`Connection.set_type_codec() <\
        asyncpg.connection.Connection.set_type_codec>`.

    :param loop:
        An asyncio event loop instance.  If ``None``, the default
        event loop will be used.

    :return: An instance of :class:`~asyncpg.pool.Pool`.

    .. versionchanged:: 0.10.0
       An :exc:`~asyncpg.exceptions.InterfaceError` will be raised on any
       attempted operation on a released connection.

    .. versionchanged:: 0.13.0
       An :exc:`~asyncpg.exceptions.InterfaceError` will be raised on any
       attempted operation on a prepared statement or a cursor created
       on a connection that has been released to the pool.

    .. versionchanged:: 0.13.0
       An :exc:`~asyncpg.exceptions.InterfaceWarning` will be produced
       if there are any active listeners (added via
       :meth:`Connection.add_listener()
       <asyncpg.connection.Connection.add_listener>`
       or :meth:`Connection.add_log_listener()
       <asyncpg.connection.Connection.add_log_listener>`) present on the
       connection at the moment of its release to the pool.

    .. versionchanged:: 0.22.0
       Added the *record_class* parameter.
    """
    return BasePool(
        dsn,
        connection_class=connection_class,
        record_class=record_class,
        min_size=min_size,
        max_size=max_size,
        max_queries=max_queries,
        loop=loop,
        setup=setup,
        init=init,
        max_inactive_connection_lifetime=max_inactive_connection_lifetime,
        **connect_kwargs,
    )
