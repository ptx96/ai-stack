# shifter-780m benchmarks

Validation log for the Docker image built from
`busterwood/shifter-780m` (`shifter/Dockerfile`, model pinned in `.env`).

Host: Radeon 780M (RADV PHOENIX), 58 GiB RAM, Qwen4-35B-A3B-SHI4 + GSQ-RCO
engram, capacity 98304, spec-k 3.

## Reproduce

```bash
python3 scripts/shifter/bench.py --tag <label> --output /tmp/shifter-bench.md \
  --json-output /tmp/shifter-bench.json --require-timings
```

The script stops/starts the `shifter-780m` container, measures startup to
`/v1/models` 200, runs the short chat, three 200-token decodes and the
~35.8k-token prefill below, and prints/saves a Markdown report. It uses only
Python's standard library and `docker`. `--no-restart` benchmarks an already
running container without a startup measurement; drop `--require-timings` for
pre-timings images. Startup is cache-sensitive: cold disk ~131 s on the
baseline image, warm page cache ~17 s; record which one applies.

## Baseline — image `2eba9726a459` (pin `27a9eda`, built 2026-12-12)

Tagged as `shifter-780m:old-27a9eda` before updating.

| Test | Result |
|---|---|
| Container start to `/v1/models` 200 (cold disk, log timestamps) | 131.5 s |
| Container start to `/v1/models` 200 (warm, script run) | 17.2 s |
| Short chat, 38 prompt / 32 out (thinking model) | 0.81 s, 39.6 tok/s, spec 2.91/round (21/30) |
| Decode 200 tokens, 48 prompt (3 runs) | 27.6 / 28.2 / 27.4 tok/s, avg 27.7, spec 1.83/round |
| Long prefill ~35809 tokens, max_tokens 1 | 53.59 s, 668.2 tok/s |
| Response `timings` object | absent (only `usage`) |

Startup log:
`vk: AMD Radeon 780M (RADV PHOENIX), device-local 29.33 GiB (budget 27.57), ... cooperative matrix 1`
`qwen4: 40 layers (30 GDN + 10 QSA + MTP), resident 25.02 GiB, ... kv 2442.0 MiB (98304 pos)`

Test notes:
- `max_tokens=200` with `temperature=0` was fully consumed by reasoning
  tokens (no visible answer), normal for the baseline.
- Long prompt: repeated Italian text plus a random nonce, cache miss
  (`miss` in `chat:` log); actual prompt token count varies by a few tokens.
- Decode throughput comes from the server `chat:` log line (`out (... tok/s,
  spec ...)`) because the baseline has no `timings` field.
- Raw baseline script output (temporary): `/tmp/shifter-baseline-script.md`.

## Post-update — image `0d82c67efe03` (pin `39d3646`, uv `0.14.0`, Italian MTP)

Built 2026-12-24. Same script, warm model start:

| Test | Baseline (`27a9eda`) | Update (`39d3646`) |
|---|---:|---:|
| Startup (stopped container -> `/v1/models` 200, warm) | 17.2 s | 23.0 s (init 19.5 s) |
| Short chat, 32 out | 0.81 s, 39.6 tok/s, spec 2.91 (21/30) | 0.75 s, 42.5 tok/s, spec 3.20 (22/27) |
| Decode 200 tokens x3 (avg) | 27.7 tok/s, spec 1.83 (91/234) | 27.7 tok/s, spec 1.94 (97/224) |
| Long prefill ~35810 tokens | 53.59 s, 668.2 tok/s | 54.27 s, 659.8 tok/s |
| `timings` object | absent | present on all 5 responses |
| `reasoning_content` | present (short-chat: 23 reasoning + 9 answer) | present 5/5 (short-chat: 23 reasoning + 9 answer; decode 200 = 200 reasoning) |

Startup breakdown from logs on the updated image:

```text
mtp: draft shortlist order from /opt/shifter/vocab/qwen4_mtp_it.txt (65536 ids, then default order)
qwen4 upload: 1755 tensors (19.56 GiB) uploaded in 10.47 s (1.87 GiB/s)
qwen4 upload: done in 12.66 s total (page-cache release 0.00 s)
qwen4: 40 layers (30 GDN + 10 QSA + MTP), resident 25.05 GiB, ... [init 19.5 s, reset 0.01 s]
serving qwen4-35b-a3b-shi4 on http://0.0.0.0:8000/v1 (port 8000) in 22.4 s
```

### `timings` fields (llama.cpp-compatible)

| Test | cache_n | prompt_n | prompt_per_second | predicted_n | predicted_per_second | draft_n | draft_n_accepted |
|---|---:|---:|---:|---:|---:|---:|---:|
| short-chat | 0 | 38 | 42.16 | 32 | 41.21 | 27 | 22 |
| decode-1 | 0 | 48 | 56.90 | 200 | 27.55 | 224 | 97 |
| decode-2 | 44 | 4 | 13.02 | 200 | 28.51 | 224 | 97 |
| decode-3 | 44 | 4 | 12.18 | 200 | 26.90 | 224 | 97 |
| long-prefill | 0 | 35810 | 659.79 | 1 | 0.0 | - | - |

Notes:
- `prompt_n` counts only uncached tokens; `cache_n` exposes prefix reuse.
- `predicted_per_second` is decode-only; `predicted_n == 1` reports `0.0`
  (llama.cpp convention: first token is not a predicted step).
- `draft_n_accepted / draft_n` gives speculative acceptance; compare it across
  updates or MTP vocab settings.
- Startup 17.2 vs 23.0 s here is with warm page cache; cold baseline was 131.5 s.
  The updated image logs its phases (`init 19.5 s`, `upload 10.47 s`).

## Session slots — alternating conversations

Config in `docker-compose.yml` (overridable from `.env`):

```text
--session-slots 2 --session-max-tokens 65536 --kv-budget 262144
```

`scripts/shifter/session_test.py` sends two independent ~8.3k-token Italian
conversations A and B, then a follow-up turn to each, with thinking off.
Before enabling session slots (`baseline-no-session`), both follow-ups re-prefilled
the whole conversation; after enabling, both reused the parked KV:

| Turn | Prompt tok | cache_n | prompt_n | Reuse | Wall baseline | Wall slots |
|---|---:|---:|---:|---:|---:|---:|
| A1 | 8297 / 8299 | 0 | full | 0.0% | 11.05 s | 10.96 s |
| B1 | 8298 / 8298 | 0 | full | 0.0% | 11.05 s | 10.89 s |
| A2 | 8318 / 8320 | 0 / 8300 | 8318 / 20 | 0.0% / 99.8% | 11.94 s | 1.17 s |
| B2 | 8319 / 8319 | 0 / 8299 | 8319 / 20 | 0.0% / 99.8% | 11.66 s | 1.16 s |

Server logs confirm parking (`session: parked 8300 tokens in pair 0 (0.04 s)`),
and follow-ups report `session@8300` / `session@8299`. GTT usage rose from
25.65 GB to 26.19 GB (~0.51 GiB for two parked copies) and `MemAvailable`
stayed at ~24.8 GiB. `--kv-budget 262144` is a ceiling (~6.4 GiB full precision);
only used positions consume GTT.

Reproduce:

```bash
python3 scripts/shifter/session_test.py --tag session-slots-2 --require-reuse \
  --output /tmp/shifter-session.md --json-output /tmp/shifter-session.json
```

## Watchdog and MTP/speculative matrix

Compose now also sets `--worker-stall-timeout 120` (kills and restarts a worker
that makes no progress for 120 s), `--mtp-vocab` (`SHIFTER_MTP_VOCAB_SIZE`,
default 65536) and `ENGINE_SPEC_CONF` (`SHIFTER_SPEC_CONF`, default
`0.40,0.15,0.25`).

`scripts/shifter/tune_mtp.py` recreated the container for each configuration,
ran an Italian thinking test, an Italian no-thinking test, and a code
no-thinking test (192 output tokens each, greedy), then restored the `.env`
production configuration. All 8 configurations succeeded.

| Config | spec-k | vocab | shortlist | decode tok/s | accepted/draft | accepted |
|---|---:|---:|---|---:|---:|---:|
| k3-it (current) | 3 | 65536 | it | **34.32** | 333/612 | 54.4% |
| k2-it | 2 | 65536 | it | 32.77 | 300/500 | 60.0% |
| k1-it | 1 | 65536 | it | 32.27 | 242/321 | 75.4% |
| k4-it | 4 | 65536 | it | 31.84 | 338/721 | 46.9% |
| k3-default-order | 3 | 65536 | none | 32.18 | 326/625 | 52.2% |
| k1-default-order | 1 | 65536 | none | 30.51 | 234/325 | 72.0% |
| k1-full-vocab | 1 | full | none | 29.31 | 243/320 | 75.9% |
| k3-full-vocab | 3 | full | none | 28.74 | 330/600 | 55.0% |

Findings:
- `--spec-k 3` + Italian shortlist stays the best overall (~34.3 tok/s).
- `k1` accepts more drafts (75% vs 54%) but drafts less per step, so total
  throughput is lower.
- The Italian shortlist improves throughput ~6.6% over the default order at
  k3 (`32.18 -> 34.32`); full-vocab drafting is slower still.
- Code agrees: k3-it 40.8 tok/s vs 35.9 default-order and 34.0 full-vocab
  at k3.
- Total runtime ~7 min for 8 recreate cycles; reuse with
  `python3 scripts/shifter/tune_mtp.py --tag mtp-matrix-2`.

## OpenCode reasoning-budget variants

Added in `~/.config/opencode/opencode.json` (alongside `xhigh`, `high`, `low`,
`off`, `no-thinking`):

| Variant | Body | Purpose |
|---|---|---|
| `low-512` | `reasoning_effort: low`, `reasoning_budget_tokens: 512` | bounded low reasoning |
| `high-2048` | `reasoning_effort: high`, `reasoning_budget_tokens: 2048` | bounded high reasoning |
| `fast` | `reasoning_effort: low`, `reasoning_budget_tokens: 256` | short/low-latency tasks |

End-to-end checks (`opencode run --standalone --format json`, hard reasoning
prompt, input ~70 tok):

| Variant | Reasoning tokens | Output tokens | Result |
|---|---:|---:|---|
| `low-512` | **512** (exact cap) | 2969 | stop, full answer |
| `high-2048` | **2048** (exact cap) | 4083 | stop, full answer |
| `fast` (max 150 words) | **256** (exact cap) | 511 | stop, full answer |
| `high` unbounded | 16384 × 3 attempts | 0 | hit output limit; no answer |

Direct API check confirmed `reasoning_budget_tokens: 256` yields
`reasoning_tokens: 256`. Short-prompt checks for all three new variants exit 0
and answer `OK`. Reuse with `scripts/shifter/opencode_variants_test.py`
(`--require-budgets`).

## Engine options A/B: KV Q8 and DENSE_SQ

`scripts/shifter/bench_engine_opts.py` recreated the container for each config,
ran Italian/code/thinking decode, an 8.3k-token long prefill, deterministic
quality checks, then restored `.env` production config (healthy, `ENGINE_KV_Q8=0`).

| Config | Startup s | GTT used MiB after | MemAvailable MiB after | it-decode tok/s | code-decode tok/s | thinking tok/s | long prefill tok/s |
|---|---:|---:|---:|---:|---:|---:|---:|
| KV FP16 baseline | 31.1 | 24635 | 24699 | 27.56 | 45.69 | 36.06 | 763.0 |
| `ENGINE_KV_Q8=1` | 19.7 | **22801** | **26605** | 29.10 | 46.57 | 33.61 | 758.5 |
| `ENGINE_DENSE_SQ=4` | 19.3 | 24644 | 25746 | 26.38 | 44.06 | 34.99 | 745.4 |
| `ENGINE_DENSE_SQ=5` | 18.3 | 24639 | 25967 | 26.71 | 43.68 | 35.06 | 757.5 |

Server log confirms KV Q8: `kv cache: Q8 rows (272 B per head per position
instead of 512)`, `resident 24.08 GiB` vs `25.05 GiB`, `kv 1452.0 MiB` vs
`2442.0 MiB (98304 pos)` (~-1.0 GiB resident, ~-0.4 GiB KV at startup; GTT
after sequence -1834 MiB). Deterministic answers were identical across all
configs (`17*23 → 391`, `Dante Alighieri`). Performance difference on these
short tests is within run-to-run noise; long-context quality of Q8 KV is not
covered here. Recommendation: keep `SHIFTER_KV_Q8=0` default for maximum
precision; enable `=1` when extra KV/GTT headroom is needed (e.g. more session
slots or capacity).

`ENGINE_DENSE_SQ=4/5` is confirmed to be a **silent no-op on SHI4** (no
`DENSE_SQ` log line, same `resident 25.05 GiB` / `kv 2442 MiB`, no measurable
speedup; upstream applies it only in the EXL3/GGUF loaders). Do not enable it
for this checkpoint.

Reproduce:

```bash
python3 scripts/shifter/bench_engine_opts.py --tag engine-opts-1 \
  --output /tmp/shifter-engine-opts.md --json-output /tmp/shifter-engine-opts.json
```

## Vision (mmproj)

Enabled with the local BF16 projector from ISTA-DASLab (no extra download):

```text
SHIFTER_MMPROJ=/models/models--ISTA-DASLab--Qwen4-35B-A3B-GSQ-RCO-GGUF/snapshots/5ad37d0645bfce69cab202c1077fad1243e25bed/mmproj-Qwen4-35B-A3B-BF16.gguf
```

The engine loader supports F32/F16/BF16 mmproj tensors; startup log:

```text
vision: loaded mmproj-Qwen4-35B-A3B-BF16.gguf (27L hidden=1152 heads=16 merge=2 out=2048, 888.9 MB VRAM)
qwen4: 40 layers (30 GDN + 10 QSA + MTP), resident 25.87 GiB, state 63.1 MiB, kv 2442.0 MiB (98304 pos)
```

Vision adds ~0.82 GiB resident (888.9 MB VRAM) and ~130 prompt tokens for a
128×128 solid image (resized to 256×256, 64 image tokens, encode 50–88 ms).
After a recreate the container was healthy; GTT used ~25.8 GiB / 40 GiB,
`MemAvailable` ~20.9 GiB.

End-to-end checks (greedy, reasoning off):

| Image | API answer | OpenCode answer |
|---|---|---|
| 128×128 red | `Rosso` | - |
| 128×128 blue | `Blu` | - |
| 128×128 green | - | `Verde` (`--file`, exit 0) |

OpenCode `shifter/qwen4-35b-a3b-shi4` now declares
`capabilities.input: ["text", "image"]` so image attachments are sent to the
multimodal endpoint.
