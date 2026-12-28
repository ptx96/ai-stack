#!/usr/bin/env python3
"""End-to-end check of OpenCode reasoning variants for shifter-780m.

Runs `opencode run --standalone --format json` for each variant via the local
shifter provider, records the final answer and reasoning token count, and
verifies budgeted variants cap their reasoning on a long reasoning prompt.

Only the Python standard library and the local `opencode` CLI are required.

Usage:
    python3 scripts/shifter/opencode_variants_test.py --require-budgets \
      --output /tmp/opencode-variants.md --json-output /tmp/opencode-variants.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from _common import write_report

MODEL = "shifter/qwen4-35b-a3b-shi4"
SHORT_PROMPT = "Rispondi esattamente con OK."
LONG_PROMPT = (
    "Risolvi passo passo, senza usare strumenti, e rispondi in massimo 150 parole: "
    "quanti interi n con 1<=n<=2000 soddisfano (a) n e n+6 sono entrambi primi "
    "e (b) la somma delle cifre di n e' pari? Verifica i casi limite e fornisci "
    "il risultato."
)
VARIANTS = [
    {"id": "xhigh", "budget": None, "long": False},
    {"id": "high", "budget": None, "long": False},
    {"id": "low", "budget": None, "long": False},
    {"id": "off", "budget": None, "long": False},
    {"id": "no-thinking", "budget": None, "long": False},
    {"id": "low-512", "budget": 512, "long": True},
    {"id": "high-2048", "budget": 2048, "long": True},
    {"id": "fast", "budget": 256, "long": True},
]


def run_opencode(variant: str, prompt: str, timeout: float) -> dict:
    started = time.monotonic()
    proc = subprocess.run(
        [
            "opencode",
            "run",
            "--standalone",
            "--format",
            "json",
            "-m",
            f"{MODEL}#{variant}",
            prompt,
        ],
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    wall = time.monotonic() - started
    rows = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    texts = [
        row.get("part", {}).get("text", "")
        for row in rows
        if row.get("type") == "text"
    ]
    finishes = [
        row.get("part", {})
        for row in rows
        if row.get("type") == "step_finish"
    ]
    tokens = {}
    for finish in finishes:
        for key, value in (finish.get("tokens") or {}).items():
            if key == "cache" and isinstance(value, dict):
                cache = tokens.setdefault("cache", {})
                for ck, cv in value.items():
                    cache[ck] = cache.get(ck, 0) + (cv or 0)
            elif isinstance(value, (int, float)):
                tokens[key] = tokens.get(key, 0) + value
    reasons = [finish.get("reason") for finish in finishes]
    return {
        "variant": variant,
        "exit_code": proc.returncode,
        "wall_s": wall,
        "answer": "".join(texts).strip(),
        "reasoning_tokens": tokens.get("reasoning"),
        "output_tokens": tokens.get("output"),
        "input_tokens": tokens.get("input"),
        "tokens": tokens,
        "finish_reasons": reasons,
        "stderr": proc.stderr.strip()[-500:],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument(
        "--require-budgets",
        action="store_true",
        help="fail if a budgeted variant exceeds its budget (with 64-token tolerance)",
    )
    parser.add_argument("--tag", default="opencode-variants")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args()

    short_results = []
    for variant in VARIANTS:
        result = run_opencode(variant["id"], SHORT_PROMPT, args.timeout)
        short_results.append(result)
        print(
            f"[short {variant['id']}] exit={result['exit_code']} "
            f"reasoning={result['reasoning_tokens']} "
            f"answer={result['answer']!r}",
            file=sys.stderr,
        )

    long_results = []
    for variant in VARIANTS:
        if not variant["long"]:
            continue
        result = run_opencode(variant["id"], LONG_PROMPT, args.timeout)
        result["budget"] = variant["budget"]
        long_results.append(result)
        print(
            f"[long {variant['id']}] exit={result['exit_code']} "
            f"reasoning={result['reasoning_tokens']} "
            f"output={result['output_tokens']} answer_len={len(result['answer'])} "
            f"wall={result['wall_s']:.1f}s",
            file=sys.stderr,
        )

    failures: list[str] = []
    for result in [*short_results, *long_results]:
        if result["exit_code"] != 0:
            failures.append(
                f"{result['variant']}: exit {result['exit_code']}: {result['stderr']}"
            )
    if args.require_budgets:
        for result in long_results:
            budget = result.get("budget")
            reasoning = result.get("reasoning_tokens") or 0
            if budget is not None and reasoning > budget + 64:
                failures.append(
                    f"{result['variant']}: reasoning {reasoning} exceeds "
                    f"budget {budget} + 64"
                )

    lines = [
        f"## {args.tag}",
        "",
        f"- Model: `{MODEL}`; errors: {len(failures)}",
        "",
        "### Short prompt (`{SHORT_PROMPT}`)",
        "",
        "| Variant | Answer | Reasoning tok | Output tok | Wall s | Exit |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for result in short_results:
        lines.append(
            f"| {result['variant']} | {result['answer']!r} | "
            f"{result['reasoning_tokens'] if result['reasoning_tokens'] is not None else '-'} | "
            f"{result['output_tokens'] if result['output_tokens'] is not None else '-'} | "
            f"{result['wall_s']:.2f} | {result['exit_code']} |"
        )
    lines.extend(
        [
            "",
            "### Long reasoning prompt (budget check)",
            "",
            "| Variant | Budget | Reasoning tok | Output tok | Answer chars | Wall s |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for result in long_results:
        budget = result.get("budget")
        lines.append(
            f"| {result['variant']} | {budget if budget is not None else 'unlimited'} | "
            f"{result['reasoning_tokens'] if result['reasoning_tokens'] is not None else '-'} | "
            f"{result['output_tokens'] if result['output_tokens'] is not None else '-'} | "
            f"{len(result['answer'])} | {result['wall_s']:.2f} |"
        )
    if failures:
        lines.extend(["", "FAILED:", *[f"- {failure}" for failure in failures]])
    else:
        lines.extend(["", "All variant checks passed."])
    report = "\n".join(lines) + "\n"
    print(report)

    write_report(
        report,
        args.output,
        args.json_output,
        {
            "tag": args.tag,
            "short": short_results,
            "long": long_results,
            "failures": failures,
        },
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
