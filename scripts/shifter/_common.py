#!/usr/bin/env python3
"""Shared helpers for the shifter-780m benchmark and validation scripts.

Standard library only; Docker operations are shelled out to the local CLI.
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def utc_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def run(cmd: list[str], check: bool = True, timeout: float | None = None) -> str:
    proc = subprocess.run(
        cmd, check=False, text=True, capture_output=True, timeout=timeout
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr.strip()}"
        )
    return proc.stdout.strip()


def docker_logs(container: str, since_iso: str) -> str:
    proc = subprocess.run(
        ["docker", "logs", "--since", since_iso, container],
        check=False,
        text=True,
        capture_output=True,
    )
    return proc.stdout + proc.stderr


def fetch_json(url: str, timeout: float = 10.0) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read())


def wait_ready(base_url: str, timeout: float) -> tuple[float, dict[str, Any]]:
    started = time.monotonic()
    deadline = started + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                f"{base_url.rstrip('/')}/models", timeout=3
            ) as response:
                if response.status == 200:
                    payload = json.loads(response.read())
                    return time.monotonic() - started, payload
        except Exception as exc:  # connection refused/reset while loading
            last_error = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"server not ready after {timeout:.0f}s: {last_error}")


def chat_completion(
    base_url: str,
    model: str,
    messages: list[dict[str, Any]],
    max_tokens: int,
    timeout: float,
    reasoning_effort: str | None = None,
) -> tuple[dict[str, Any], float]:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": False,
    }
    if reasoning_effort is not None:
        body["reasoning_effort"] = reasoning_effort
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    wall = time.monotonic() - started
    if status != 200:
        raise RuntimeError(f"unexpected HTTP status {status}: {raw[:200]!r}")
    return json.loads(raw), wall


def post_prompt(
    base_url: str,
    model: str,
    prompt: str,
    max_tokens: int,
    reasoning_effort: str,
    timeout: float,
) -> dict[str, Any]:
    payload, wall = chat_completion(
        base_url,
        model,
        [{"role": "user", "content": prompt}],
        max_tokens,
        timeout,
        reasoning_effort=reasoning_effort,
    )
    return {"payload": payload, "wall_s": wall}


def read_int(path: str) -> int | None:
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def memory_snapshot() -> dict[str, int]:
    snapshot: dict[str, int] = {}
    for key, path in (
        ("gtt_used", "/sys/class/drm/card1/device/mem_info_gtt_used"),
        ("gtt_total", "/sys/class/drm/card1/device/mem_info_gtt_total"),
    ):
        value = read_int(path)
        if value is not None:
            snapshot[key] = value
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith(("MemAvailable:", "MemFree:")):
            name, rest = line.split(":", 1)
            snapshot[name.strip().lower()] = int(rest.strip().split()[0]) * 1024
    return snapshot


def fmt(value: object, digits: int = 1) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_report(
    report: str,
    output: Path | None,
    json_output: Path | None,
    payload: dict[str, Any],
) -> None:
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report)
    if json_output:
        json_output.parent.mkdir(parents=True, exist_ok=True)
        json_output.write_text(json.dumps(payload, indent=2) + "\n")
