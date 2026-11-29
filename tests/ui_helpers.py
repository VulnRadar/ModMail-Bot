"""Stand-ins for an interaction, for the view and command tests."""

from typing import Any, cast, final
from unittest.mock import AsyncMock, MagicMock

import discord

from core.ui.layouts import FOOTER
from tests.conftest import text_of
from tests.helpers import within_limits

PRESSER = 4242


@final
class Response:
    """The first answer to an interaction, which Discord accepts once."""

    def __init__(self, *, done: bool = False) -> None:
        """Start unanswered unless told."""
        self.done = done
        self.send_message = AsyncMock(side_effect=self._answer)
        self.edit_message = AsyncMock(side_effect=self._answer)
        self.defer = AsyncMock(side_effect=self._answer)
        self.send_modal = AsyncMock(side_effect=self._answer)

    def is_done(self) -> bool:
        """Say whether the interaction was answered."""
        return self.done

    def _answer(self, *_: object, **__: object) -> None:
        if self.done:
            raise discord.InteractionResponded(MagicMock())
        self.done = True


def interaction(user: int = PRESSER, *, done: bool = False) -> MagicMock:
    """Build a command or button press, with a log channel to report to."""
    item = MagicMock(spec=discord.Interaction)
    item.user = MagicMock()
    item.user.id = user
    item.user.__str__.return_value = "someone"
    item.response = Response(done=done)
    item.followup = MagicMock()
    item.followup.send = AsyncMock()
    item.followup.edit_message = AsyncMock()
    item.original_response = AsyncMock()
    item.edit_original_response = AsyncMock()
    item.command = None
    item.client = MagicMock()
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock()
    item.client.get_channel.return_value = channel
    return item


def _arguments(call: object) -> tuple[tuple[object, ...], dict[str, Any]]:
    """Split a recorded mock call into what was passed to it."""
    return cast("tuple[tuple[object, ...], dict[str, Any]]", call)


def shown(call: object) -> str:
    """
    Return the text of the one layout of a send or edit, without the footer.

    A layout message takes no content or embeds, and must fit Discord.
    """
    args, kwargs = _arguments(call)
    assert not {"content", "embed", "embeds"} & set(kwargs)
    assert not any(isinstance(arg, str) for arg in args)
    view = kwargs["view"]
    within_limits(view)
    return text_of(view).removesuffix(f"\n{FOOTER}")


def accent(call: object) -> int:
    """Return the color of the box of a sent layout."""
    (found,) = [
        item
        for item in _arguments(call)[1]["view"].children
        if isinstance(item, discord.ui.Container)
    ]
    colour = found.accent_colour
    assert colour is not None
    return int(colour)


def report(item: MagicMock) -> str:
    """Return the one report posted for this interaction, checking pings."""
    send = item.client.get_channel.return_value.send
    send.assert_awaited_once()
    mentions = send.await_args.kwargs["allowed_mentions"]
    assert mentions.to_dict() == discord.AllowedMentions.none().to_dict()
    return shown(send.await_args)
