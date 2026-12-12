import pytest
from pumpwatch.checks import top_share_pct


def test_skips_largest_and_takes_top_n():
    assert top_share_pct([800, 50, 30, 20], 1000, n=2) == pytest.approx(8.0)


def test_no_skip():
    assert top_share_pct([800, 50], 1000, skip_largest=False) == pytest.approx(85.0)


def test_bad_supply():
    with pytest.raises(ValueError):
        top_share_pct([1], 0)
