#!/usr/bin/env python3
"""Reproducible smoke tests and benchmarks for the shifter-780m container.

Restarts the container (to measure startup), waits for /v1/models, then runs
the same requests used in shifter/BENCHMARKS.md and prints a Markdown report.
Only the Python standard library and the local `docker` CLI are required.

Usage:
    python3 scripts/shifter/bench.py --tag update-39d3646 --require-timings
    python3 scripts/shifter/bench.py --no-restart --tag current
"""

from __future__ import annotations

import argparse
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from _common import (
    ROOT,
    chat_completion,
    docker_logs,
    fetch_json,
    fmt,
    load_env,
    run,
    utc_iso,
    wait_ready,
    write_report,
)
SHORT_PROMPT = (
    "Rispondi in italiano con una frase breve: qual e la capitale d Italia?"
)
DECODE_PROMPT = (
    "Scrivi un paragrafo in italiano di circa 150 parole sulla storia di Roma, "
    "senza usare elenchi."
)
LONG_PARA = (
    "Il gatto dorme sul divano mentre fuori piove e il rumore della pioggia "
    "riempie la stanza. Ogni tanto alza la testa, guarda la finestra e poi "
    "torna a chiudere gli occhi. Nel pomeriggio arriva il sole e il giardino "
    "si riempie di luce dorata. "
)
CHAT_RE = re.compile(
    r"chat:\s+(\d+)\s+prompt\s+\((\d+)\s+prefilled,\s+([\d.]+)\s+s,\s*(.*?)\),\s+"
    r"(\d+)\s+out\s+\(([\d.]+)\s+s,\s+([\d.]+)\s+tok/s(?:,\s*(.*))?\)"
)


def image_info(image: str) -> tuple[str, str]:
    image_id = run(["docker", "image", "inspect", image, "-f", "{{.Id}}"])
    created = run(["docker", "image", "inspect", image, "-f", "{{.Created}}"])
    return image_id, created


def container_state(container: str) -> str:
    return run(["docker", "inspect", "-f", "{{.State.Status}}", container])


def main() -> int:
    env = load_env(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001/v1")
    parser.add_argument("--container", default="shifter-780m")
    parser.add_argument("--image", default="shifter-780m:local")
    parser.add_argument(
        "--model", default=env.get("SHIFTER_NAME", "qwen4-35b-a3b-shi4")
    )
    parser.add_argument(
        "--tag",
        default=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    )
    parser.add_argument("--startup-timeout", type=float, default=600.0)
    parser.add_argument("--request-timeout", type=float, default=300.0)
    parser.add_argument("--decode-runs", type=int, default=3)
    parser.add_argument("--long-repeats", type=int, default=650)
    parser.add_argument(
        "--no-restart",
        action="store_true",
        help="use an already running container; startup time is not measured",
    )
    parser.add_argument(
        "--require-timings",
        action="store_true",
        help="fail if responses do not include the llama.cpp-style timings object",
    )
    parser.add_argument("--output", type=Path, help="write Markdown report here")
    parser.add_argument("--json-output", type=Path, help="write JSON results here")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    startup = None
    since_iso = utc_iso()

    if not args.no_restart:
        state = container_state(args.container)
        if state == "running":
            run(["docker", "stop", "-t", "15", args.container])
        since_iso = utc_iso()
        started = time.monotonic()
        run(["docker", "start", args.container])
        ready_elapsed, models_payload = wait_ready(
            base_url, args.startup_timeout
        )
        startup = time.monotonic() - started
        print(
            f"server ready in {startup:.1f}s ({ready_elapsed:.1f}s polling)",
            file=sys.stderr,
        )
    else:
        state = container_state(args.container)
        if state != "running":
            raise SystemExit(f"container {args.container} is {state}, not running")
        models_payload = fetch_json(f"{base_url}/models")
        startup = None

    tests: list[dict] = [
        {
            "name": "short-chat",
            "messages": [{"role": "user", "content": SHORT_PROMPT}],
            "max_tokens": 32,
        },
        *[
            {
                "name": f"decode-{i}",
                "messages": [{"role": "user", "content": DECODE_PROMPT}],
                "max_tokens": 200,
            }
            for i in range(1, args.decode_runs + 1)
        ],
        {
            "name": "long-prefill",
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"Nonce {uuid.uuid4().hex[:12]}. "
                        + LONG_PARA * args.long_repeats
                        + "\n\nDomanda finale: quante volte compare la parola "
                        "gatto nel testo? Rispondi solo con un numero."
                    ),
                }
            ],
            "max_tokens": 1,
        },
    ]

    results: list[dict] = []
    for test in tests:
        response, wall = chat_completion(
            base_url,
            args.model,
            test["messages"],
            test["max_tokens"],
            args.request_timeout,
        )
        usage = response.get("usage", {})
        timings = response.get("timings")
        choice = (response.get("choices") or [{}])[0]
        message = choice.get("message", {})
        results.append(
            {
                "name": test["name"],
                "wall_s": wall,
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "cached_tokens": (
                    usage.get("prompt_tokens_details") or {}
                ).get("cached_tokens"),
                "reasoning_tokens": (
                    usage.get("completion_tokens_details") or {}
                ).get("reasoning_tokens"),
                "has_reasoning_content": bool(
                    message.get("reasoning_content")
                ),
                "reasoning_chars": len(message.get("reasoning_content") or ""),
                "finish_reason": choice.get("finish_reason"),
                "timings": timings,
                "has_content": bool(message.get("content")),
            }
        )
        msg = (
            f"{test['name']}: {results[-1]['prompt_tokens']} prompt, "
            f"{results[-1]['completion_tokens']} out, {wall:.2f}s"
        )
        if timings:
            msg += (
                f", prompt {timings.get('prompt_per_second', 0):.1f} tok/s, "
                f"predicted {timings.get('predicted_per_second', 0):.1f} tok/s"
            )
        print(msg, file=sys.stderr)

    time.sleep(0.5)
    logs = docker_logs(args.container, since_iso)
    chat_lines = []
    for line in logs.splitlines():
        match = CHAT_RE.search(line)
        if match:
            chat_lines.append(match)
    if len(chat_lines) < len(results):
        print(
            f"warning: found {len(chat_lines)} chat log lines for "
            f"{len(results)} requests",
            file=sys.stderr,
        )
    # Pair the last N chat lines with our requests (startup may print none).
    paired = chat_lines[-len(results) :] if len(chat_lines) >= len(results) else chat_lines
    for result, match in zip(results, paired):
        result["log"] = {
            "prompt": int(match.group(1)),
            "prefilled": int(match.group(2)),
            "prefill_s": float(match.group(3)),
            "cache": match.group(4),
            "out": int(match.group(5)),
            "decode_s": float(match.group(6)),
            "decode_tps": float(match.group(7)),
            "spec": match.group(8),
        }
        result["prefill_tps"] = (
            result["log"]["prefilled"] / result["log"]["prefill_s"]
            if result["log"]["prefill_s"] > 0
            else None
        )

    vk_line = next((l for l in logs.splitlines() if "vk:" in l), None)
    qwen_line = next((l for l in logs.splitlines() if "qwen4:" in l), None)
    try:
        image_id, image_created = image_info(args.image)
    except Exception:
        image_id, image_created = "?", "?"

    missing_timings = [r["name"] for r in results if not r.get("timings")]
    model_ids = [m.get("id") for m in (models_payload.get("data") or [])]

    lines = [
        f"## {args.tag}",
        "",
        f"- Image: `{args.image}` (`{image_id[:12]}`), created `{image_created}`",
        f"- Container: `{args.container}`; `/v1/models` ids: {model_ids}",
        (
            f"- Startup (stopped container -> `/v1/models` 200): "
            f"**{startup:.1f} s**"
            if startup is not None
            else "- Startup: not measured (`--no-restart`)"
        ),
        f"- Chat log lines matched: {len(chat_lines)}",
        f"- `timings` present: {'yes' if not missing_timings else 'no (' + ', '.join(missing_timings) + ')'}",
        f"- `reasoning_content` present: {sum(1 for r in results if r['has_reasoning_content'])}/{len(results)} responses",
        "",
        "| Test | Prompt tok | Prefilled | Prefill s | Prefill tok/s | Out tok | Reason tok | Decode s | Decode tok/s | Spec | Wall s |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for result in results:
        log = result.get("log") or {}
        lines.append(
            "| {name} | {prompt} | {prefilled} | {ps} | {ptps} | {out} | {rtok} | "
            "{ds} | {dtps} | {spec} | {wall} |".format(
                name=result["name"],
                prompt=result.get("prompt_tokens") or "-",
                prefilled=log.get("prefilled", "-"),
                ps=fmt(log.get("prefill_s"), 2),
                ptps=fmt(result.get("prefill_tps"), 1),
                out=result.get("completion_tokens") or "-",
                rtok=fmt(result.get("reasoning_tokens")),
                ds=fmt(log.get("decode_s"), 2),
                dtps=fmt(log.get("decode_tps"), 1),
                spec=log.get("spec") or "-",
                wall=fmt(result["wall_s"], 2),
            )
        )
    if startup is not None:
        decode_rows = [r for r in results if r["name"].startswith("decode-")]
        decode_values = [
            r["log"]["decode_tps"] for r in decode_rows if r.get("log")
        ]
        if decode_values:
            avg = sum(decode_values) / len(decode_values)
            lines.append(
                f"\nDecode average ({len(decode_values)} runs): **{avg:.1f} tok/s**"
            )
    if missing_timings:
        lines.append("\nNo `timings` object in responses.")
    else:
        lines.extend(
            [
                "",
                "### timings",
                "",
                "| Test | cache_n | prompt_n | prompt tok/s | predicted_n | predicted tok/s | draft_n | draft accepted |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for result in results:
            t = result["timings"] or {}
            lines.append(
                "| {name} | {cache} | {pn} | {pps} | {predn} | {predps} | {dn} | {da} |".format(
                    name=result["name"],
                    cache=fmt(t.get("cache_n")),
                    pn=fmt(t.get("prompt_n")),
                    pps=fmt(t.get("prompt_per_second"), 1),
                    predn=fmt(t.get("predicted_n")),
                    predps=fmt(t.get("predicted_per_second"), 1),
                    dn=fmt(t.get("draft_n")),
                    da=fmt(t.get("draft_n_accepted")),
                )
            )
    if vk_line:
        lines.append(f"\nStartup log: `{vk_line.strip()}`")
    if qwen_line:
        lines.append(f"\nModel log: `{qwen_line.strip()}`")

    report = "\n".join(lines) + "\n"
    print(report)
    write_report(
        report,
        args.output,
        args.json_output,
        {
            "tag": args.tag,
            "image": args.image,
            "image_id": image_id,
            "image_created": image_created,
            "startup_s": startup,
            "models": model_ids,
            "results": results,
            "vk": vk_line,
            "qwen4": qwen_line,
        },
    )
    if args.require_timings and missing_timings:
        print(
            f"error: timings missing on: {', '.join(missing_timings)}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
