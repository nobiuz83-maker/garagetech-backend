#!/usr/bin/env python3
"""Measure read-only authenticated endpoint behavior at 1, 3, and 5 clients."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import pathlib
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class MemorySample:
    available_bytes: int
    swap_used_bytes: int
    php_fpm_pss_bytes: int
    php_fpm_process_count: int
    mariadb_pss_bytes: int
    mariadb_process_count: int


def read_memory_values() -> dict[str, int]:
    memory_values: dict[str, int] = {}
    for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
        key, value, *_unit = line.split()
        memory_values[key.rstrip(":")] = int(value) * 1024
    return memory_values


def process_metrics(process_name_prefix: str) -> tuple[int, int]:
    process_count = 0
    process_memory_bytes = 0
    for process_directory in pathlib.Path("/proc").iterdir():
        if not process_directory.name.isdigit():
            continue
        try:
            process_name = (process_directory / "comm").read_text().strip()
            if not process_name.startswith(process_name_prefix):
                continue
            process_count += 1
            for memory_line in (process_directory / "smaps_rollup").read_text().splitlines():
                if memory_line.startswith("Pss:"):
                    process_memory_bytes += int(memory_line.split()[1]) * 1024
                    break
        except (FileNotFoundError, PermissionError, ProcessLookupError, ValueError):
            continue
    return process_count, process_memory_bytes


def sample_memory() -> MemorySample:
    memory_values = read_memory_values()
    php_fpm_process_count, php_fpm_pss_bytes = process_metrics("php-fpm")
    mariadb_process_count, mariadb_pss_bytes = process_metrics("mariadbd")
    return MemorySample(
        available_bytes=memory_values.get("MemAvailable", 0),
        swap_used_bytes=max(0, memory_values.get("SwapTotal", 0) - memory_values.get("SwapFree", 0)),
        php_fpm_pss_bytes=php_fpm_pss_bytes,
        php_fpm_process_count=php_fpm_process_count,
        mariadb_pss_bytes=mariadb_pss_bytes,
        mariadb_process_count=mariadb_process_count,
    )


def sample_memory_until_stopped(stop_event: threading.Event, samples: list[MemorySample]) -> None:
    while not stop_event.is_set():
        samples.append(sample_memory())
        stop_event.wait(0.5)


def load_cookie_header(cookie_file_path: pathlib.Path | None) -> str | None:
    if cookie_file_path is None:
        return None
    if cookie_file_path.stat().st_mode & 0o077:
        raise SystemExit("Cookie file permissions must not allow group or other access.")
    cookie_header = cookie_file_path.read_text().strip()
    if not cookie_header or "\n" in cookie_header or "\r" in cookie_header:
        raise SystemExit("Cookie file must contain one non-empty Cookie header value.")
    return cookie_header


def request_endpoint(
    endpoint_url: str,
    cookie_header: str | None,
    timeout_seconds: float,
    tls_context: ssl.SSLContext,
) -> tuple[int, float]:
    request_headers = {"Accept": "application/json", "User-Agent": "ViCarTech-Production-Lite-Load-Review/1.0"}
    if cookie_header is not None:
        request_headers["Cookie"] = cookie_header
    request = urllib.request.Request(endpoint_url, headers=request_headers, method="GET")
    request_started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds, context=tls_context) as response:
            response.read(4096)
            status_code = response.status
    except urllib.error.HTTPError as error:
        status_code = error.code
        error.read(4096)
    except (urllib.error.URLError, TimeoutError, OSError):
        status_code = 0
    return status_code, time.perf_counter() - request_started


def percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0
    value_index = min(len(sorted_values) - 1, int((len(sorted_values) - 1) * fraction))
    return round(sorted_values[value_index], 3)


def summarize_memory(samples: list[MemorySample]) -> dict[str, int]:
    return {
        "minimum_mem_available_bytes": min(sample.available_bytes for sample in samples),
        "maximum_swap_used_bytes": max(sample.swap_used_bytes for sample in samples),
        "maximum_php_fpm_pss_bytes": max(sample.php_fpm_pss_bytes for sample in samples),
        "maximum_php_fpm_process_count": max(sample.php_fpm_process_count for sample in samples),
        "maximum_mariadb_pss_bytes": max(sample.mariadb_pss_bytes for sample in samples),
        "maximum_mariadb_process_count": max(sample.mariadb_process_count for sample in samples),
    }


def run_concurrency_level(
    concurrency: int,
    duration_seconds: int,
    endpoint_urls: list[str],
    cookie_header: str | None,
    timeout_seconds: float,
    tls_context: ssl.SSLContext,
) -> dict[str, object]:
    memory_samples: list[MemorySample] = []
    stop_sampling = threading.Event()
    memory_sampler = threading.Thread(
        target=sample_memory_until_stopped,
        args=(stop_sampling, memory_samples),
        daemon=True,
    )
    memory_sampler.start()
    test_started_at = datetime.now(timezone.utc)
    level_started = time.perf_counter()

    def exercise_client(client_number: int) -> list[tuple[int, float]]:
        client_request_results: list[tuple[int, float]] = []
        stop_at = time.monotonic() + duration_seconds
        while time.monotonic() < stop_at:
            endpoint_url = endpoint_urls[(client_number + len(client_request_results)) % len(endpoint_urls)]
            client_request_results.append(
                request_endpoint(endpoint_url, cookie_header, timeout_seconds, tls_context)
            )
        return client_request_results

    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
        client_results = list(executor.map(exercise_client, range(concurrency)))
    request_results = [
        request_result
        for client_result in client_results
        for request_result in client_result
    ]
    elapsed_total_seconds = time.perf_counter() - level_started
    stop_sampling.set()
    memory_sampler.join()
    if not memory_samples:
        memory_samples.append(sample_memory())

    status_counts = Counter(str(status_code) for status_code, _duration in request_results)
    response_times = sorted(duration for _status_code, duration in request_results)
    successful_requests = sum(status_code in range(200, 300) for status_code, _duration in request_results)
    request_count = len(request_results)
    return {
        "concurrent_clients": concurrency,
        "duration_seconds": duration_seconds,
        "started_at_utc": test_started_at.isoformat(),
        "elapsed_seconds": round(elapsed_total_seconds, 3),
        "successful_requests": successful_requests,
        "total_requests": request_count,
        "http_status_counts": dict(sorted(status_counts.items())),
        "latency": {
            "p50_seconds": percentile(response_times, 0.50),
            "p95_seconds": percentile(response_times, 0.95),
            "max_seconds": round(max(response_times, default=0), 3),
        },
        "memory": summarize_memory(memory_samples),
    }


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", action="append", required=True, help="Repeat for each read-only GET endpoint.")
    parser.add_argument("--cookie-file", type=pathlib.Path, help="Private file containing one Cookie header value.")
    parser.add_argument("--duration-seconds", type=int, default=300)
    parser.add_argument("--timeout-seconds", type=float, default=10)
    parser.add_argument("--ca-file", type=pathlib.Path, help="Optional CA file for private HTTPS service endpoints.")
    parser.add_argument("--client-certificate", type=pathlib.Path, help="Optional client certificate for mTLS endpoints.")
    parser.add_argument("--client-key", type=pathlib.Path, help="Optional client key for mTLS endpoints.")
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    if arguments.duration_seconds < 1 or arguments.timeout_seconds <= 0:
        raise SystemExit("Duration and timeout must be positive.")
    if (arguments.client_certificate is None) != (arguments.client_key is None):
        raise SystemExit("Pass both a client certificate and client key for mTLS, or neither.")
    cookie_header = load_cookie_header(arguments.cookie_file)
    tls_context = ssl.create_default_context(cafile=str(arguments.ca_file) if arguments.ca_file else None)
    if arguments.client_certificate is not None and arguments.client_key is not None:
        tls_context.load_cert_chain(str(arguments.client_certificate), str(arguments.client_key))
    measurements = [
        run_concurrency_level(
            concurrency,
            arguments.duration_seconds,
            arguments.endpoint,
            cookie_header,
            arguments.timeout_seconds,
            tls_context,
        )
        for concurrency in (1, 3, 5)
    ]
    print(json.dumps({"measurements": measurements}, indent=2))
    return 0 if all(
        measurement["successful_requests"] == measurement["total_requests"]
        for measurement in measurements
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
