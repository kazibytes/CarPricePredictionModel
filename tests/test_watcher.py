"""The service follows models/latest.json: promotions and rollbacks reach it without a restart."""

import sys
import time
from dataclasses import replace
from pathlib import Path

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from service.app import ModelHolder, create_app
from service.config import Settings
from service.model_source import S3ModelProvider
from service.store import MemoryStore
from service.watcher import PointerWatcher

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from publish_model import promote, publish  # noqa: E402

BUCKET = "carprice-watch"
CAR = {
    "make": "Toyota",
    "model_name": "Corolla",
    "model_year": 2015,
    "mileage": 80_000,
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


def publish_version(s3, predictor, tmp_path, version, make_live=True):
    folder = tmp_path / version
    folder.mkdir(exist_ok=True)
    replace(predictor, metadata=predictor.metadata | {"version": version}).save(
        folder / "model.json.gz"
    )
    return publish(s3, BUCKET, version, folder, make_live=make_live)


def wait_for(condition, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def watcher_for(s3, predictor, tmp_path, current="v1.0.0"):
    provider = S3ModelProvider(BUCKET, cache_dir=tmp_path / "cache", client=s3)
    holder = ModelHolder(provider.load())
    assert holder.get().version == current
    return PointerWatcher(provider, holder, interval_s=0.05), holder


def test_unchanged_pointer_means_no_reload(s3, predictor, tmp_path):
    publish_version(s3, predictor, tmp_path, "v1.0.0")
    watcher, holder = watcher_for(s3, predictor, tmp_path)
    first = holder.get()
    assert watcher.check_once() is False and watcher.check_once() is False
    assert holder.get() is first


def test_a_new_pointer_swaps_the_model_and_a_rollback_swaps_it_back(s3, predictor, tmp_path):
    publish_version(s3, predictor, tmp_path, "v1.0.0")
    watcher, holder = watcher_for(s3, predictor, tmp_path)
    publish_version(s3, predictor, tmp_path, "v1.1.0")
    assert watcher.check_once() is True and holder.get().version == "v1.1.0"
    assert watcher.check_once() is False
    promote(s3, BUCKET, "v1.0.0")  # roll back
    assert watcher.check_once() is True and holder.get().version == "v1.0.0"


def test_a_corrupt_model_is_never_swapped_in_and_not_retried_until_the_pointer_changes(
    s3, predictor, tmp_path
):
    publish_version(s3, predictor, tmp_path, "v1.0.0")
    watcher, holder = watcher_for(s3, predictor, tmp_path)
    publish_version(s3, predictor, tmp_path, "v1.1.0", make_live=False)
    s3.put_object(Bucket=BUCKET, Key="models/v1.1.0/model.json.gz", Body=b"not a model")
    promote(s3, BUCKET, "v1.1.0")  # the pointer now carries the sha of the corrupt bytes
    loads = []
    original = watcher.provider.load
    watcher.provider.load = lambda: (loads.append(1), original())[1]  # type: ignore[method-assign]
    assert watcher.check_once() is False and holder.get().version == "v1.0.0"
    assert watcher.check_once() is False
    assert len(loads) == 1  # the bad pointer is tried once, not every poll

    publish_version(s3, predictor, tmp_path, "v1.2.0")  # a good pointer is picked up again
    assert watcher.check_once() is True and holder.get().version == "v1.2.0"


def test_a_model_that_cannot_predict_is_rejected(s3, predictor, tmp_path, monkeypatch):
    publish_version(s3, predictor, tmp_path, "v1.0.0")
    watcher, holder = watcher_for(s3, predictor, tmp_path)
    publish_version(s3, predictor, tmp_path, "v1.1.0")

    def broken(self, _car):
        raise RuntimeError("model cannot answer")

    monkeypatch.setattr(type(predictor), "predict_one", broken)
    assert watcher.check_once() is False
    assert holder.get().version == "v1.0.0"


def test_s3_outages_do_not_kill_the_polling_thread(s3, predictor, tmp_path):
    publish_version(s3, predictor, tmp_path, "v1.0.0")
    watcher, holder = watcher_for(s3, predictor, tmp_path)
    calls = {"n": 0}
    original = watcher.provider.read_pointer

    def flaky():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("S3 unreachable")
        return original()

    watcher.provider.read_pointer = flaky  # type: ignore[method-assign]
    watcher.start()
    try:
        publish_version(s3, predictor, tmp_path, "v1.1.0")
        assert wait_for(lambda: holder.get().version == "v1.1.0")
    finally:
        watcher.stop()
    assert calls["n"] >= 3


def test_the_running_service_serves_the_promoted_model(s3, predictor, tmp_path):
    publish_version(s3, predictor, tmp_path, "v1.0.0")
    settings = Settings(
        model_s3_bucket=BUCKET, model_cache_dir=tmp_path / "cache", model_poll_seconds=0.05,
        model_load_delay_s=0,
    )  # fmt: skip
    provider = S3ModelProvider(BUCKET, cache_dir=tmp_path / "cache", client=s3)
    with TestClient(create_app(settings, store=MemoryStore(), provider=provider)) as client:
        assert client.post("/predict", json=CAR).json()["model_version"] == "v1.0.0"
        publish_version(s3, predictor, tmp_path, "v1.1.0")
        assert wait_for(lambda: client.get("/health").json()["model_version"] == "v1.1.0")
        assert client.post("/predict", json=CAR).json()["model_version"] == "v1.1.0"


def test_polling_is_off_by_default_and_for_local_models(predictor, tmp_path):
    assert Settings().model_poll_seconds == 0
    assert Settings.from_env({"MODEL_POLL_SECONDS": "300"}).model_poll_seconds == 300
    path = tmp_path / "model.json.gz"
    predictor.save(path)
    with TestClient(
        create_app(Settings(model_path=path, model_poll_seconds=1), store=MemoryStore())
    ) as c:
        assert c.get("/health").status_code == 200  # no S3 provider, so no watcher thread, no crash
