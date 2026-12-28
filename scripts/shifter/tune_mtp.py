#!/usr/bin/env python3
"""MTP/speculative-decoding tuning matrix for shifter-780m.

Recreates the shifter-780m container for each configuration, waits for
/v1/models, runs short Italian/code decode tests, records `timings`, and
restores the production configuration from .env at the end.

Only the Python standard library and the local `docker` CLI are required.

Usage:
    python3 scripts/shifter/tune_mtp.py --tag mtp-matrix-1 \
      --output /tmp/shifter-mtp.md --json-output /tmp/shifter-mtp.json
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from _common import ROOT, fmt, load_env, post_prompt, wait_ready, write_report

IT_VOCAB = "/opt/shifter/vocab/qwen4_mtp_it.txt"
DEFAULT_CONF = "0.40,0.15,0.25"
OVERRIDE_KEYS = (
    "SHIFTER_SPEC_K",
    "SHIFTER_SPEC_CONF",
    "SHIFTER_MTP_VOCAB_FILE",
    "SHIFTER_MTP_VOCAB_SIZE",
)

CONFIGS = [
    {
        "name": "k3-it",
        "spec_k": "3",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": IT_VOCAB,
        "vocab_size": "65536",
    },
    {
        "name": "k1-it",
        "spec_k": "1",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": IT_VOCAB,
        "vocab_size": "65536",
    },
    {
        "name": "k2-it",
        "spec_k": "2",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": IT_VOCAB,
        "vocab_size": "65536",
    },
    {
        "name": "k4-it",
        "spec_k": "4",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": IT_VOCAB,
        "vocab_size": "65536",
    },
    {
        "name": "k1-default-order",
        "spec_k": "1",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": "",
        "vocab_size": "65536",
    },
    {
        "name": "k3-default-order",
        "spec_k": "3",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": "",
        "vocab_size": "65536",
    },
    {
        "name": "k1-full-vocab",
        "spec_k": "1",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": "",
        "vocab_size": "0",
    },
    {
        "name": "k3-full-vocab",
        "spec_k": "3",
        "spec_conf": DEFAULT_CONF,
        "vocab_file": "",
        "vocab_size": "0",
    },
]

IT_LONG = (
    "Scrivi la storia di Roma in italiano in almeno 400 parole, senza elenchi, "
    "con uno stile chiaro e discorsivo."
)
CODE_LONG = (
    "Write a Python module for a small task manager with classes, type hints, "
    "docstrings, and code examples. Aim for at least 400 words."
)

TESTS = [
    {"name": "it-thinking", "prompt": IT_LONG, "max_tokens": 192, "reasoning_effort": "high"},
    {"name": "it-off", "prompt": IT_LONG, "max_tokens": 192, "reasoning_effort": "off"},
    {"name": "code-off", "prompt": CODE_LONG, "max_tokens": 192, "reasoning_effort": "off"},
]


def compose_env(overrides: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in OVERRIDE_KEYS}
    if overrides:
        env.update(overrides)
    return env


def compose_recreate(overrides: dict[str, str] | None) -> None:
    cmd = [
        "docker",
        "compose",
        "up",
        "-d",
        "--no-build",
        "--force-recreate",
        "shifter-780m",
    ]
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        env=compose_env(overrides),
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"docker compose failed ({proc.returncode}):\n"
            f"{proc.stdout.strip()}\n{proc.stderr.strip()}"
        )


def run_config(
    config: dict,
    base_url: str,
    model: str,
    startup_timeout: float,
    request_timeout: float,
) -> dict:
    overrides = {
        "SHIFTER_SPEC_K": config["spec_k"],
        "SHIFTER_SPEC_CONF": config["spec_conf"],
        "SHIFTER_MTP_VOCAB_FILE": config["vocab_file"],
        "SHIFTER_MTP_VOCAB_SIZE": config["vocab_size"],
    }
    started = time.monotonic()
    compose_recreate(overrides)
    wait_ready(base_url, startup_timeout)
    startup_s = time.monotonic() - started
    print(f"[{config['name']}] ready in {startup_s:.1f}s", file=sys.stderr)

    tests = []
    for test in TESTS:
        result = post_prompt(
            base_url,
            model,
            test["prompt"],
            test["max_tokens"],
            test["reasoning_effort"],
            request_timeout,
        )
        payload = result["payload"]
        timings = payload.get("timings") or {}
        usage = payload.get("usage") or {}
        choice = (payload.get("choices") or [{}])[0]
        entry = {
            "test": test["name"],
            "reasoning_effort": test["reasoning_effort"],
            "wall_s": result["wall_s"],
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "reasoning_tokens": (
                usage.get("completion_tokens_details") or {}
            ).get("reasoning_tokens"),
            "finish_reason": choice.get("finish_reason"),
            "prompt_n": timings.get("prompt_n"),
            "cache_n": timings.get("cache_n"),
            "predicted_n": timings.get("predicted_n"),
            "predicted_ms": timings.get("predicted_ms"),
            "predicted_per_second": timings.get("predicted_per_second"),
            "draft_n": timings.get("draft_n"),
            "draft_n_accepted": timings.get("draft_n_accepted"),
            "has_timings": bool(timings),
        }
        tests.append(entry)
        print(
            f"  {test['name']}: predicted={entry['predicted_n']} "
            f"tok/s={entry['predicted_per_second']} "
            f"draft={entry['draft_n_accepted']}/{entry['draft_n']} "
            f"wall={entry['wall_s']:.2f}s",
            file=sys.stderr,
        )

    total_predicted = sum((t.get("predicted_n") or 0) for t in tests)
    total_predicted_ms = sum((t.get("predicted_ms") or 0.0) for t in tests)
    total_draft = sum((t.get("draft_n") or 0) for t in tests)
    total_accepted = sum((t.get("draft_n_accepted") or 0) for t in tests)
    aggregate = {
        "decode_tps": (
            total_predicted / (total_predicted_ms / 1000.0)
            if total_predicted_ms > 0
            else None
        ),
        "accepted_ratio": (
            total_accepted / total_draft if total_draft > 0 else None
        ),
        "draft_accepted": total_accepted,
        "draft_n": total_draft,
        "has_all_timings": all(t["has_timings"] for t in tests),
    }
    return {
        **config,
        "startup_s": startup_s,
        "overrides": overrides,
        "tests": tests,
        "aggregate": aggregate,
    }


def restore_production(base_url: str, startup_timeout: float) -> float:
    started = time.monotonic()
    compose_recreate(None)
    wait_ready(base_url, startup_timeout)
    return time.monotonic() - started


def main() -> int:
    env = load_env(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001/v1")
    parser.add_argument("--model", default=env.get("SHIFTER_NAME", "qwen4-35b-a3b-shi4"))
    parser.add_argument("--tag", default="mtp-matrix")
    parser.add_argument("--startup-timeout", type=float, default=300.0)
    parser.add_argument("--request-timeout", type=float, default=300.0)
    parser.add_argument(
        "--only",
        default="",
        help="comma-separated config names to run (default: all)",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args()

    only = {name.strip() for name in args.only.split(",") if name.strip()}
    configs = [c for c in CONFIGS if not only or c["name"] in only]
    if not configs:
        raise SystemExit("no matching configurations")

    results: list[dict] = []
    errors: list[dict] = []
    restore_s = None
    try:
        for config in configs:
            try:
                results.append(
                    run_config(
                        config,
                        args.base_url,
                        args.model,
                        args.startup_timeout,
                        args.request_timeout,
                    )
                )
            except Exception as exc:
                print(f"[{config['name']}] FAILED: {exc}", file=sys.stderr)
                errors.append({"name": config["name"], "error": str(exc)})
    finally:
        try:
            restore_s = restore_production(args.base_url, args.startup_timeout)
            print(f"production config restored in {restore_s:.1f}s", file=sys.stderr)
        except Exception as exc:
            print(f"FAILED to restore production config: {exc}", file=sys.stderr)
            errors.append({"name": "restore", "error": str(exc)})

    lines = [
        f"## {args.tag}",
        "",
        f"- Base URL: `{args.base_url}`; model `{args.model}`",
        f"- Configurations run: {len(results)}; errors: {len(errors)}",
        (
            f"- Production config restored in **{restore_s:.1f}s**"
            if restore_s is not None
            else "- Production config restore: FAILED"
        ),
        "",
        "| Config | spec-k | vocab | shortlist | SPEC_CONF | startup s | decode tok/s | accepted/draft | accepted |",
        "|---|---:|---:|---|---|---:|---:|---:|---:|",
    ]
    for result in results:
        agg = result["aggregate"]
        accepted_ratio = agg.get("accepted_ratio")
        vocab = "full" if result["vocab_size"] == "0" else result["vocab_size"]
        shortlist = "it" if result["vocab_file"] else "none"
        lines.append(
            f"| {result['name']} | {result['spec_k']} | {vocab} | {shortlist} | "
            f"`{result['spec_conf']}` | {result['startup_s']:.1f} | "
            f"{fmt(agg.get('decode_tps'), 2)} | "
            f"{fmt(accepted_ratio * 100 if accepted_ratio is not None else None, 1)}% | "
            f"{agg.get('draft_accepted')}/{agg.get('draft_n')} |"
        )

    lines.extend(
        [
            "",
            "### Per-test detail",
            "",
            "| Config | Test | prompt_n | predicted_n | predicted tok/s | draft accepted/n | finish |",
            "|---|---|---:|---:|---:|---|---|",
        ]
    )
    for result in results:
        for test in result["tests"]:
            lines.append(
                f"| {result['name']} | {test['test']} | "
                f"{fmt(test.get('prompt_n'))} | {fmt(test.get('predicted_n'))} | "
                f"{fmt(test.get('predicted_per_second'), 2)} | "
                f"{test.get('draft_n_accepted')}/{test.get('draft_n')} | "
                f"{test.get('finish_reason')} |"
            )
    if errors:
        lines.extend(["", "### Errors", *[f"- {item['name']}: {item['error']}" for item in errors]])
    report = "\n".join(lines) + "\n"
    print(report)

    write_report(
        report,
        args.output,
        args.json_output,
        {
            "tag": args.tag,
            "results": results,
            "errors": errors,
            "restore_s": restore_s,
        },
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
