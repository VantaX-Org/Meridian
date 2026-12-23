"""Perf budget of docs/phase2/W2-semantic-spec.md section 15. Spine stub: skipped until the lane fills it."""
import pytest

pytestmark = pytest.mark.perf


def test_budget():
    pytest.skip("filled by the lane that owns it")
