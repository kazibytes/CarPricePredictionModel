"""S3 model storage, against moto's in-memory S3 (no network, no AWS account)."""

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from service.app import create_app
from service.config import Settings
from service.model_source import (
    LocalModelProvider,
    ModelSourceError,
    S3ModelProvider,
    load_with_retry,
    make_provider,
    sha256_file,
)
from service.store import MemoryStore

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from publish_model import promote, publish  # noqa: E402

BUCKET = "carprice-test-bucket"
CAR = {
    "make": "Toyota",
    "model_name": "Corolla",
    "variant": "GLi",
    "model_year": 2015,
    "mileage": 80_000,
    "engine_capacity": 1300,
    "transmission": "Manual",
    "assembly": "Local",
    "city": "Lahore",
}


@pytest.fixture
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


@pytest.fixture
def model_dir(predictor, tmp_path):
    out = tmp_path / "artifact"
    out.mkdir()
    predictor.save(out / "model.json.gz")
    (out / "metrics.json").write_text('{"ok": true}')
    return out


def provider(s3, tmp_path, **kwargs):
    return S3ModelProvider(BUCKET, cache_dir=tmp_path / "cache", client=s3, **kwargs)


# --- publish -------------------------------------------------------------------------------


def test_publish_uploads_files_and_only_moves_the_pointer_when_promoted(s3, model_dir):
    pointer = publish(s3, BUCKET, "v1.0.0", model_dir)
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]}
    assert keys == {"models/v1.0.0/model.json.gz", "models/v1.0.0/metrics.json"}
    assert (
        pointer["sha256"] == hashlib.sha256((model_dir / "model.json.gz").read_bytes()).hexdigest()
    )

    publish(s3, BUCKET, "v1.1.0", model_dir, make_live=True)
    body = json.loads(s3.get_object(Bucket=BUCKET, Key="models/latest.json")["Body"].read())
    assert body["version"] == "v1.1.0" and body["path"] == "models/v1.1.0/model.json.gz"


def test_published_objects_are_encrypted_at_rest(s3, model_dir):
    publish(s3, BUCKET, "v1.0.0", model_dir, make_live=True)
    head = s3.head_object(Bucket=BUCKET, Key="models/v1.0.0/model.json.gz")
    assert head["ServerSideEncryption"] == "AES256"
    assert s3.head_object(Bucket=BUCKET, Key="models/latest.json")["CacheControl"] == "no-cache"


def test_versions_are_immutable(s3, model_dir):
    publish(s3, BUCKET, "v1.0.0", model_dir)
    with pytest.raises(FileExistsError, match="immutable"):
        publish(s3, BUCKET, "v1.0.0", model_dir)
    publish(s3, BUCKET, "v1.0.0", model_dir, force=True)  # explicit override works


def test_rollback_moves_only_the_pointer(s3, model_dir, tmp_path):
    publish(s3, BUCKET, "v1.0.0", model_dir, make_live=True)
    publish(s3, BUCKET, "v1.1.0", model_dir, make_live=True)
    before = {o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]}
    pointer = promote(s3, BUCKET, "v1.0.0")
    assert {o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]} == before
    assert pointer["version"] == "v1.0.0"
    assert provider(s3, tmp_path).read_pointer()["version"] == "v1.0.0"
    assert provider(s3, tmp_path).load().version  # the hash in the pointer matches the object


def test_rollback_to_unknown_version_fails(s3):
    with pytest.raises(FileNotFoundError):
        promote(s3, BUCKET, "v404")


def test_publish_requires_the_model_file(s3, tmp_path):
    with pytest.raises(FileNotFoundError):
        publish(s3, BUCKET, "v9", tmp_path)


# --- provider ------------------------------------------------------------------------------


def test_provider_downloads_verifies_and_loads(s3, model_dir, predictor, tmp_path):
    publish(s3, BUCKET, "v1.0.0", model_dir, make_live=True)
    loaded = provider(s3, tmp_path).load()
    assert loaded.version == predictor.version
    cached = tmp_path / "cache" / "v1.0.0" / "model.json.gz"
    assert sha256_file(cached) == sha256_file(model_dir / "model.json.gz")


def test_cached_model_is_not_downloaded_again(s3, model_dir, tmp_path):
    publish(s3, BUCKET, "v1.0.0", model_dir, make_live=True)
    p = provider(s3, tmp_path)
    p.load()
    calls = []
    original = s3.download_file
    s3.download_file = lambda *a, **k: (calls.append(a), original(*a, **k))
    p.load()
    assert calls == []


def test_corrupt_cache_is_replaced(s3, model_dir, tmp_path):
    publish(s3, BUCKET, "v1.0.0", model_dir, make_live=True)
    p = provider(s3, tmp_path)
    p.load()
    cached = tmp_path / "cache" / "v1.0.0" / "model.json.gz"
    cached.write_bytes(b"truncated")
    assert p.load().version  # re-downloaded and verified
    assert sha256_file(cached) == sha256_file(model_dir / "model.json.gz")


def test_checksum_mismatch_is_rejected_and_nothing_is_cached(s3, model_dir, tmp_path):
    publish(s3, BUCKET, "v1.0.0", model_dir, make_live=True)
    s3.put_object(Bucket=BUCKET, Key="models/v1.0.0/model.json.gz", Body=b"tampered bytes")
    with pytest.raises(ModelSourceError, match="checksum mismatch"):
        provider(s3, tmp_path).load()
    version_dir = tmp_path / "cache" / "v1.0.0"
    assert not (version_dir / "model.json.gz").exists()
    assert list(version_dir.glob("*.part")) == []


def test_missing_pointer(s3, tmp_path):
    with pytest.raises(ModelSourceError, match="cannot read"):
        provider(s3, tmp_path).load()


@pytest.mark.parametrize(
    "bad",
    [
        {"path": "models/../../etc/passwd"},
        {"path": "other/v1.0.0/model.json.gz"},
        {"version": "../escape", "path": "models/../escape/model.json.gz"},
        {"sha256": "nothex"},
        {"version": ""},
    ],
)
def test_malicious_or_malformed_pointers_are_rejected(s3, tmp_path, bad):
    pointer = {
        "version": "v1.0.0",
        "path": "models/v1.0.0/model.json.gz",
        "sha256": "0" * 64,
    } | bad
    s3.put_object(Bucket=BUCKET, Key="models/latest.json", Body=json.dumps(pointer).encode())
    with pytest.raises(ModelSourceError):
        provider(s3, tmp_path).load()


def test_custom_prefix(s3, model_dir, tmp_path):
    publish(s3, BUCKET, "v2", model_dir, prefix="prod/models", make_live=True)
    assert provider(s3, tmp_path, prefix="prod/models").load().version


def test_load_with_retry_retries_only_source_errors(monkeypatch):
    monkeypatch.setattr("service.model_source.time.sleep", lambda _s: None)
    attempts = []

    class Flaky:
        def load(self):
            attempts.append(1)
            if len(attempts) < 3:
                raise ModelSourceError("network blip")
            return "model"

    assert load_with_retry(Flaky(), attempts=3, delay_s=0) == "model"

    class Broken:
        def load(self):
            attempts.append(1)
            raise ValueError("corrupt")

    attempts.clear()
    with pytest.raises(ValueError):
        load_with_retry(Broken(), attempts=3, delay_s=0)
    assert len(attempts) == 1


def test_make_provider_chooses_source(tmp_path):
    assert isinstance(
        make_provider(Settings(model_path=tmp_path / "m.json.gz")), LocalModelProvider
    )
    s3_settings = Settings(model_s3_bucket=BUCKET, aws_region="us-east-1", model_cache_dir=tmp_path)
    with mock_aws():
        assert isinstance(make_provider(s3_settings), S3ModelProvider)


def test_settings_from_env(tmp_path):
    settings = Settings.from_env(
        {
            "MODEL_S3_BUCKET": BUCKET,
            "MODEL_S3_PREFIX": "m/",
            "AWS_DEFAULT_REGION": "ap-south-1",
            "MODEL_CACHE_DIR": str(tmp_path),
        }
    )
    assert (settings.model_s3_bucket, settings.model_s3_prefix) == (BUCKET, "m/")
    assert settings.aws_region == "ap-south-1" and settings.model_cache_dir == tmp_path
    assert Settings.from_env({}).model_s3_bucket is None


# --- service end to end ----------------------------------------------------------------------


def test_service_downloads_model_from_s3_at_startup_and_reloads_on_new_pointer(
    s3, model_dir, predictor, tmp_path
):
    publish(s3, BUCKET, "v1.0.0", model_dir, make_live=True)
    settings = Settings(
        model_s3_bucket=BUCKET,
        model_cache_dir=tmp_path / "cache",
        admin_token="t",
        model_load_delay_s=0,
    )
    prov = provider(s3, tmp_path)
    with TestClient(create_app(settings, store=MemoryStore(), provider=prov)) as client:
        assert client.get("/health").json()["model_loaded"] is True
        assert client.post("/predict", json=CAR).status_code == 200

        # promote a new version; the running service switches on admin reload
        newer = tmp_path / "newer"
        newer.mkdir()
        replace(predictor, metadata=predictor.metadata | {"version": "v1.1.0"}).save(
            newer / "model.json.gz"
        )  # a copy: `predictor` is a session-wide fixture and must not be mutated
        publish(s3, BUCKET, "v1.1.0", newer, make_live=True)
        reload = client.post("/admin/reload-model", headers={"X-Admin-Token": "t"})
        assert reload.status_code == 200
        assert reload.json()["current_version"] == "v1.1.0"
        assert client.post("/predict", json=CAR).json()["model_version"] == "v1.1.0"


def test_service_starts_unhealthy_when_s3_has_no_model(s3, tmp_path, monkeypatch):
    monkeypatch.setattr("service.model_source.time.sleep", lambda _s: None)
    settings = Settings(model_s3_bucket=BUCKET, model_load_delay_s=0)
    with TestClient(
        create_app(settings, store=MemoryStore(), provider=provider(s3, tmp_path))
    ) as c:
        assert c.get("/health").status_code == 503
        assert c.post("/predict", json=CAR).status_code == 503
