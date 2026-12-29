"""The well-known default admin is seeded only when MERIDIAN_ENV=development."""

from __future__ import annotations

import asyncio

import pytest

from api.main import _seed_default_admin


class _Result:
    def scalar(self) -> int:
        return 0


class _Session:
    def __init__(self) -> None:
        self.sql: list[str] = []

    async def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        return _Result()

    async def commit(self) -> None:
        pass


@pytest.mark.parametrize("env", ["production", "staging", "", "test"])
def test_no_default_admin_outside_development(env: str) -> None:
    s = _Session()
    assert asyncio.run(_seed_default_admin(s, env)) is False
    assert s.sql == []  # not even a query


def test_development_seeds_admin_with_forced_change() -> None:
    s = _Session()
    assert asyncio.run(_seed_default_admin(s, "development")) is True
    insert = next(q for q in s.sql if "INSERT INTO users" in q)
    assert "admin@meridian.local" in insert and "must_change_password" in insert
