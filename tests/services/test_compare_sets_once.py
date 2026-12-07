"""compare_sets.once runs a run-pair diff a single time, however many requests ask at once."""
import asyncio

from api.services import compare_sets


def test_once_computes_once_under_concurrency() -> None:
    calls = 0

    async def compute() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return 42

    async def main() -> list[int]:
        compare_sets._diffs.pop(("t", "a", "b"), None)
        return await asyncio.gather(*[compare_sets.once(("t", "a", "b"), compute) for _ in range(10)])

    assert asyncio.run(main()) == [42] * 10
    assert calls == 1
