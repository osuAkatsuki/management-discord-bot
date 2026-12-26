import asyncio
import time
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import discord
import pytest

from app.common import settings
from app.repositories import akatsuki_plus
from app.repositories.akatsuki_plus import LinkedDiscordAccount
from app.usecases import akatsuki_plus_roles

ROLE_ID = settings.AKATSUKI_PLUS_ROLE_ID
OTHER_ROLE_ID = ROLE_ID + 1


class FakeMember:
    def __init__(self, role_ids: set[int]) -> None:
        self.role_ids = role_ids
        self.add_roles = AsyncMock(side_effect=self._add)
        self.remove_roles = AsyncMock(side_effect=self._remove)

    def get_role(self, role_id: int) -> object | None:
        return object() if role_id in self.role_ids else None

    async def _add(self, role: discord.Role, *, reason: str) -> None:
        self.role_ids.add(role.id)

    async def _remove(self, role: discord.Role, *, reason: str) -> None:
        self.role_ids.discard(role.id)


class FakeGuild:
    def __init__(self, members: dict[int, FakeMember]) -> None:
        self.members = members
        self.role = MagicMock(spec=discord.Role, id=ROLE_ID)

    def get_role(self, role_id: int) -> discord.Role | None:
        return self.role if role_id == ROLE_ID else None

    async def fetch_member(self, discord_id: int) -> FakeMember:
        if discord_id not in self.members:
            raise discord.NotFound(MagicMock(status=404), "Unknown Member")
        return self.members[discord_id]


def active(discord_id: int) -> LinkedDiscordAccount:
    return {"discord_account_id": discord_id, "user_ids": "1", "has_akatsuki_plus": 1}


def ended(discord_id: int) -> LinkedDiscordAccount:
    return {"discord_account_id": discord_id, "user_ids": "1", "has_akatsuki_plus": 0}


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(akatsuki_plus_roles, "SECONDS_BETWEEN_MEMBERS", 0)
    monkeypatch.setattr(akatsuki_plus_roles, "_has_updated_everyone", False)


@pytest.fixture
def repository(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    repository = MagicMock(spec=akatsuki_plus)
    repository.fetch_linked_discord_accounts = AsyncMock(return_value=[])
    monkeypatch.setattr(akatsuki_plus_roles, "akatsuki_plus", repository)
    return repository


def update(guild: FakeGuild) -> None:
    client = MagicMock(spec=discord.Client)
    client.get_guild.side_effect = lambda guild_id: (
        guild if guild_id == settings.AKATSUKI_GUILD_ID else None
    )
    asyncio.run(akatsuki_plus_roles.update_roles(client))


def test_players_with_akatsuki_plus_get_the_role(repository: MagicMock) -> None:
    without_role = FakeMember({OTHER_ROLE_ID})
    with_role = FakeMember({ROLE_ID})
    guild = FakeGuild({11: without_role, 12: with_role})
    repository.fetch_linked_discord_accounts.return_value = [active(11), active(12)]

    update(guild)

    assert without_role.role_ids == {OTHER_ROLE_ID, ROLE_ID}
    without_role.add_roles.assert_awaited_once()
    with_role.add_roles.assert_not_awaited()


def test_players_whose_akatsuki_plus_ended_lose_the_role(
    repository: MagicMock,
) -> None:
    with_role = FakeMember({ROLE_ID, OTHER_ROLE_ID})
    without_role = FakeMember({OTHER_ROLE_ID})
    guild = FakeGuild({11: with_role, 12: without_role})
    repository.fetch_linked_discord_accounts.return_value = [ended(11), ended(12)]

    update(guild)

    assert with_role.role_ids == {OTHER_ROLE_ID}
    assert without_role.role_ids == {OTHER_ROLE_ID}
    without_role.remove_roles.assert_not_awaited()


def test_players_who_are_not_in_the_server_are_skipped(
    repository: MagicMock,
) -> None:
    member = FakeMember(set())
    guild = FakeGuild({12: member})
    repository.fetch_linked_discord_accounts.return_value = [active(11), active(12)]

    update(guild)

    assert member.role_ids == {ROLE_ID}


def test_a_failure_does_not_stop_the_others(repository: MagicMock) -> None:
    forbidden = FakeMember(set())
    forbidden.add_roles.side_effect = discord.Forbidden(
        MagicMock(status=403),
        "Missing Permissions",
    )
    member = FakeMember(set())
    guild = FakeGuild({11: forbidden, 12: member})
    repository.fetch_linked_discord_accounts.return_value = [active(11), active(12)]

    update(guild)

    assert member.role_ids == {ROLE_ID}


def test_everyone_whose_akatsuki_plus_ended_is_looked_at_after_a_start(
    repository: MagicMock,
) -> None:
    guild = FakeGuild({})

    update(guild)
    update(guild)

    first_run, second_run = (
        call.args[0]
        for call in repository.fetch_linked_discord_accounts.await_args_list
    )
    assert first_run == 0
    week_ago = int(time.time()) - 7 * 24 * 60 * 60
    assert week_ago - 60 <= second_run <= week_ago


def test_everyone_is_looked_at_again_until_each_could_be_updated(
    repository: MagicMock,
) -> None:
    forbidden = FakeMember({ROLE_ID})
    forbidden.remove_roles.side_effect = discord.Forbidden(
        MagicMock(status=403),
        "Missing Permissions",
    )
    guild = FakeGuild({11: forbidden})
    repository.fetch_linked_discord_accounts.return_value = [ended(11)]

    update(guild)
    update(guild)

    assert [
        call.args[0]
        for call in repository.fetch_linked_discord_accounts.await_args_list
    ] == [0, 0]
