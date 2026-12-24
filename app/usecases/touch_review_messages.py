import discord
from aiosu.models.mods import Mods

from app.repositories import touch_reviews
from app.repositories.touch_reviews import MarkedPasses
from app.repositories.touch_reviews import Outcome
from app.repositories.touch_reviews import Play
from app.repositories.touch_reviews import Review

# With names of this length, this many plays always fit into the 4,096 characters of a description.
MAX_PLAYS = 12
MAX_NAME_LENGTH = 60

PLAYSTYLES = {0: "vanilla", 1: "relax"}
VERDICT_ICONS = {None: "▸", 0: "🖱️", 1: "👆"}
OUTCOMES = {
    Outcome.TOUCH_PLAYER: "Touch player",
    Outcome.SOME_PLAYS: "Only some plays",
    Outcome.NOT_TOUCH: "Not touch",
}
WHAT_ANSWERS_DO = """\
**Touch player**: saves all plays above as touch. We won't ask about this player again.
**Only some plays**: you pick which ones were touch. The others are saved as not touch.
**Not touch**: saves all plays above as not touch. We may ask about their other plays.
For now, answers are only saved. They don't add TD, change pp or lift restrictions."""


async def create_embed(review_id: int) -> discord.Embed:
    review = await touch_reviews.fetch_one(review_id)
    if review is None:
        raise ValueError(f"There's no touch review {review_id}")

    plays = await touch_reviews.fetch_plays(review_id)
    marked_passes = await touch_reviews.fetch_marked_passes(review["user_id"])
    return format_embed(review, plays, marked_passes)


def format_embed(
    review: Review,
    plays: list[Play],
    marked_passes: MarkedPasses,
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Does {review['username']} play on a touchscreen?",
        url=f"https://akatsuki.gg/u/{review['user_id']}",
        description="\n".join(
            [
                f"osu! gave TD to {marked_passes['marked']:,} of their {marked_passes['passes']:,} osu! passes. "
                "These have none, but look like they were made on a touchscreen:",
                "",
                *(format_play(play) for play in plays),
            ],
        ),
    )
    embed.add_field(
        name="Account",
        value="Restricted" if review["is_restricted"] else "Not restricted",
    )
    embed.set_thumbnail(url=f"https://a.akatsuki.gg/{review['user_id']}")
    if review["outcome"] is not None:
        embed.add_field(
            name="Decision",
            value=f"{OUTCOMES[Outcome(review['outcome'])]}, by {review['decided_by_username']}",
        )
    embed.add_field(name="What the answers do", value=WHAT_ANSWERS_DO, inline=False)
    return embed


def format_play(play: Play) -> str:
    name = discord.utils.escape_markdown(shorten_name(play))
    # A bracket would end the text of the link
    name = name.replace("[", "(").replace("]", ")")
    return (
        f"{VERDICT_ICONS[play['is_touch']]} [{name}](https://akatsuki.gg/b/{play['beatmap_id']}) · "
        f"{format_details(play)} · "
        f"[replay](https://akatsuki.gg/web/replays/{play['score_id']})"
    )


def format_details(play: Play) -> str:
    mods = f"+{Mods(play['mods'])}" if play["mods"] else "no mods"
    return f"{play['pp']:,.0f}pp · {PLAYSTYLES[play['playstyle']]} · {mods}"


def shorten_name(play: Play) -> str:
    name = play["song_name"] or "Unknown beatmap"
    if len(name) <= MAX_NAME_LENGTH:
        return name
    return name[: MAX_NAME_LENGTH - 1] + "…"
