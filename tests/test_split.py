import pandas as pd

from carprice.split import golden_mask


def groups(n: int) -> pd.Series:
    return pd.Series([f"car-{i % 500}" for i in range(n)])


def test_same_group_always_same_side():
    g = groups(5_000)
    mask = golden_mask(g)
    assert mask.groupby(g).nunique().max() == 1


def test_fraction_is_close_to_target():
    mask = golden_mask(pd.Series([f"g{i}" for i in range(20_000)]), fraction=0.10)
    assert 0.09 < mask.mean() < 0.11


def test_membership_is_stable_when_data_grows_or_is_reordered():
    small = pd.Series([f"g{i}" for i in range(1_000)])
    large = pd.Series([f"g{i}" for i in range(5_000)]).sample(frac=1, random_state=0)
    before = dict(zip(small, golden_mask(small), strict=True))
    after = dict(zip(large, golden_mask(large), strict=True))
    assert all(after[k] == v for k, v in before.items())


def test_seed_changes_the_split():
    g = pd.Series([f"g{i}" for i in range(2_000)])
    assert not golden_mask(g, seed="a").equals(golden_mask(g, seed="b"))
