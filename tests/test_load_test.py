"""The load-test script's statistics and its behaviour against a stub server."""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import load_test  # noqa: E402


def test_percentiles_use_nearest_rank():
    values = [float(i) for i in range(1, 101)]
    assert load_test.percentile(values, 50) == 50 and load_test.percentile(values, 95) == 95
    assert load_test.percentile(values, 100) == 100 and load_test.percentile([7.0], 99) == 7.0
    assert load_test.percentile([], 50) != load_test.percentile([], 50)  # nan


def test_summary_separates_rate_limited_requests_from_real_errors():
    results = [(200, 0.010)] * 90 + [(429, 0.001)] * 6 + [(500, 0.5), (0, 30.0)] + [(503, 0.2)] * 2
    out = load_test.summarise(results, elapsed=10.0, concurrency=4)
    assert out["requests"] == 100 and out["throughput_rps"] == 10.0
    assert out["statuses"] == {0: 1, 200: 90, 429: 6, 500: 1, 503: 2}
    assert out["rate_limited_share"] == 0.06 and out["error_rate"] == 0.04  # 429 is not an error
    assert out["latency_ms"]["p50"] == pytest.approx(10.0)  # only successful requests are timed


def test_an_empty_run_reports_total_failure_rather_than_dividing_by_zero():
    out = load_test.summarise([], elapsed=1.0, concurrency=1)
    assert out["error_rate"] == 1.0 and out["requests"] == 0


@pytest.fixture
def stub():
    state = {"status": 200, "delay": 0.0, "hits": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["hits"] += 1
            self.rfile.read(int(self.headers.get("content-length", 0)))
            time.sleep(state["delay"])
            self.send_response(state["status"])
            self.end_headers()
            self.wfile.write(json.dumps({"predicted_price": 1}).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", state
    server.shutdown()


def test_run_hammers_the_endpoint_from_several_threads_and_measures_it(stub):
    url, state = stub
    state["delay"] = 0.01
    out = load_test.run(url, concurrency=4, seconds=1.0)
    assert out["requests"] == state["hits"] > 20
    assert out["statuses"] == {200: out["requests"]} and out["error_rate"] == 0
    assert 8 <= out["latency_ms"]["p50"] < 200


def test_unreachable_servers_count_as_errors_not_crashes():
    out = load_test.run("http://127.0.0.1:1", concurrency=2, seconds=0.3, timeout=1)
    assert out["statuses"].get(0, 0) == out["requests"] > 0 and out["error_rate"] == 1.0


def test_exit_status_reflects_targets_and_rate_limiting(stub, monkeypatch, capsys):
    url, state = stub

    def run_cli(*extra):
        monkeypatch.setattr(
            sys, "argv", ["load_test.py", url, "--seconds", "0.5", "--concurrency", "2", *extra]
        )
        return load_test.main()

    assert run_cli() == 0 and "PASS" in capsys.readouterr().out
    assert run_cli("--p95-ms", "0.0001") == 1 and "FAIL" in capsys.readouterr().out
    state["status"] = 429
    assert (
        run_cli() == 2 and "rate limited" in capsys.readouterr().err
    )  # refusals are not a measurement
    state["status"] = 500
    assert run_cli() == 1
