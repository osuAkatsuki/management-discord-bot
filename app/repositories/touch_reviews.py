from enum import StrEnum
from typing import Any
from typing import cast
from typing import TypedDict

from app import state
from app.adapters.database import Database

# Restricted players don't have it
PUBLIC_PRIVILEGE = 1 << 0
# Banned players have neither this nor the public one
LOG_IN_PRIVILEGE = 1 << 1
MANAGE_USERS_PRIVILEGE = 1 << 4

MIN_PLAYS_TO_ASK = 3
TOP_PLAYS = 10


class Outcome(StrEnum):
    TOUCH_PLAYER = "touch_player"
    SOME_PLAYS = "some_plays"
    NOT_TOUCH = "not_touch"


class Review(TypedDict):
    id: int
    user_id: int
    username: str
    is_restricted: int
    outcome: str | None
    decided_by_username: str | None


class Play(TypedDict):
    playstyle: int
    score_id: int
    is_touch: int | None
    mods: int
    pp: float
    beatmap_id: int | None
    song_name: str | None


class MarkedPasses(TypedDict):
    passes: int
    marked: int


async def fetch_staff_id(discord_user_id: int) -> int | None:
    """The Akatsuki account of a staff member who may decide about players. None if they may not, or didn't link it."""
    query = """
        SELECT id
        FROM users
        WHERE discord_account_id = :discord_user_id
        AND privileges & :manage_users
        ORDER BY id
        LIMIT 1
    """
    values = {
        "discord_user_id": discord_user_id,
        "manage_users": MANAGE_USERS_PRIVILEGE,
    }
    return cast(
        int | None,
        await _database().fetch_val(query, values),
    )


async def fetch_players_to_ask_about(limit: int) -> list[int]:
    """Players with enough plays that staff weren't asked about, or with one of their top plays among these.

    Leaves out who staff confirmed as a touch player already, who they still have a question about, and who is banned.
    Restricted players are included, since a touch play without TD can go over the pp cap, which restricts them.
    """
    # Whether a play is a top play is only looked up in the 10 best ones above it, so it costs the same for everyone.
    query = """
        WITH unreviewed AS (
            SELECT scores.userid, scores.pp, scores.completed = 3 AND (
                SELECT 1
                FROM scores AS better
                WHERE better.userid = scores.userid
                AND better.play_mode = 0
                AND better.completed = 3
                AND better.pp > scores.pp
                LIMIT 1 OFFSET :last_top_play
            ) IS NULL AS is_top_play
            FROM touch_detections
            INNER JOIN scores ON scores.id = touch_detections.score_id
            INNER JOIN users ON users.id = scores.userid AND users.privileges & :log_in
            LEFT JOIN touch_players ON touch_players.user_id = scores.userid
            LEFT JOIN touch_reviews
                ON touch_reviews.user_id = scores.userid
                AND touch_reviews.outcome IS NULL
            WHERE touch_detections.playstyle = 0
            AND touch_detections.review_id IS NULL
            AND scores.completed IN (2, 3)
            AND touch_players.user_id IS NULL
            AND touch_reviews.id IS NULL
            UNION ALL
            SELECT scores_relax.userid, scores_relax.pp, scores_relax.completed = 3 AND (
                SELECT 1
                FROM scores_relax AS better
                WHERE better.userid = scores_relax.userid
                AND better.play_mode = 0
                AND better.completed = 3
                AND better.pp > scores_relax.pp
                LIMIT 1 OFFSET :last_top_play
            ) IS NULL AS is_top_play
            FROM touch_detections
            INNER JOIN scores_relax ON scores_relax.id = touch_detections.score_id
            INNER JOIN users ON users.id = scores_relax.userid AND users.privileges & :log_in
            LEFT JOIN touch_players ON touch_players.user_id = scores_relax.userid
            LEFT JOIN touch_reviews
                ON touch_reviews.user_id = scores_relax.userid
                AND touch_reviews.outcome IS NULL
            WHERE touch_detections.playstyle = 1
            AND touch_detections.review_id IS NULL
            AND scores_relax.completed IN (2, 3)
            AND touch_players.user_id IS NULL
            AND touch_reviews.id IS NULL
        )
        SELECT userid
        FROM unreviewed
        GROUP BY userid
        HAVING COUNT(*) >= :min_plays OR MAX(is_top_play)
        ORDER BY MAX(pp) DESC
        LIMIT :limit
    """
    values = {
        "last_top_play": TOP_PLAYS - 1,
        "log_in": LOG_IN_PRIVILEGE,
        "min_plays": MIN_PLAYS_TO_ASK,
        "limit": limit,
    }
    players = await _database().fetch_all(query, values)
    return [player["userid"] for player in players]


async def create(user_id: int, max_plays: int) -> int:
    """Creates a review of the player's best plays that staff weren't asked about.

    Other attempts at the same beatmap come last, since they tell staff less than plays on other ones.
    """
    # Read before the transaction: reading scores as part of an UPDATE would lock them, and with that hold up new ones.
    query = """
        WITH plays AS (
            SELECT touch_detections.playstyle, touch_detections.score_id, scores.completed, scores.pp
            FROM touch_detections
            INNER JOIN scores ON scores.id = touch_detections.score_id
            WHERE touch_detections.playstyle = 0
            AND touch_detections.review_id IS NULL
            AND scores.userid = :user_id
            AND scores.completed IN (2, 3)
            UNION ALL
            SELECT touch_detections.playstyle, touch_detections.score_id, scores_relax.completed, scores_relax.pp
            FROM touch_detections
            INNER JOIN scores_relax ON scores_relax.id = touch_detections.score_id
            WHERE touch_detections.playstyle = 1
            AND touch_detections.review_id IS NULL
            AND scores_relax.userid = :user_id
            AND scores_relax.completed IN (2, 3)
        )
        SELECT plays.playstyle, plays.score_id
        FROM plays
        ORDER BY plays.completed = 3 DESC, plays.pp DESC, plays.score_id
        LIMIT :max_plays
    """
    plays = await _database().fetch_all(
        query,
        {"user_id": user_id, "max_plays": max_plays},
    )
    async with _database().transaction():
        review_id = await _database().execute(
            "INSERT INTO touch_reviews (user_id) VALUES (:user_id)",
            {"user_id": user_id},
        )
        await _database().execute_many(
            """
            UPDATE touch_detections
            SET review_id = :review_id
            WHERE playstyle = :playstyle
            AND score_id = :score_id
            """,
            [{"review_id": review_id, **play} for play in plays],
        )
    return cast(int, review_id)


async def fetch_one(review_id: int) -> Review | None:
    query = """
        SELECT
            touch_reviews.id,
            touch_reviews.user_id,
            players.username,
            players.privileges & :public = 0 AS is_restricted,
            touch_reviews.outcome,
            staff.username AS decided_by_username
        FROM touch_reviews
        INNER JOIN users AS players ON players.id = touch_reviews.user_id
        LEFT JOIN users AS staff ON staff.id = touch_reviews.decided_by_user_id
        WHERE touch_reviews.id = :review_id
    """
    review = await _database().fetch_one(
        query,
        {"review_id": review_id, "public": PUBLIC_PRIVILEGE},
    )
    return cast(Review | None, review)


async def fetch_unsent(limit: int) -> list[int]:
    """Questions without an answer that have no message, either because it wasn't sent or because it was deleted."""
    query = """
        SELECT id
        FROM touch_reviews
        WHERE discord_message_id IS NULL
        AND outcome IS NULL
        ORDER BY id
        LIMIT :limit
    """
    reviews = await _database().fetch_all(query, {"limit": limit})
    return [review["id"] for review in reviews]


async def set_message(review_id: int, discord_message_id: int) -> None:
    await _database().execute(
        "UPDATE touch_reviews SET discord_message_id = :discord_message_id WHERE id = :review_id",
        {"review_id": review_id, "discord_message_id": discord_message_id},
    )


async def forget_message(discord_message_id: int) -> None:
    await _database().execute(
        "UPDATE touch_reviews SET discord_message_id = NULL WHERE discord_message_id = :discord_message_id",
        {"discord_message_id": discord_message_id},
    )


async def fetch_plays(review_id: int) -> list[Play]:
    """The plays that a review is about. The best one on each beatmap comes first, and then those with more pp."""
    query = """
        WITH plays AS (
            SELECT
                touch_detections.playstyle,
                touch_detections.score_id,
                touch_detections.is_touch,
                scores.mods,
                scores.completed,
                scores.pp,
                scores.beatmap_md5
            FROM touch_detections
            INNER JOIN scores ON scores.id = touch_detections.score_id
            WHERE touch_detections.playstyle = 0
            AND touch_detections.review_id = :review_id
            UNION ALL
            SELECT
                touch_detections.playstyle,
                touch_detections.score_id,
                touch_detections.is_touch,
                scores_relax.mods,
                scores_relax.completed,
                scores_relax.pp,
                scores_relax.beatmap_md5
            FROM touch_detections
            INNER JOIN scores_relax ON scores_relax.id = touch_detections.score_id
            WHERE touch_detections.playstyle = 1
            AND touch_detections.review_id = :review_id
        )
        SELECT
            plays.playstyle,
            plays.score_id,
            plays.is_touch,
            plays.mods,
            plays.pp,
            beatmaps.beatmap_id,
            beatmaps.song_name
        FROM plays
        LEFT JOIN beatmaps ON beatmaps.beatmap_md5 = plays.beatmap_md5
        ORDER BY plays.completed = 3 DESC, plays.pp DESC, plays.score_id
    """
    plays = await _database().fetch_all(query, {"review_id": review_id})
    return cast(list[Play], plays)


async def fetch_marked_passes(user_id: int) -> MarkedPasses:
    """How many osu!standard passes the player has on vanilla and relax, and how many of them have TD."""
    query = """
        WITH passes AS (
            SELECT mods
            FROM scores
            WHERE userid = :user_id
            AND play_mode = 0
            AND completed IN (2, 3)
            UNION ALL
            SELECT mods
            FROM scores_relax
            WHERE userid = :user_id
            AND play_mode = 0
            AND completed IN (2, 3)
        )
        SELECT COUNT(*) AS passes, COUNT(CASE WHEN mods & 4 THEN 1 END) AS marked
        FROM passes
    """
    marked_passes = await _database().fetch_one(query, {"user_id": user_id})
    return cast(MarkedPasses, marked_passes)


async def decide(
    review_id: int,
    outcome: Outcome,
    decided_by_user_id: int,
    touch_plays: set[tuple[int, int]],
) -> bool:
    """Saves what staff answered. False if the review has an answer already.

    touch_plays are the playstyle and score ID of those made on a touchscreen. They only matter for SOME_PLAYS.
    """
    async with _database().transaction():
        review = await _fetch_for_update(review_id)
        if review is None or review["outcome"] is not None:
            return False

        await _database().execute(
            """
            UPDATE touch_reviews
            SET outcome = :outcome, decided_by_user_id = :decided_by_user_id, decided_at = UTC_TIMESTAMP()
            WHERE id = :review_id
            """,
            {
                "review_id": review_id,
                "outcome": outcome.value,
                "decided_by_user_id": decided_by_user_id,
            },
        )
        await _database().execute(
            "UPDATE touch_detections SET is_touch = :is_touch WHERE review_id = :review_id",
            {"review_id": review_id, "is_touch": outcome is Outcome.TOUCH_PLAYER},
        )
        if outcome is Outcome.SOME_PLAYS:
            await _database().execute_many(
                """
                UPDATE touch_detections
                SET is_touch = TRUE
                WHERE review_id = :review_id
                AND playstyle = :playstyle
                AND score_id = :score_id
                """,
                [
                    {
                        "review_id": review_id,
                        "playstyle": playstyle,
                        "score_id": score_id,
                    }
                    for playstyle, score_id in sorted(touch_plays)
                ],
            )
        if outcome is Outcome.TOUCH_PLAYER:
            await _database().execute(
                """
                INSERT INTO touch_players (user_id, confirmed_by_user_id)
                VALUES (:user_id, :confirmed_by_user_id)
                ON DUPLICATE KEY UPDATE user_id = user_id
                """,
                {
                    "user_id": review["user_id"],
                    "confirmed_by_user_id": decided_by_user_id,
                },
            )
    return True


async def undo(review_id: int) -> bool:
    """Takes back what staff answered. False if the review has no answer."""
    async with _database().transaction():
        review = await _fetch_for_update(review_id)
        if review is None or review["outcome"] is None:
            return False

        await _database().execute(
            "UPDATE touch_reviews SET outcome = NULL, decided_by_user_id = NULL, decided_at = NULL WHERE id = :review_id",
            {"review_id": review_id},
        )
        await _database().execute(
            "UPDATE touch_detections SET is_touch = NULL WHERE review_id = :review_id",
            {"review_id": review_id},
        )
        if review["outcome"] == Outcome.TOUCH_PLAYER:
            await _database().execute(
                """
                DELETE FROM touch_players
                WHERE user_id = :user_id
                AND NOT EXISTS (
                    SELECT 1
                    FROM touch_reviews
                    WHERE touch_reviews.user_id = :user_id
                    AND touch_reviews.outcome = 'touch_player'
                )
                """,
                {"user_id": review["user_id"]},
            )
    return True


async def _fetch_for_update(review_id: int) -> dict[str, Any] | None:
    return await _database().fetch_one(
        "SELECT user_id, outcome FROM touch_reviews WHERE id = :review_id FOR UPDATE",
        {"review_id": review_id},
    )


def _database() -> Database:
    if state.akatsuki_database is None:
        raise RuntimeError("AKATSUKI_DB_HOST isn't set")
    return state.akatsuki_database
