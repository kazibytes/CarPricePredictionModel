import pandas as pd
import pytest

from carprice.cleaning import CleaningConfig, clean, color_group, parse_title, standardize


def make_row(**overrides) -> dict:
    row = {
        "title": "Toyota Corolla GLi 1.3 2015",
        "price": 3_000_000,
        "city": "Lahore",
        "model": 2015,
        "mileage": 90_000,
        "fuel_type": "Petrol",
        "transmission": "Automatic",
        "registered": "Lahore",
        "color": "White",
        "assembly": "Local",
        "engine_capacity": 1300,
        "post_date": "4/20/2024",
    }
    row.update(overrides)
    return row


def frame(*rows: dict) -> pd.DataFrame:
    return pd.DataFrame(list(rows))


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Toyota Corolla GLi 1.3 2015", ("Toyota", "Corolla", "GLi 1.3", 2015)),
        ("Suzuki Wagon R VXL 2021", ("Suzuki", "Wagon R", "VXL", 2021)),
        ("Mercedes Benz S Class 2009", ("Mercedes Benz", "S Class", "", 2009)),
        ("Mercedes Benz C Class C63 AMG 2014", ("Mercedes Benz", "C Class", "C63 AMG", 2014)),
        ("BMW 5 Series 530e 2018", ("BMW", "5 Series", "530e", 2018)),
        ("Range Rover Autobiography 2018", ("Land Rover", "Range Rover", "Autobiography", 2018)),
        ("Honda N Wgn G 2017", ("Honda", "N Wgn", "G", 2017)),
        ("Toyota Land Cruiser 1984", ("Toyota", "Land Cruiser", "", 1984)),
    ],
)
def test_parse_title(title, expected):
    assert parse_title(title) == expected


def test_color_group():
    assert color_group("Taffeta White") == "white"
    assert color_group("Silver Metallic") == "silver"
    assert color_group("Unlisted") == "unknown"
    assert color_group("Mystic Purple") == "other"


def test_standardize_maps_site_quirks():
    out = standardize(
        frame(
            make_row(
                transmission="Not Available", registered="Un-Registered", fuel_type="Not Available"
            )
        )
    )
    assert out.loc[0, "transmission"] == "Manual"
    assert out.loc[0, "fuel_type"] == "Unknown"
    assert not out.loc[0, "is_registered"]
    assert pd.isna(out.loc[0, "registered_in"])
    # leakage columns never survive
    assert "price_category" not in out.columns


def test_classic_uses_title_year_not_filler_model_column():
    result = clean(frame(make_row(title="Toyota Corolla 1979", model=2024, mileage=50_000)))
    assert result.clean.loc[0, "model_year"] == 1979


def test_year_conflict_is_quarantined():
    result = clean(frame(make_row(title="Toyota Land Cruiser ZX 2024", model=2021)))
    assert result.clean.empty
    assert result.quarantine.loc[0, "quarantine_reason"] == "year_conflict"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"mileage": 1}, "mileage_placeholder"),
        ({"mileage": 1_000_000}, "mileage_placeholder"),
        ({"mileage": 900_000}, "implausible_km_per_year"),
        ({"price": 50_000}, "price_out_of_range"),
        ({"engine_capacity": 12_000}, "engine_too_large"),
        ({"post_date": "not a date"}, "bad_post_date"),
    ],
)
def test_hard_rules(overrides, reason):
    result = clean(frame(make_row(**overrides)))
    assert result.clean.empty
    assert reason in result.quarantine.loc[0, "quarantine_reason"]


def test_new_car_with_tiny_mileage_is_kept():
    result = clean(frame(make_row(title="Toyota Corolla 2024", model=2024, mileage=1)))
    assert len(result.clean) == 1


def test_placeholder_engine_becomes_missing_but_row_is_kept():
    result = clean(frame(make_row(engine_capacity=100)))
    assert len(result.clean) == 1
    assert pd.isna(result.clean.loc[0, "engine_capacity"])
    assert result.report["engine_capacity_set_missing"] == 1


def test_text_engine_capacity_is_treated_as_missing_not_a_crash():
    # newer scrapes write "Not Available" (electric cars): the column arrives as strings
    raw = frame(
        make_row(engine_capacity="Not Available"), make_row(city="Karachi", engine_capacity="1300")
    )
    result = clean(raw)
    assert len(result.clean) == 2 and result.quarantine.empty
    assert result.clean["engine_capacity"].isna().sum() == 1
    assert result.clean.loc[result.clean["city"] == "Karachi", "engine_capacity"].item() == 1300


def test_repost_keeps_latest_listing():
    older = make_row(price=3_000_000, post_date="4/10/2024")
    newer = make_row(price=2_900_000, post_date="5/01/2024")
    result = clean(frame(newer, older))
    assert result.clean["price"].tolist() == [2_900_000]
    assert result.quarantine.loc[0, "quarantine_reason"] == "duplicate_older_listing"


def test_price_outliers_flagged_by_side():
    cfg = CleaningConfig()
    base = [make_row(price=3_000_000 + i * 10_000, mileage=80_000 + i * 1_000) for i in range(20)]
    cheap = make_row(price=138_000, mileage=61_000)
    pricey = make_row(price=60_000_000, mileage=62_000)
    result = clean(frame(*base, cheap, pricey), cfg)
    assert 138_000 not in result.clean["price"].values
    assert 60_000_000 not in result.clean["price"].values
    assert set(result.quarantine["quarantine_reason"]) == {"price_outlier"}
    assert len(result.clean) == 20


def test_no_row_is_lost_or_invented():
    rows = [make_row(mileage=80_000 + i) for i in range(10)] + [make_row(mileage=1)]
    result = clean(frame(*rows))
    assert len(result.clean) + len(result.quarantine) == len(rows)
    assert set(result.clean["source_row"]).isdisjoint(result.quarantine["source_row"])


def test_missing_columns_raise():
    with pytest.raises(ValueError, match="missing columns"):
        clean(frame(make_row()).drop(columns=["price"]))


def test_clean_is_idempotent_on_the_same_input():
    raw = frame(*[make_row(mileage=80_000 + i, price=3_000_000 + i) for i in range(12)])
    first, second = clean(raw), clean(raw)
    pd.testing.assert_frame_equal(first.clean, second.clean)


@pytest.mark.parametrize("mileage", [12345, 123456, 66666, 789456, 999999])
def test_fake_mileage_patterns_are_quarantined(mileage):
    result = clean(frame(make_row(mileage=mileage)))
    assert result.clean.empty
    assert (
        result.quarantine.loc[0, "quarantine_reason"]
        in {
            "fake_mileage",
            "mileage_placeholder",
            "fake_mileage;implausible_km_per_year",
        }
        or "fake_mileage" in result.quarantine.loc[0, "quarantine_reason"]
    )


def test_realistic_round_mileage_is_not_fake():
    from carprice.cleaning import is_fake_mileage

    assert not any(is_fake_mileage(m) for m in (1234, 80_000, 100_000, 45_679, 120_000))


def test_engine_typo_becomes_missing_but_row_is_kept():
    rows = [make_row(mileage=80_000 + i, price=3_000_000 + i) for i in range(20)]
    rows.append(make_row(mileage=70_001, price=3_000_001, engine_capacity=13_000))
    rows.append(make_row(mileage=70_002, price=3_000_002, engine_capacity=7_000))
    result = clean(frame(*rows))
    assert result.report["engine_capacity_typo_set_missing"] >= 1
    assert result.clean["engine_capacity"].isna().sum() >= 1
