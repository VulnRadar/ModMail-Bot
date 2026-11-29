"""Turn ticket messages into the text kept in a transcript."""

import discord

NO_MESSAGE = "`No Message`"


def attachment_links(message: discord.Message) -> list[str]:
    """
    List the files attached to a message a person sent.

    Parameters
    ----------
    message : discord.Message
        The message to read.

    Returns
    -------
    list of str
        One "name link" entry per attachment.
    """
    return [f"{item.filename} {item.url}" for item in message.attachments]


def transcript_text(text: str, links: list[str]) -> str:
    """
    Build the stored text of one message.

    Parameters
    ----------
    text : str
        The message text, which may be empty or the "no message" marker.
    links : list of str
        Entries for the files that came with the message.

    Returns
    -------
    str
        The text followed by one line per file. Empty if there is neither.
    """
    lines = [text] if text and text != NO_MESSAGE else []
    lines += [f"Attachment: {link}" for link in links]
    return "\n".join(lines)
