import asyncio
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest

from app.common import touch_views
from app.common.touch_views import TouchReviewButton
from app.repositories import touch_reviews
from app.repositories.touch_reviews import Outcome
from app.repositories.touch_reviews import Play
from app.repositories.touch_reviews import Review
from app.usecases import touch_review_messages

STAFF_ID = 1001
MAX_EMBED_DESCRIPTION_LENGTH = 4096

REVIEW: Review = {
    "id": 7,
    "user_id": 1002,
    "username": "player",
    "is_restricted": 0,
    "outcome": None,
    "decided_by_username": None,
}
DECIDED_REVIEW: Review = {
    **REVIEW,
    "outcome": "not_touch",
    "decided_by_username": "staff",
}
PLAY: Play = {
    "playstyle": 1,
    "score_id": 2_000_000_000,
    "is_touch": None,
    "mods": 1160,
    "pp": 1234.5,
    "beatmap_id": 10_000_000,
    "song_name": "Artist - Title [Difficulty]",
}


@pytest.fixture
def repository(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    repository = MagicMock(spec=touch_reviews)
    repository.fetch_staff_id = AsyncMock(return_value=STAFF_ID)
    repository.fetch_one = AsyncMock(return_value=DECIDED_REVIEW)
    repository.fetch_plays = AsyncMock(return_value=[PLAY])
    repository.fetch_marked_passes = AsyncMock(return_value={"passes": 2, "marked": 1})
    repository.decide = AsyncMock(return_value=True)
    repository.undo = AsyncMock(return_value=True)
    monkeypatch.setattr(touch_views, "touch_reviews", repository)
    monkeypatch.setattr(touch_review_messages, "touch_reviews", repository)
    return repository


def press(action: str) -> MagicMock:
    interaction = MagicMock()
    interaction.message.edit = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    async def callback() -> None:
        await TouchReviewButton(action, REVIEW["id"]).callback(interaction)

    asyncio.run(callback())
    return interaction


def test_description_fits_with_the_longest_names() -> None:
    longest_play: Play = {**PLAY, "song_name": "_" * 256, "mods": 0x3FFFFFFF}
    plays = [longest_play] * touch_review_messages.MAX_PLAYS

    embed = touch_review_messages.format_embed(
        REVIEW,
        plays,
        {"passes": 10_000, "marked": 1_000},
    )

    assert embed.description is not None
    assert len(embed.description) <= MAX_EMBED_DESCRIPTION_LENGTH


@pytest.mark.parametrize(
    ("is_restricted", "account"),
    [(0, "Not restricted"), (1, "Restricted")],
)
def test_staff_see_whether_a_player_is_restricted(
    is_restricted: int,
    account: str,
) -> None:
    review: Review = {**REVIEW, "is_restricted": is_restricted}

    embed = touch_review_messages.format_embed(
        review,
        [PLAY],
        {"passes": 2, "marked": 1},
    )

    assert ("Account", account) in [(field.name, field.value) for field in embed.fields]


def test_song_name_does_not_break_the_link() -> None:
    line = touch_review_messages.format_play(PLAY)

    assert "[Artist - Title (Difficulty)](https://akatsuki.gg/b/10000000)" in line


def test_buttons_are_recognized_after_a_restart() -> None:
    async def create_custom_ids() -> list[str]:
        views = [
            touch_views.create_question_view(7),
            touch_views.create_decided_view(7),
        ]
        return [button.custom_id for view in views for button in view.children]  # type: ignore[attr-defined]

    custom_ids = asyncio.run(create_custom_ids())

    assert len(custom_ids) == 4
    for custom_id in custom_ids:
        assert TouchReviewButton.__discord_ui_compiled_template__.fullmatch(custom_id)


def test_only_staff_can_decide(repository: MagicMock) -> None:
    repository.fetch_staff_id.return_value = None

    for action in ("touch_player", "some_plays", "not_touch", "undo"):
        interaction = press(action)

        interaction.followup.send.assert_awaited_once()
        interaction.message.edit.assert_not_awaited()
    repository.decide.assert_not_awaited()
    repository.undo.assert_not_awaited()


def test_decision_is_saved_and_shown(repository: MagicMock) -> None:
    interaction = press("not_touch")

    repository.decide.assert_awaited_once_with(
        REVIEW["id"],
        Outcome.NOT_TOUCH,
        STAFF_ID,
        touch_plays=set(),
    )
    embed = interaction.message.edit.await_args.kwargs["embed"]
    assert ("Decision", "Not touch, by staff") in [
        (field.name, field.value) for field in embed.fields
    ]


def test_who_is_too_late_is_told(repository: MagicMock) -> None:
    repository.decide.return_value = False

    interaction = press("touch_player")

    interaction.followup.send.assert_awaited_once()
    interaction.message.edit.assert_awaited_once()
