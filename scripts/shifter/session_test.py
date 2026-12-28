#!/usr/bin/env python3
"""Alternating-conversation test for shifter-780m --session-slots.

Sends two long, independent conversations A and B, then sends follow-up turns
to A and B. With --session-slots enabled the server should park the inactive
conversation on the GPU and reuse its KV on the follow-up, so A2/B2 report a
small `prompt_n` and large `cache_n` in `timings`. Without session slots they
re-prefill the whole conversation.

Only the Python standard library and the local `docker` CLI are required.

Usage:
    python3 scripts/shifter/session_test.py --require-reuse
    python3 scripts/shifter/session_test.py --tag baseline --output /tmp/session.md
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

from _common import (
    ROOT,
    chat_completion,
    docker_logs,
    load_env,
    memory_snapshot,
    utc_iso,
    write_report,
)

LONG_PARA = (
    "Il gatto dorme sul divano mentre fuori piove e il rumore della pioggia "
    "riempie la stanza. Ogni tanto alza la testa, guarda la finestra e poi "
    "torna a chiudere gli occhi. Nel pomeriggio arriva il sole e il giardino "
    "si riempie di luce dorata. "
)
FOLLOW_UP = "Rispondi di nuovo esattamente con OK."


def conversation(label: str, repeats: int, nonce: str) -> list[dict]:
    content = (
        f"Conversazione {label}, nonce {nonce}. "
        + LONG_PARA * repeats
        + "\n\nRispondi esattamente con OK."
    )
    return [{"role": "user", "content": content}]


def follow_up(messages: list[dict], assistant_text: str) -> list[dict]:
    return [
        *messages,
        {"role": "assistant", "content": assistant_text},
        {"role": "user", "content": FOLLOW_UP},
    ]


def main() -> int:
    env = load_env(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001/v1")
    parser.add_argument("--model", default=env.get("SHIFTER_NAME", "qwen4-35b-a3b-shi4"))
    parser.add_argument("--container", default="shifter-780m")
    parser.add_argument("--repeats", type=int, default=150)
    parser.add_argument("--max-tokens", type=int, default=16)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument(
        "--require-reuse",
        action="store_true",
        help="exit 1 unless A2 and B2 reuse at least half of their first turn's KV",
    )
    parser.add_argument("--tag", default="session-slots")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args()

    nonce_a = uuid.uuid4().hex[:12]
    nonce_b = uuid.uuid4().hex[:12]
    a1 = conversation("A", args.repeats, nonce_a)
    b1 = conversation("B", args.repeats, nonce_b)

    since_iso = utc_iso()
    mem_before = memory_snapshot()

    results: list[dict] = []

    def run_turn(name: str, messages: list[dict], source: str | None = None) -> dict:
        response, wall = chat_completion(
            args.base_url,
            args.model,
            messages,
            args.max_tokens,
            args.timeout,
            reasoning_effort="off",
        )
        choice = (response.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        timings = response.get("timings") or {}
        prompt_tokens = (response.get("usage") or {}).get("prompt_tokens")
        entry = {
            "name": name,
            "source": source,
            "wall_s": wall,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": (response.get("usage") or {}).get("completion_tokens"),
            "cache_n": timings.get("cache_n"),
            "prompt_n": timings.get("prompt_n"),
            "prompt_ms": timings.get("prompt_ms"),
            "prompt_per_second": timings.get("prompt_per_second"),
            "predicted_n": timings.get("predicted_n"),
            "predicted_per_second": timings.get("predicted_per_second"),
            "finish_reason": choice.get("finish_reason"),
            "answer": content,
            "timings": timings,
        }
        results.append(entry)
        print(
            f"{name}: prompt={prompt_tokens} cache_n={entry['cache_n']} "
            f"prompt_n={entry['prompt_n']} wall={wall:.2f}s answer={content!r}",
            file=sys.stderr,
        )
        return entry

    first_a = run_turn("A1", a1)
    first_b = run_turn("B1", b1)
    a2 = follow_up(a1, first_a["answer"])
    b2 = follow_up(b1, first_b["answer"])
    run_turn("A2", a2, source="A1")
    run_turn("B2", b2, source="B1")

    time.sleep(0.5)
    mem_after = memory_snapshot()
    logs = docker_logs(args.container, since_iso)
    session_lines = [
        line for line in logs.splitlines() if "session:" in line or "cache:" in line
    ]

    by_name = {result["name"]: result for result in results}
    failures: list[str] = []
    for name, first_name in (("A2", "A1"), ("B2", "B1")):
        current = by_name[name]
        first = by_name[first_name]
        cache_n = current.get("cache_n") or 0
        first_prompt = first.get("prompt_tokens") or 0
        if not first_prompt:
            failures.append(f"{name}: missing first-turn prompt_tokens")
        elif cache_n < 0.5 * first_prompt:
            failures.append(
                f"{name}: cache_n {cache_n} < 50% of {first_name} prompt {first_prompt}"
            )

    lines = [
        f"## {args.tag}",
        "",
        f"- Base URL: `{args.base_url}`; model `{args.model}`",
        f"- Repeats per conversation: {args.repeats}",
        (
            f"- Memory before: GTT used {mem_before.get('gtt_used')} / "
            f"{mem_before.get('gtt_total')} bytes, "
            f"MemAvailable {mem_before.get('memavailable', 0) // 1048576} MiB"
        ),
        (
            f"- Memory after: GTT used {mem_after.get('gtt_used')} / "
            f"{mem_after.get('gtt_total')} bytes, "
            f"MemAvailable {mem_after.get('memavailable', 0) // 1048576} MiB"
        ),
        f"- Session/cache log lines: {len(session_lines)}",
        "",
        "| Turn | From | Prompt tok | cache_n | prompt_n | reuse | prompt_ms | wall s | answer |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for result in results:
        prompt_tokens = result.get("prompt_tokens") or 0
        cache_n = result.get("cache_n") or 0
        reuse = f"{100 * cache_n / prompt_tokens:.1f}%" if prompt_tokens else "-"
        lines.append(
            f"| {result['name']} | {result.get('source') or '-'} | "
            f"{result.get('prompt_tokens', '-')} | {result.get('cache_n', '-')} | "
            f"{result.get('prompt_n', '-')} | {reuse} | "
            f"{result.get('prompt_ms', '-')} | {result['wall_s']:.2f} | "
            f"{result.get('answer', '')!r} |"
        )
    if session_lines:
        lines.extend(["", "### Server log", "", "```text", *session_lines, "```"])
    if failures:
        lines.extend(["", "Reuse check FAILED:", *[f"- {item}" for item in failures]])
    else:
        lines.extend(["", "Reuse check passed (A2 and B2 reused >=50% of first-turn KV)."])
    report = "\n".join(lines) + "\n"
    print(report)

    write_report(
        report,
        args.output,
        args.json_output,
        {
            "tag": args.tag,
            "repeats": args.repeats,
            "mem_before": mem_before,
            "mem_after": mem_after,
            "results": results,
            "session_log": session_lines,
            "failures": failures,
        },
    )
    if args.require_reuse and failures:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
