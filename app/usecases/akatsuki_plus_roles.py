import asyncio
import logging
import time
from collections import Counter
from typing import Literal

import discord

from app.common import settings
from app.repositories import akatsuki_plus
from app.repositories.akatsuki_plus import LinkedDiscordAccount

logger = logging.getLogger(__name__)

# Spaces out the requests to Discord, which a run makes one or two of per linked account
SECONDS_BETWEEN_MEMBERS = 1.0

ENDED_WITHIN_SECONDS = 7 * 24 * 60 * 60

Outcome = Literal["added", "removed", "unchanged", "not_in_server", "failed"]

_has_updated_everyone = False


async def update_roles(client: discord.Client) -> None:
    """Gives the Akatsuki+ role to linked players with Akatsuki+, and takes it from those whose Akatsuki+ ended.

    Players whose Akatsuki+ ended over ENDED_WITHIN_SECONDS ago are only looked at after each start, until a run could
    update each of them, which takes one or two requests to Discord for each linked account that ever had Akatsuki+.
    Discord accounts that aren't linked to a player are left alone, and so is everyone who isn't in the server.
    """
    global _has_updated_everyone
    if _has_updated_everyone:
        ended_after = int(time.time()) - ENDED_WITHIN_SECONDS
    else:
        ended_after = 0
    if await _update_roles(client, ended_after):
        _has_updated_everyone = True


async def _update_roles(client: discord.Client, ended_after: int) -> bool:
    """Returns whether every member could be looked up and updated."""
    guild = client.get_guild(settings.AKATSUKI_GUILD_ID)
    if guild is None:
        raise RuntimeError("Couldn't find the server to update Akatsuki+ roles in")
    role = guild.get_role(settings.AKATSUKI_PLUS_ROLE_ID)
    if role is None:
        raise RuntimeError("Couldn't find the Akatsuki+ role")

    accounts = await akatsuki_plus.fetch_linked_discord_accounts(ended_after)
    outcomes: Counter[Outcome] = Counter()
    for account in accounts:
        outcome = await _update_member(guild, role, account)
        outcomes[outcome] += 1

    logger.info(
        "Updated the Akatsuki+ role of %d linked Discord accounts: "
        "%d added, %d removed, %d not in the server, %d failed",
        len(accounts),
        outcomes["added"],
        outcomes["removed"],
        outcomes["not_in_server"],
        outcomes["failed"],
    )
    return outcomes["failed"] == 0


async def _update_member(
    guild: discord.Guild,
    role: discord.Role,
    account: LinkedDiscordAccount,
) -> Outcome:
    discord_id = account["discord_account_id"]
    await asyncio.sleep(SECONDS_BETWEEN_MEMBERS)
    try:
        member = await guild.fetch_member(discord_id)
    except discord.NotFound:
        return "not_in_server"
    except Exception:
        # The others can still be updated, and this one is tried again in the next run
        logger.exception("Failed to look up Discord account %s", discord_id)
        return "failed"

    has_role = member.get_role(role.id) is not None
    try:
        if account["has_akatsuki_plus"] and not has_role:
            await member.add_roles(role, reason="Akatsuki+ is active")
            logger.info(
                "Added the Akatsuki+ role to Discord account %s, linked to user %s",
                discord_id,
                account["user_ids"],
            )
            return "added"
        if not account["has_akatsuki_plus"] and has_role:
            await member.remove_roles(role, reason="Akatsuki+ ended")
            logger.info(
                "Removed the Akatsuki+ role from Discord account %s, linked to user %s",
                discord_id,
                account["user_ids"],
            )
            return "removed"
    except Exception:
        logger.exception(
            "Failed to update the Akatsuki+ role of Discord account %s",
            discord_id,
        )
        return "failed"
    return "unchanged"
