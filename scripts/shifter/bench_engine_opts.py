#!/usr/bin/env python3
"""A/B benchmark for shifter-780m engine options (KV Q8, DENSE_SQ).

Recreates the container for each configuration, runs short/decode/long-prefill
and deterministic quality checks, records `timings` plus GTT/`MemAvailable`,
then restores the production configuration from `.env`.

Only the Python standard library and the local `docker` CLI are required.

Usage:
    python3 scripts/shifter/bench_engine_opts.py --tag engine-opts-1 \
      --output /tmp/shifter-engine-opts.md --json-output /tmp/shifter-engine-opts.json
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from _common import (
    ROOT,
    docker_logs,
    fmt,
    load_env,
    memory_snapshot,
    post_prompt,
    utc_iso,
    wait_ready,
    write_report,
)

OVERRIDE_KEYS = ("SHIFTER_KV_Q8",)
DENSE_OVERRIDE = Path("/tmp/shifter-dense-sq-override.yml")

LONG_PARA = (
    "Il gatto dorme sul divano mentre fuori piove e il rumore della pioggia "
    "riempie la stanza. Ogni tanto alza la testa, guarda la finestra e poi "
    "torna a chiudere gli occhi. Nel pomeriggio arriva il sole e il giardino "
    "si riempie di luce dorata. "
)

TESTS = [
    {
        "name": "short-off",
        "prompt": "Rispondi in italiano con una frase breve: qual e' la capitale d'Italia?",
        "max_tokens": 32,
        "reasoning_effort": "off",
    },
    {
        "name": "it-decode",
        "prompt": (
            "Scrivi un paragrafo in italiano di circa 150 parole sulla storia "
            "di Roma, senza usare elenchi."
        ),
        "max_tokens": 192,
        "reasoning_effort": "off",
    },
    {
        "name": "code-decode",
        "prompt": (
            "Write a Python function that implements binary search on a sorted "
            "list, with a docstring and two examples. Keep it under 150 words."
        ),
        "max_tokens": 192,
        "reasoning_effort": "off",
    },
    {
        "name": "it-thinking",
        "prompt": (
            "Scrivi la storia di Roma in italiano in almeno 400 parole, senza "
            "elenchi, con uno stile chiaro e discorsivo."
        ),
        "max_tokens": 192,
        "reasoning_effort": "high",
    },
]

QUALITY_TESTS = [
    {
        "name": "math",
        "prompt": "Quanto fa 17*23? Rispondi solo con il numero.",
        "max_tokens": 16,
    },
    {
        "name": "dante",
        "prompt": "Chi ha scritto la Divina Commedia? Rispondi solo con il nome.",
        "max_tokens": 16,
    },
]


def compose_env(overrides: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in OVERRIDE_KEYS}
    if overrides:
        env.update(overrides)
    return env


def compose_recreate(
    overrides: dict[str, str] | None,
    dense_sq: str | None = None,
) -> None:
    cmd = ["docker", "compose"]
    if dense_sq is not None:
        DENSE_OVERRIDE.write_text(
            "services:\n"
            "  shifter-780m:\n"
            "    environment:\n"
            f"      ENGINE_DENSE_SQ: \"{dense_sq}\"\n"
        )
        cmd += ["-f", str(ROOT / "docker-compose.yml"), "-f", str(DENSE_OVERRIDE)]
    cmd += ["up", "-d", "--no-build", "--force-recreate", "shifter-780m"]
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


def execute_test(
    base_url: str,
    model: str,
    name: str,
    prompt: str,
    max_tokens: int,
    reasoning_effort: str,
    timeout: float,
) -> dict:
    result = post_prompt(
        base_url,
        model,
        prompt,
        max_tokens,
        reasoning_effort,
        timeout,
    )
    payload = result["payload"]
    timings = payload.get("timings") or {}
    usage = payload.get("usage") or {}
    choice = (payload.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    return {
        "name": name,
        "reasoning_effort": reasoning_effort,
        "wall_s": result["wall_s"],
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": (
            usage.get("completion_tokens_details") or {}
        ).get("reasoning_tokens"),
        "finish_reason": choice.get("finish_reason"),
        "answer": message.get("content") or "",
        "timings": timings,
        "has_timings": bool(timings),
    }


def long_prompt() -> str:
    nonce = uuid.uuid4().hex[:12]
    return f"Nonce {nonce}. " + LONG_PARA * 150 + "\n\nRispondi esattamente con OK."


def run_config(
    config: dict,
    base_url: str,
    model: str,
    startup_timeout: float,
    request_timeout: float,
) -> dict:
    since_iso = utc_iso()
    mem_before = memory_snapshot()
    started = time.monotonic()
    compose_recreate(config.get("env"), config.get("dense_sq"))
    wait_ready(base_url, startup_timeout)
    startup_s = time.monotonic() - started
    print(f"[{config['name']}] ready in {startup_s:.1f}s", file=sys.stderr)

    tests = []
    for test in TESTS:
        entry = execute_test(
            base_url,
            model,
            test["name"],
            test["prompt"],
            test["max_tokens"],
            test["reasoning_effort"],
            request_timeout,
        )
        tests.append(entry)
        timings = entry["timings"]
        print(
            f"  {test['name']}: predicted={timings.get('predicted_n')} "
            f"tok/s={timings.get('predicted_per_second')} "
            f"prompt_n={timings.get('prompt_n')} "
            f"prompt_tps={timings.get('prompt_per_second')} "
            f"wall={entry['wall_s']:.2f}s",
            file=sys.stderr,
        )

    long_entry = execute_test(
        base_url,
        model,
        "long-prefill",
        long_prompt(),
        1,
        "off",
        request_timeout,
    )
    tests.append(long_entry)
    lt = long_entry["timings"]
    print(
        f"  long-prefill: prompt_n={lt.get('prompt_n')} "
        f"prompt_tps={lt.get('prompt_per_second')} "
        f"wall={long_entry['wall_s']:.2f}s",
        file=sys.stderr,
    )

    quality = []
    for test in QUALITY_TESTS:
        entry = execute_test(
            base_url,
            model,
            test["name"],
            test["prompt"],
            test["max_tokens"],
            "off",
            request_timeout,
        )
        quality.append(
            {
                "name": test["name"],
                "answer": entry["answer"].strip(),
                "wall_s": entry["wall_s"],
                "prompt_tokens": entry["prompt_tokens"],
                "completion_tokens": entry["completion_tokens"],
            }
        )

    time.sleep(0.3)
    mem_after = memory_snapshot()
    logs = docker_logs("shifter-780m", since_iso)
    log_lines = [
        line
        for line in logs.splitlines()
        if any(
            marker in line
            for marker in (
                "kv cache:",
                "qwen4:",
                "serving ",
                "session:",
                "DENSE_SQ",
                "error",
                "Error",
                "warning",
            )
        )
    ]

    return {
        **config,
        "startup_s": startup_s,
        "mem_before": mem_before,
        "mem_after": mem_after,
        "tests": tests,
        "quality": quality,
        "log_lines": log_lines,
    }


def restore_production(base_url: str, startup_timeout: float) -> float:
    started = time.monotonic()
    compose_recreate(None, None)
    wait_ready(base_url, startup_timeout)
    return time.monotonic() - started


def main() -> int:
    env = load_env(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001/v1")
    parser.add_argument("--model", default=env.get("SHIFTER_NAME", "qwen4-35b-a3b-shi4"))
    parser.add_argument("--tag", default="engine-opts")
    parser.add_argument("--startup-timeout", type=float, default=300.0)
    parser.add_argument("--request-timeout", type=float, default=300.0)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args()

    configs = [
        {
            "name": "kv-fp16-baseline",
            "env": {"SHIFTER_KV_Q8": "0"},
            "dense_sq": None,
            "description": "production config, FP16 KV",
        },
        {
            "name": "kv-q8",
            "env": {"SHIFTER_KV_Q8": "1"},
            "dense_sq": None,
            "description": "ENGINE_KV_Q8=1",
        },
        {
            "name": "dense-sq4",
            "env": {"SHIFTER_KV_Q8": "0"},
            "dense_sq": "4",
            "description": "ENGINE_DENSE_SQ=4 (silent no-op on SHI4 per docs)",
        },
        {
            "name": "dense-sq5",
            "env": {"SHIFTER_KV_Q8": "0"},
            "dense_sq": "5",
            "description": "ENGINE_DENSE_SQ=5 (silent no-op on SHI4 per docs)",
        },
    ]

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
        "### Summary",
        "",
        "| Config | Description | startup s | GTT used MiB after | MemAvailable MiB after | it-decode tok/s | code-decode tok/s | thinking tok/s | long prefill tok/s |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for result in results:
        by_name = {t["name"]: t for t in result["tests"]}
        mem = result["mem_after"]
        lines.append(
            f"| {result['name']} | {result['description']} | "
            f"{result['startup_s']:.1f} | "
            f"{(mem.get('gtt_used') or 0) // 1048576} | "
            f"{(mem.get('memavailable') or 0) // 1048576} | "
            f"{fmt((by_name.get('it-decode', {}).get('timings') or {}).get('predicted_per_second'), 2)} | "
            f"{fmt((by_name.get('code-decode', {}).get('timings') or {}).get('predicted_per_second'), 2)} | "
            f"{fmt((by_name.get('it-thinking', {}).get('timings') or {}).get('predicted_per_second'), 2)} | "
            f"{fmt((by_name.get('long-prefill', {}).get('timings') or {}).get('prompt_per_second'), 1)} |"
        )

    lines.extend(
        [
            "",
            "### Per-test detail",
            "",
            "| Config | Test | prompt_n | predicted_n | predicted tok/s | prompt tok/s | wall s |",
            "|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for result in results:
        for test in result["tests"]:
            timings = test["timings"]
            lines.append(
                f"| {result['name']} | {test['name']} | "
                f"{fmt(timings.get('prompt_n'))} | "
                f"{fmt(timings.get('predicted_n'))} | "
                f"{fmt(timings.get('predicted_per_second'), 2)} | "
                f"{fmt(timings.get('prompt_per_second'), 1)} | "
                f"{test['wall_s']:.2f} |"
            )

    lines.extend(
        [
            "",
            "### Deterministic quality answers (greedy, thinking off)",
            "",
            "| Config | Question | Answer |",
            "|---|---|---|",
        ]
    )
    for result in results:
        for q in result["quality"]:
            lines.append(
                f"| {result['name']} | {q['name']} | {q['answer']!r} |"
            )

    lines.extend(["", "### Server log snippets", ""])
    for result in results:
        lines.append(f"**{result['name']}**")
        lines.append("")
        lines.append("```text")
        lines.extend(result["log_lines"] or ["(no matching log lines)"])
        lines.append("```")
        lines.append("")

    if errors:
        lines.extend(["### Errors", *[f"- {e['name']}: {e['error']}" for e in errors]])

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
