import sys
from pathlib import Path

import boto3
import pandas as pd
import pytest
from moto import mock_aws

from synth import raw_listings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from retrain.data import (  # noqa: E402
    BatchFile,
    LocalBatchSource,
    S3BatchSource,
    assemble_raw,
    clean_and_split,
    frame_hash,
    new_batches,
    write_snapshot,
)

BUCKET = "carprice-test"


def write_batch(directory: Path, name: str, **kwargs) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    raw_listings(**kwargs).to_csv(path, index=False)
    return path


def test_local_source_lists_csvs_with_hash_and_row_count(tmp_path):
    write_batch(tmp_path, "b.csv", n=50, seed=1)
    write_batch(tmp_path, "a.csv", n=30, seed=2)
    (tmp_path / "notes.txt").write_text("ignored")
    batches = LocalBatchSource(tmp_path).fetch_all(tmp_path / "work")
    assert [(b.key, b.rows) for b in batches] == [("a.csv", 30), ("b.csv", 50)]
    assert all(len(b.sha256) == 64 for b in batches)
    assert LocalBatchSource(tmp_path / "missing").fetch_all(tmp_path) == []


def test_s3_source_downloads_every_csv_under_the_prefix(tmp_path):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        for name, seed in (("2026-01-a.csv", 1), ("2026-02-b.csv", 2)):
            local = write_batch(tmp_path / "up", name, n=40, seed=seed)
            s3.upload_file(str(local), BUCKET, f"datasets/listings/{name}")
        s3.put_object(Bucket=BUCKET, Key="datasets/listings/readme.txt", Body=b"x")
        s3.put_object(Bucket=BUCKET, Key="models/latest.json", Body=b"{}")
        batches = S3BatchSource(s3, BUCKET).fetch_all(tmp_path / "dl")
    assert [b.key for b in batches] == [
        "datasets/listings/2026-01-a.csv",
        "datasets/listings/2026-02-b.csv",
    ]
    assert all(b.path.exists() and b.rows == 40 for b in batches)


def test_new_batches_are_matched_by_content_not_by_name(tmp_path):
    one = BatchFile("renamed.csv", write_batch(tmp_path, "x.csv", n=10, seed=1), "a" * 64, 10)
    two = BatchFile("two.csv", write_batch(tmp_path, "y.csv", n=10, seed=2), "b" * 64, 10)
    champion = {"data": {"batches": [{"key": "original-name.csv", "sha256": "a" * 64}]}}
    assert new_batches([one, two], champion) == [two]
    assert new_batches([one, two], {}) == [
        one,
        two,
    ]  # a champion without a data block knows no batches


def test_unusable_batches_are_reported_not_fatal(tmp_path):
    base = raw_listings(100, seed=0)
    good = write_batch(tmp_path, "good.csv", n=50, seed=1)
    no_price = tmp_path / "no_price.csv"
    raw_listings(20, seed=2).drop(columns=["price"]).to_csv(no_price, index=False)
    empty = tmp_path / "empty.csv"
    raw_listings(5, seed=3).head(0).to_csv(empty, index=False)
    garbage = tmp_path / "garbage.csv"
    garbage.write_bytes(b"\x00\x01\x02")
    batches = [BatchFile(p.name, p, "0" * 64, 0) for p in (good, no_price, empty, garbage)]
    raw, used, rejected = assemble_raw(base, batches)
    assert [b.key for b in used] == ["good.csv"] and len(raw) == 150
    assert {r["key"] for r in rejected} == {"no_price.csv", "empty.csv", "garbage.csv"}
    assert "missing columns" in next(r["reason"] for r in rejected if r["key"] == "no_price.csv")


def test_cleaning_and_golden_split_are_deterministic():
    raw = raw_listings(800, seed=4)
    train_a, golden_a, _ = clean_and_split(raw)
    train_b, golden_b, _ = clean_and_split(raw)
    pd.testing.assert_frame_equal(train_a, train_b)
    assert not set(train_a["listing_group"]) & set(golden_a["listing_group"])
    assert 0.03 < len(golden_a) / (len(train_a) + len(golden_a)) < 0.2


def test_adding_a_batch_never_moves_an_existing_listing_across_the_split():
    base = raw_listings(900, seed=5)
    train0, golden0, _ = clean_and_split(base)
    extra = raw_listings(400, seed=6, start="2024-07-01")
    train1, golden1, _ = clean_and_split(pd.concat([base, extra], ignore_index=True))
    assert set(golden0["listing_group"]) <= set(golden1["listing_group"]) | set(
        train1["listing_group"]
    )
    # a listing that was golden stays golden: no leakage from the golden set into later training
    assert not set(golden0["listing_group"]) & set(train1["listing_group"])
    assert not set(train0["listing_group"]) & set(golden1["listing_group"])


def test_a_relisted_car_in_a_later_batch_replaces_the_earlier_listing():
    base = raw_listings(300, seed=7)
    relisted = base.head(40).copy()
    relisted["price"] = (relisted["price"] * 1.1).round(-3).astype(int)
    relisted["post_date"] = "6/20/2024"
    train_a, golden_a, _ = clean_and_split(base)
    train_b, golden_b, _ = clean_and_split(pd.concat([base, relisted], ignore_index=True))
    assert len(train_a) + len(golden_a) >= len(train_b) + len(golden_b) - 3  # no duplicates added
    latest = pd.concat([train_b, golden_b])
    assert latest["post_date"].max() == pd.Timestamp("2024-06-20")


def test_frame_hash_ignores_row_order_and_detects_changes():
    df = raw_listings(100, seed=8)
    assert frame_hash(df) == frame_hash(df.sample(frac=1, random_state=1))
    changed = df.copy()
    changed.loc[0, "price"] += 1
    assert frame_hash(changed) != frame_hash(df)


def test_snapshot_files_and_hashes(tmp_path):
    train, golden, _ = clean_and_split(raw_listings(600, seed=9))
    hashes = write_snapshot(train, golden, tmp_path / "snap")
    assert (tmp_path / "snap" / "train_pool.parquet").exists()
    assert hashes["train_sha256"] != hashes["golden_sha256"]
    back = pd.read_parquet(tmp_path / "snap" / "golden_test.parquet")
    assert frame_hash(back) == hashes["golden_sha256"]


def test_bad_post_dates_are_quarantined_not_trained_on():
    raw = raw_listings(300, seed=10)
    raw.loc[:9, "post_date"] = "2024-06-20"  # ISO date instead of m/d/Y
    train, golden, result = clean_and_split(raw)
    assert result.report["quarantine_reasons"].get("bad_post_date", 0) >= 10
    assert len(train) + len(golden) <= 290


@pytest.mark.parametrize("n", [0])
def test_empty_batches_directory_means_no_new_data(tmp_path, n):
    assert LocalBatchSource(tmp_path).fetch_all(tmp_path) == []
