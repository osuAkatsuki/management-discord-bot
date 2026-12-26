from typing import cast
from typing import TypedDict

from app import state
from app.adapters.database import Database

# Akatsuki+ needs both the legacy supporter bit (1 << 2) and the premium bit (1 << 23),
# as payments-service grants them and new-cron checks them
AKATSUKI_PLUS_PRIVILEGES = (1 << 2) | (1 << 23)


class LinkedDiscordAccount(TypedDict):
    discord_account_id: int
    # Comma-separated, as several players may link the same Discord account
    user_ids: str
    has_akatsuki_plus: int


async def fetch_linked_discord_accounts(ended_after: int) -> list[LinkedDiscordAccount]:
    """Discord accounts linked to a player with active Akatsuki+, or to players whose Akatsuki+ ended after the given unix time.

    An account linked to several players has Akatsuki+ if any of them has it. Akatsuki+ counts as ended once either
    of its privileges or its time is gone. Players who never had Akatsuki+ are left out.
    """
    query = """
        SELECT
            discord_account_id,
            GROUP_CONCAT(id ORDER BY id SEPARATOR ', ') AS user_ids,
            MAX(privileges & :akatsuki_plus = :akatsuki_plus AND donor_expire > UNIX_TIMESTAMP()) AS has_akatsuki_plus
        FROM users
        WHERE discord_account_id IS NOT NULL
        AND discord_account_id != 0
        AND donor_expire > 0
        GROUP BY discord_account_id
        HAVING has_akatsuki_plus OR MAX(donor_expire) > :ended_after
        ORDER BY discord_account_id
    """
    accounts = await _database().fetch_all(
        query,
        {"akatsuki_plus": AKATSUKI_PLUS_PRIVILEGES, "ended_after": ended_after},
    )
    return cast(list[LinkedDiscordAccount], accounts)


def _database() -> Database:
    if state.akatsuki_database is None:
        raise RuntimeError("AKATSUKI_DB_HOST isn't set")
    return state.akatsuki_database
