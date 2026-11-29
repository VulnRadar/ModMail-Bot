"""
Carry a message across a ticket as a card, and read the card back.

The text of the sender sits in a component of its own, so it cannot pose as
the author line or the footer. Cards are read by the numeric IDs of their
components. Tickets opened before cards hold embeds, which are read too.
Staff note cards are built here and are never read as copies.
"""

from collections.abc import Iterator, Sequence
from typing import Any, NamedTuple

import discord

from core.config import NOTE_COLOR
from core.transcript import NO_MESSAGE
from core.ui.layouts import (
    FOOTER,
    TEXT_LIMIT,
    box,
    escape,
    neutralize,
    notice,
    profile,
    unescape,
)

# Discord numbers unnumbered components from 1, so these stay out of reach.
AUTHOR_ID = 7001
TEXT_ID = 7002
IMAGES_ID = 7003
FILES_ID = 7004
# The text of a staff note, which marks its card as private.
NOTE_ID = 7005

_NOTE_HINT = (
    "-# The user cannot see this. It is removed when the ticket closes."
)
# All the text of one embed field.
_FIELD_LIMIT = 1024
# A gallery with any other kind of file in it is refused or shows nothing.
_GALLERY_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp"}
)
_DOWNLOAD_FIELDS = frozenset({"Download File", "Download Video"})


class Relayed(NamedTuple):
    """
    What a relayed copy of a message holds.

    Attributes
    ----------
    author : str
        The name shown as the author.
    text : str
        The text as it was written. Empty on a card that only carries files.
    images : list of discord.MediaGalleryItem
        The images, each with its link and whether it is a spoiler.
    files : list of str
        One "[name](link)" entry per other file.
    """

    author: str
    text: str
    images: list[discord.MediaGalleryItem]
    files: list[str]

    @property
    def links(self) -> list[str]:
        """Every file of the copy, images first."""
        return [item.media.url for item in self.images] + self.files


class PartialDeliveryError(Exception):
    """The first cards of a message arrived and a later one was refused."""


def refused_notice(error: Exception) -> discord.ui.LayoutView:
    """
    Tell a user that Discord did not take all of their message.

    Parameters
    ----------
    error : Exception
        What sending the message raised.

    Returns
    -------
    discord.ui.LayoutView
        The notice.
    """
    if isinstance(error, PartialDeliveryError):
        text = (
            "Only part of your message arrived. The rest was not delivered, "
            "so please send it again."
        )
    else:
        text = (
            "Discord refused your message, so it was not delivered. Please "
            "try sending it again."
        )
    return notice("Message Not Delivered", text, error=True)


def _restore(text: str) -> str:
    return text.replace("]\u200b(", "](")


def _take(text: str, room: int) -> tuple[str, str]:
    """Split off the longest start of the text that fits once neutralized."""
    part = text[: max(room, 0)]
    excess = len(neutralize(part)) - room
    if excess > 0:
        part = part[:-excess]
    return part, text[len(part) :]


def relay_layouts(
    author: str,
    avatar_url: str,
    text: str,
    images: Sequence[discord.MediaGalleryItem],
    files: Sequence[str],
) -> list[discord.ui.LayoutView]:
    """
    Build the cards that carry one message.

    The first card holds the images and as many file links as fit. What does
    not fit continues in further cards, and nothing is dropped.

    Parameters
    ----------
    author : str
        The name of the sender.
    avatar_url : str
        The picture of the sender.
    text : str
        The text of the message, which may be empty on a card with files.
    images : sequence of discord.MediaGalleryItem
        Images, ten at most, which is what a Discord message can hold.
    files : sequence of str
        One "[name](link)" entry per other file, with the name unescaped.

    Returns
    -------
    list of discord.ui.LayoutView
        The cards, in order.
    """
    title = f"**{escape(author)}**"
    waiting = [_escape_link(entry) for entry in files]
    pictures = list(images)
    cards: list[discord.ui.LayoutView] = []
    while not cards or text or waiting:
        room = TEXT_LIMIT - len(title) - len(FOOTER)
        links: list[str] = []
        while waiting and (
            not links or len("\n".join([*links, waiting[0]])) <= room
        ):
            links.append(waiting.pop(0))
        room -= len("\n".join(links))
        # Half of the "no message" marker would end up in the transcript.
        if text == NO_MESSAGE and room < len(text):
            text = ""
        part, text = _take(text, room)

        items: list[discord.ui.Item[Any]] = [  # pyright: ignore[reportExplicitAny]  # discord.py's type
            profile(title, avatar_url, text_id=AUTHOR_ID)
        ]
        if part:
            items.append(discord.ui.TextDisplay(neutralize(part), id=TEXT_ID))
        if pictures:
            gallery: discord.ui.MediaGallery[discord.ui.LayoutView] = (
                discord.ui.MediaGallery(*pictures, id=IMAGES_ID)
            )
            items.append(gallery)
            pictures = []
        if links:
            items.append(discord.ui.TextDisplay("\n".join(links), id=FILES_ID))
        view = discord.ui.LayoutView()
        view.add_item(box(*items))
        cards.append(view)
    return cards


def note_layouts(
    author: str, avatar_url: str, text: str
) -> list[discord.ui.LayoutView]:
    """
    Build the cards of a private staff note.

    Parameters
    ----------
    author : str
        The name of the staff member.
    avatar_url : str
        The picture of the staff member.
    text : str
        The note.

    Returns
    -------
    list of discord.ui.LayoutView
        The cards, in order. More than one only if the text does not fit.
    """
    title = f"### Staff note\n**{escape(author)}**"
    room = TEXT_LIMIT - len(title) - len(_NOTE_HINT) - len(FOOTER)
    cards: list[discord.ui.LayoutView] = []
    while text:
        part, text = _take(text, room)
        card = box(
            profile(title, avatar_url),
            discord.ui.TextDisplay(neutralize(part), id=NOTE_ID),
            discord.ui.TextDisplay(_NOTE_HINT),
        )
        card.accent_colour = NOTE_COLOR
        view = discord.ui.LayoutView()
        view.add_item(card)
        cards.append(view)
    return cards


def _escape_link(entry: str) -> str:
    # The link follows the last "](": a link never holds one, a name might.
    name, _, link = entry[1:].rpartition("](")
    return f"[{escape(name)}]({link}"


async def send_relayed(
    destination: discord.abc.Messageable, message: discord.Message
) -> None:
    """
    Send a copy of somebody's message to the other side of a ticket.

    Files are linked, not uploaded again: a copy in the ticket channel would
    be deleted with it, and the transcript keeps the original link.

    Parameters
    ----------
    destination : discord.abc.Messageable
        The ticket channel or the direct messages of the user.
    message : discord.Message
        The message to copy.

    Raises
    ------
    PartialDeliveryError
        If a card was refused after earlier ones arrived. A refusal of the
        first card raises discord.HTTPException.
    """
    images: list[discord.MediaGalleryItem] = []
    files: list[str] = []
    for item in message.attachments:
        if item.content_type in _GALLERY_TYPES:
            images.append(
                discord.MediaGalleryItem(item.url, spoiler=item.is_spoiler())
            )
        else:
            files.append(f"[{item.filename}]({item.url})")
    first, *rest = relay_layouts(
        message.author.name,
        message.author.display_avatar.url,
        message.content or NO_MESSAGE,
        images,
        files,
    )
    sent = await destination.send(view=first)
    try:
        await _send_chain(destination, rest, sent)
    except discord.HTTPException as error:
        raise PartialDeliveryError from error


async def _send_chain(
    destination: discord.abc.Messageable,
    cards: list[discord.ui.LayoutView],
    previous: discord.Message,
) -> None:
    """Send cards, each as a reply to the one before."""
    for view in cards:
        previous = await destination.send(view=view, reference=previous)


def _walk(
    components: Sequence[object],
) -> Iterator[discord.TextDisplay | discord.MediaGalleryComponent]:
    for part in components:
        if isinstance(part, (discord.Container, discord.SectionComponent)):
            yield from _walk(part.children)
        elif isinstance(
            part, (discord.TextDisplay, discord.MediaGalleryComponent)
        ):
            yield part


def read_relayed(message: discord.Message) -> Relayed | None:
    """
    Read a copy of a message that the bot relayed.

    Only call this for messages the bot sent itself.

    Parameters
    ----------
    message : discord.Message
        A card, or an embed from before cards.

    Returns
    -------
    Relayed or None
        What the copy holds, or None if the message is not a relayed copy,
        such as a ticket header, a notice or a staff note.
    """
    author: str | None = None
    text = ""
    images: list[discord.MediaGalleryItem] = []
    files: list[str] = []
    for part in _walk(message.components):
        if isinstance(part, discord.MediaGalleryComponent):
            if part.id == IMAGES_ID:
                images = list(part.items)
        elif part.id == NOTE_ID:
            return None  # private: neither stored nor edited
        elif part.id == AUTHOR_ID:
            author = unescape(part.content.removeprefix("**")[:-2])
        elif part.id == TEXT_ID:
            text = _restore(part.content)
        elif part.id == FILES_ID:
            files = [unescape(line) for line in part.content.splitlines()]
    if author is not None:
        return Relayed(author, text, images, files)
    return _read_embed(message)


def _read_embed(message: discord.Message) -> Relayed | None:
    if not message.embeds:
        return None
    embed = message.embeds[0]
    texts = [f.value or "" for f in embed.fields if f.name == "Message"]
    if not texts:
        return None
    return Relayed(
        embed.author.name or "",
        _restore(texts[0]),
        [discord.MediaGalleryItem(embed.image.url)] if embed.image.url else [],
        [
            field.value
            for field in embed.fields
            if field.name in _DOWNLOAD_FIELDS and field.value
        ],
    )


async def mirror_edit(
    destination: discord.abc.Messageable,
    bot_id: int,
    before: discord.Message,
    after: discord.Message,
) -> None:
    """
    Apply somebody's edit to the copy of the message the bot relayed.

    The copy is looked for among the last 100 messages, by author and old
    text. A message that was split over several cards is not found.

    Parameters
    ----------
    destination : discord.abc.Messageable
        Where the copy was sent.
    bot_id : int
        The user ID of the bot.
    before : discord.Message
        The message as it was.
    after : discord.Message
        The message as it is now.
    """
    if not before.content:
        return
    async for copy in destination.history(limit=100):
        if copy.author.id != bot_id:
            continue
        found = read_relayed(copy)
        if (
            found is None
            or found.author != before.author.name
            or found.text != before.content
        ):
            continue
        await _rewrite(destination, copy, found, after)
        return


async def _rewrite(
    destination: discord.abc.Messageable,
    copy: discord.Message,
    found: Relayed,
    after: discord.Message,
) -> None:
    """Put the new text on a copy, continuing in new cards if it grew."""
    text = after.content or NO_MESSAGE
    avatar = after.author.display_avatar.url
    if copy.components:
        first, *cards = relay_layouts(
            found.author, avatar, text, found.images, found.files
        )
        await copy.edit(view=first)
    else:
        embed = copy.embeds[0]
        index = [field.name for field in embed.fields].index("Message")
        part, text = _take(text, _FIELD_LIMIT)
        embed.set_field_at(index, name="Message", value=neutralize(part))
        await copy.edit(embed=embed)
        cards = (
            relay_layouts(found.author, avatar, text, [], []) if text else []
        )
    await _send_chain(destination, cards, copy)
