import datetime
import functools
import random
from collections.abc import Callable, Coroutine
from typing import Any, ParamSpec, TypeAlias, TypeVar

import discord
from discord import Interaction

from core.config import OWNER_IDS
from core.ui.layouts import plain

OptionalUser: TypeAlias = discord.Member | discord.User | int | None
OptionalCommand: TypeAlias = str | None

P = ParamSpec("P")
T = TypeVar("T")

cooldown_data: dict[str, dict[int | str, Any]] = {"users": {}}
COOLDOWN_TEXTS: tuple[str, ...] = (
    "Chill, the command will be available {}",
    "What's the hurry? The command will be available {}.",
    "I appreciate your enthusiasm but the command can be used {}.",
    "Take a deep breath in, a deep breath out. The command will be available {}.",
)


class CoolDown:
    @staticmethod
    def cool_down(
        time: int, owner_bypass: bool = False
    ) -> Callable[
        [Callable[P, Coroutine[Any, Any, T]]],
        Callable[P, Coroutine[Any, Any, T | None]],
    ]:
        """A command decorator to handle cool downs and cool down replies automatically.

        Parameters
        ----------
        time: :class:`int`
            How long for the cool down to last in seconds.
        owner_bypass: :class:`bool`, default `False`
            Whether to allow bypassing the cooldown for owners. Optional and defaults to False.

        Returns
        -------
        Optional[:class:`DatabaseClass`]
            A :class:`DatabaseClass` of containing the required attributes.
            Returns `None` when the record doesn't exist and `auto_create` is set to `False`.
        """

        def decorator(
            func: Callable[P, Coroutine[Any, Any, T]],
        ) -> Callable[P, Coroutine[Any, Any, T | None]]:
            @functools.wraps(func)
            async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T | None:
                nonlocal time

                interaction: Interaction = args[1]  # type: ignore[assignment]
                cooldown_check = CoolDown.check(interaction)

                if cooldown_check[0] or (
                    owner_bypass and interaction.user.id in OWNER_IDS
                ):
                    CoolDown.add(time, interaction)
                    return await func(*args, **kwargs)
                cooldown_text = random.choice(COOLDOWN_TEXTS).format(
                    cooldown_check[1]
                )
                await interaction.response.send_message(
                    view=plain(cooldown_text, error=True), ephemeral=True
                )
                return None

            return wrapper

        return decorator

    @staticmethod
    def add(
        time_: int,
        interaction: Interaction,
        user: OptionalUser = None,
        command: OptionalCommand = None,
    ) -> None:
        """
        Adds the cool down to the user
        @command_: The command's name
        @interaction : The Interaction of the user
        """
        """A command decorator to handle cool downs and cool down replies automatically.

        Parameters
        ----------
        time_: :class:`int`
            How long for the cool down to last in seconds.

        interaction: :class:`discord.Interaction`
            The Interaction of the user

        Returns
        --------
        Optional[:class:`DatabaseClass`]
            A :class:`DatabaseClass` of containing the required attributes.
            Returns `None` when the record doesn't exist and `auto_create` is set to `False`.
        """

        if user is not None:
            assert isinstance(user, (discord.Member, discord.User, int)), (
                f"Expected [discord.Member, discord.User, int] instead got {type(user)}"
            )

            if isinstance(user, (discord.Member, discord.User)):
                user = user.id
        else:
            user = interaction.user.id
        command = (
            interaction.command.name
            if command is None and interaction.command
            else command
        )
        if command is None:
            return
        current = datetime.datetime.now()

        cooldown_data["users"].setdefault(command, {})
        cooldown_data["users"][command][user] = current + datetime.timedelta(
            seconds=time_
        )

    @staticmethod
    def check(
        interaction: Interaction,
        user: OptionalUser = None,
        command: OptionalCommand = None,
    ) -> tuple[bool, str | None]:
        """
        Checks whether the user is under a cool down or not
        @command_: The command's name
        @interaction : The Interaction of the user
        """
        if user is not None:
            assert isinstance(user, (discord.Member, discord.User, int)), (
                f"Expected [discord.Member, discord.User, int] instead got {type(user)}"
            )

            if isinstance(user, (discord.Member, discord.User)):
                user = user.id
        else:
            user = interaction.user.id
        command = (
            interaction.command.name
            if command is None and interaction.command
            else command
        )
        if command is None:
            return (True, None)
        current = datetime.datetime.now()

        try:
            cooldown: datetime.datetime = cooldown_data["users"][command][user]
        except KeyError:
            return (True, None)

        if current > cooldown:
            try:
                del cooldown_data["users"][command][user]
            except KeyError:
                pass
            finally:
                return (True, None)

        else:
            cooldown_str = f"<t:{round(cooldown.timestamp())}:R>"
            return (False, cooldown_str)

    @staticmethod
    def reset(
        interaction: Interaction,
        user: OptionalUser = None,
        command: OptionalCommand = None,
    ) -> None:
        """
        Removes the cool down from the user
        @command_: The command's name
        @interaction : The Interaction of the user
        """
        if user is not None:
            assert isinstance(user, (discord.Member, discord.User, int)), (
                f"Expected [discord.Member, discord.User, int] instead got {type(user)}"
            )

            if isinstance(user, (discord.Member, discord.User)):
                user = user.id
        else:
            user = interaction.user.id
        command = (
            interaction.command.name
            if command is None and interaction.command
            else command
        )
        if command is None:
            return

        try:
            del cooldown_data["users"][command][user]
        except KeyError:
            pass
