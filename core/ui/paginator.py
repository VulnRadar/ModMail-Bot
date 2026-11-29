"""Page through a list of texts with buttons."""

from collections.abc import Sequence
from typing import final, override

from discord import ButtonStyle, Interaction
from discord.ui import ActionRow, LayoutView, Modal, TextDisplay, TextInput

from core.ui.layouts import box, plain
from core.ui.views import ActionButton, BaseLayout, answer_and_report


@final
class PageJumpModal(Modal, title="Jump to Page"):
    """
    Ask for the number of the page to show.

    Parameters
    ----------
    paginator : Paginator
        The list to move in.
    """

    page_number: TextInput["PageJumpModal"] = TextInput(
        label="Enter the page number you want to jump to",
        placeholder="...",
        min_length=1,
        max_length=100,
    )

    def __init__(self, paginator: "Paginator") -> None:
        super().__init__()
        self.paginator: Paginator = paginator
        self.page_number.placeholder = f"1 - {len(paginator.pages)}"

    @override
    async def on_submit(self, interaction: Interaction) -> None:
        """
        Show the page that was typed, or say what is wrong with it.

        Parameters
        ----------
        interaction : Interaction
            The submitted form.
        """
        _ = await interaction.response.defer()
        typed = self.page_number.value
        total = len(self.paginator.pages)
        problem = None
        # isdigit would let a superscript through, which int refuses.
        if not typed.isdecimal():
            problem = "Please enter an integer."
        elif not 1 <= int(typed) <= total:
            problem = (
                f"Invalid page number! Please enter a number from 1 - {total}"
            )
        if problem:
            await interaction.followup.send(
                view=plain(problem, error=True), ephemeral=True
            )
            return
        self.paginator.current_page = int(typed) - 1
        await self.paginator.show(interaction)

    @override
    async def on_error(
        self, interaction: Interaction, error: Exception
    ) -> None:
        """
        Apologise to the user and report the error.

        Parameters
        ----------
        interaction : Interaction
            The submitted form.
        error : Exception
            What was raised.
        """
        await answer_and_report(
            interaction,
            error,
            "modal",
            f"\nError in modal-\n{self}\n",
        )


@final
class Paginator(BaseLayout):
    """
    One page at a time, shown to the person who asked and nobody else.

    Parameters
    ----------
    interaction : Interaction
        The command to answer. It must be deferred.
    pages : sequence of str
        The text of each page, at least one.

    Raises
    ------
    ValueError
        If there are no pages.
    """

    def __init__(self, interaction: Interaction, pages: Sequence[str]) -> None:
        if not pages:
            message = "A paginator needs at least one page."
            raise ValueError(message)
        super().__init__(author=interaction.user.id)
        self.interaction: Interaction = interaction
        self.pages: Sequence[str] = pages
        self.current_page: int = 0
        self._text: TextDisplay[Paginator] = TextDisplay(pages[0])
        blue = ButtonStyle.blurple
        self._number: ActionButton = ActionButton(
            self._ask_page, label="0/0", style=ButtonStyle.gray
        )
        row: ActionRow[LayoutView] = ActionRow(
            ActionButton(self._first, emoji="⏪", style=blue),
            ActionButton(self._previous, emoji="⬅️", style=blue),
            self._number,
            ActionButton(self._next, emoji="➡️", style=blue),
            ActionButton(self._last, emoji="⏩", style=blue),
        )
        self.add_item(box(self._text, row))

    def _set_the_page(self) -> None:
        self._text.content = self.pages[self.current_page]
        self._number.label = f"{self.current_page + 1} / {len(self.pages)}"

    async def start(self) -> None:
        """Send the first page as the answer to the command."""
        self._set_the_page()
        if len(self.pages) == 1:
            self.disable_all_items()
        await self.interaction.followup.send(view=self, ephemeral=True)
        self.message = await self.interaction.original_response()

    async def show(self, interaction: Interaction) -> None:
        """
        Put the current page on the message.

        Parameters
        ----------
        interaction : Interaction
            The deferred press or form that asked for the page.
        """
        self._set_the_page()
        _ = await interaction.edit_original_response(view=self)

    async def _turn_to(self, interaction: Interaction, page: int) -> None:
        _ = await interaction.response.defer()
        # Past either end continues at the other one.
        self.current_page = page % len(self.pages)
        await self.show(interaction)

    async def _first(self, interaction: Interaction) -> None:
        await self._turn_to(interaction, 0)

    async def _previous(self, interaction: Interaction) -> None:
        await self._turn_to(interaction, self.current_page - 1)

    async def _ask_page(self, interaction: Interaction) -> None:
        _ = await interaction.response.send_modal(PageJumpModal(self))

    async def _next(self, interaction: Interaction) -> None:
        await self._turn_to(interaction, self.current_page + 1)

    async def _last(self, interaction: Interaction) -> None:
        await self._turn_to(interaction, len(self.pages) - 1)
