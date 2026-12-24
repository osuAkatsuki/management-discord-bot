import contextlib
import re
from typing import Any
from typing import Self

import discord

from app.repositories import touch_reviews
from app.repositories.touch_reviews import Outcome
from app.repositories.touch_reviews import Play
from app.usecases import touch_review_messages

UNDO = "undo"
LABELS = {
    **{
        outcome.value: label
        for outcome, label in touch_review_messages.OUTCOMES.items()
    },
    UNDO: "Undo",
}
PLAY_SELECTION_TIMEOUT_SECONDS = 10 * 60


class TouchReviewButton(
    discord.ui.DynamicItem[discord.ui.Button[Any]],
    template=r"touch_review:(?P<action>[a-z_]+):(?P<review_id>[0-9]+)",
):
    """A button that keeps working after a restart, because its ID says what it's for."""

    def __init__(self, action: str, review_id: int) -> None:
        self.action = action
        self.review_id = review_id
        super().__init__(
            discord.ui.Button(
                label=LABELS[action],
                style=(
                    discord.ButtonStyle.primary
                    if action == Outcome.TOUCH_PLAYER
                    else discord.ButtonStyle.secondary
                ),
                custom_id=f"touch_review:{action}:{review_id}",
            ),
        )

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Item[Any],
        match: re.Match[str],
        /,
    ) -> Self:
        return cls(match["action"], int(match["review_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

        staff_id = await fetch_staff_id_or_refuse(interaction)
        if staff_id is None:
            return

        if interaction.message is None:
            raise ValueError("Buttons are always part of a message")

        if self.action == Outcome.SOME_PLAYS:
            await self._ask_which_plays(interaction, interaction.message)
            return

        if self.action == UNDO:
            is_saved = await touch_reviews.undo(self.review_id)
        else:
            is_saved = await touch_reviews.decide(
                self.review_id,
                Outcome(self.action),
                staff_id,
                touch_plays=set(),
            )
        await show_decision(interaction, interaction.message, self.review_id, is_saved)

    async def _ask_which_plays(
        self,
        interaction: discord.Interaction,
        question: discord.Message,
    ) -> None:
        plays = await touch_reviews.fetch_plays(self.review_id)
        if not plays:
            await interaction.followup.send(
                "None of these plays exist anymore.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            "Which of them were made on a touchscreen? The others count as not touch.",
            view=PlaySelectionView(self.review_id, plays, question),
            ephemeral=True,
        )


class PlaySelectionView(discord.ui.View):
    def __init__(
        self,
        review_id: int,
        plays: list[Play],
        question: discord.Message,
    ) -> None:
        super().__init__(timeout=PLAY_SELECTION_TIMEOUT_SECONDS)
        self.add_item(PlaySelect(review_id, plays, question))


class PlaySelect(discord.ui.Select[Any]):
    def __init__(
        self,
        review_id: int,
        plays: list[Play],
        question: discord.Message,
    ) -> None:
        self.review_id = review_id
        self.question = question
        super().__init__(
            placeholder="Plays made on a touchscreen",
            max_values=len(plays),
            options=[
                discord.SelectOption(
                    label=touch_review_messages.shorten_name(play),
                    value=f"{play['playstyle']}:{play['score_id']}",
                    description=touch_review_messages.format_details(play),
                )
                for play in plays
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

        staff_id = await fetch_staff_id_or_refuse(interaction)
        if staff_id is None:
            return

        touch_plays = set()
        for value in self.values:
            playstyle, score_id = value.split(":")
            touch_plays.add((int(playstyle), int(score_id)))

        is_saved = await touch_reviews.decide(
            self.review_id,
            Outcome.SOME_PLAYS,
            staff_id,
            touch_plays,
        )
        await show_decision(interaction, self.question, self.review_id, is_saved)
        # Who made the choice may have dismissed it already
        with contextlib.suppress(discord.NotFound):
            await interaction.delete_original_response()


def create_question_view(review_id: int) -> discord.ui.View:
    return _create_view(review_id, [outcome.value for outcome in Outcome])


def create_decided_view(review_id: int) -> discord.ui.View:
    return _create_view(review_id, [UNDO])


def _create_view(review_id: int, actions: list[str]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in actions:
        view.add_item(TouchReviewButton(action, review_id))
    return view


async def fetch_staff_id_or_refuse(interaction: discord.Interaction) -> int | None:
    staff_id = await touch_reviews.fetch_staff_id(interaction.user.id)
    if staff_id is None:
        await interaction.followup.send(
            "Only staff who can manage users may decide this. If that's you, link your Discord account to your "
            "Akatsuki account first.",
            ephemeral=True,
        )
    return staff_id


async def show_decision(
    interaction: discord.Interaction,
    question: discord.Message,
    review_id: int,
    is_saved: bool,
) -> None:
    """Updates the message of a review to what's saved about it."""
    if not is_saved:
        await interaction.followup.send(
            "Someone else was faster, so this wasn't saved.",
            ephemeral=True,
        )

    review = await touch_reviews.fetch_one(review_id)
    is_decided = review is not None and review["outcome"] is not None
    await question.edit(
        embed=await touch_review_messages.create_embed(review_id),
        view=(
            create_decided_view(review_id)
            if is_decided
            else create_question_view(review_id)
        ),
    )
