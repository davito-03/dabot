"""Small acceptance load test for the dashboard API."""

from __future__ import annotations

import argparse
import concurrent.futures
import time
import urllib.error
import urllib.request


def request(url: str) -> tuple[int, float]:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            response.read()
            return response.status, (time.perf_counter() - started) * 1000
    except urllib.error.HTTPError as exc:
        return exc.code, (time.perf_counter() - started) * 1000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8090")
    parser.add_argument("--requests", type=int, default=200)
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    health_url = f"{base_url}/healthz"
    load_url = f"{base_url}/api/status"
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        results = list(pool.map(lambda _: request(load_url), range(args.requests)))

    statuses = [status for status, _ in results]
    latencies = [latency for _, latency in results]
    if 429 not in statuses:
        raise SystemExit("FAIL: no HTTP 429 observed; global rate limiting is not active")
    probe_status, probe_ms = request(health_url)
    if probe_status != 200:
        raise SystemExit(f"FAIL: health probe returned HTTP {probe_status}")
    if probe_ms >= 200:
        raise SystemExit(f"FAIL: health probe took {probe_ms:.1f} ms")
    print(
        f"PASS: {len(results)} requests, HTTP 429 observed, "
        f"p95={sorted(latencies)[max(0, int(len(latencies) * .95) - 1)]:.1f} ms, "
        f"probe={probe_ms:.1f} ms"
    )


if __name__ == "__main__":
    main()
