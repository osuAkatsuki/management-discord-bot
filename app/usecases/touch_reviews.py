import logging

import discord

from app.common import settings
from app.common import touch_views
from app.repositories import touch_reviews
from app.usecases import touch_review_messages

logger = logging.getLogger(__name__)

# The most that are sent in one go
MAX_MESSAGES = 5


async def ask_staff(client: discord.Client) -> None:
    """Sends a message for each player who staff should look at, and for reviews whose message couldn't be sent."""
    channel = client.get_channel(settings.ADMIN_REPORT_CHANNEL_ID)
    if not isinstance(channel, discord.TextChannel):
        logger.error("Couldn't find the channel to ask staff about touch plays in")
        return

    review_ids = await touch_reviews.fetch_unsent(MAX_MESSAGES)
    user_ids = await touch_reviews.fetch_players_to_ask_about(
        MAX_MESSAGES - len(review_ids),
    )
    for user_id in user_ids:
        review_ids.append(
            await touch_reviews.create(user_id, touch_review_messages.MAX_PLAYS),
        )

    for review_id in review_ids:
        try:
            message = await channel.send(
                embed=await touch_review_messages.create_embed(review_id),
                view=touch_views.create_question_view(review_id),
            )
            await touch_reviews.set_message(review_id, message.id)
        except Exception:
            # The others can still be sent, and this one is tried again
            logger.exception("Failed to send touch review %s", review_id)


async def forget_message(discord_message_id: int) -> None:
    await touch_reviews.forget_message(discord_message_id)
