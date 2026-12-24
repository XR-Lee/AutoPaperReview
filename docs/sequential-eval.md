# Small-sample sequential evaluation

This page describes the research protocol added on `pre-release`. It does not change the locked `forecast-k1` rank, `scripts/rank_eval.py` default confirmation, or `benchmarks/promotion/paired_bootstrap.py`. Pair files, caches, and reports stay in a gitignored directory. Stdout prints status and aggregate metrics only.

## Forecast readout

The shipped rank remains `forecast-k1`: the first forecast sample, stored as `rank_score`. A research comparison may ask for a longer prefix:

```bash
PYTHONPATH=src python3 scripts/rank_eval.py \
  --cache workdir/research-cache \
  --output workdir/research-cache/rank-k2.json \
  --fixed-set none \
  --readout forecast-k2
```

`--readout forecast-k3` reads the mean of the first three samples. A formal locked confirmation refuses any readout other than `forecast-k1`.

## Task A: drift watch

A routine check draws 24 papers, 6 in each of the four mean-rating tiers. Groups rotate. A later look is nested: 48 keeps the first 24, and 96 keeps the first 48.

Each paper contributes `d_i = s_new(i) - s_ref(i)` against a cached baseline. `msd_ref` is the mean squared difference from an A/A retest of that baseline.

The watch alarms when any of these holds:

- a pipeline or parse failure
- a mean shift `|t| > t_{0.995, n-1}` (`2.81` at `n=24`)
- variance inflation `mean(d^2) / msd_ref > chi2_{0.99, n} / n` (`1.79` at `n=24`, about `1.53` at `n=48`)

Status is `OK`, `ALARM_ESCALATE_48`, `ALARM_ESCALATE_96`, or `REBUILD_BASELINE`.

```bash
PYTHONPATH=src python3 scripts/rank_eval.py \
  --protocol sequential \
  --task drift \
  --pairs workdir/sequential/pairs.json \
  --output workdir/sequential/drift.json \
  --n 24
```

## Task B: group-sequential screening

Looks are `24 → 48 → 96 → 192`. An optional fifth look adds `400`. The nested order is seeded by `candidate_id`, so two candidates do not share the same first 24 papers.

The standard error is the stratified leave-one-out jackknife

```text
SE^2 = sum_h ((n_h - 1) / n_h) * sum_{i in h} (delta_{-i} - mean_h)^2
```

A raw small-n bootstrap is not used at these look sizes.

| Looks | WIN_Z (O'Brien-Fleming) | KILL_Z (Pocock) |
| --- | --- | --- |
| 24, 48, 96, 192 | 6.23, 4.33, 2.96, 1.97 | 2.07, 1.99, 1.77, 1.56 |
| 24, 48, 96, 192, 400 | inf, 6.36, 4.43, 3.03, 1.97 | 2.33, 2.26, 2.03, 1.79, 1.55 |

Default target gains are Spearman `0.06`, AUC `0.05`, and MAE `0.06`. Gain is directional: higher is better, and MAE gain is baseline minus candidate. A guardrail with `z <= -WIN_Z` at that look is `HARM`. Other verdicts are `WIN`, `KILL`, `CONTINUE`, and `INCONCLUSIVE`.

```bash
PYTHONPATH=src python3 scripts/rank_eval.py \
  --protocol sequential \
  --task screen \
  --pairs workdir/sequential/pairs.json \
  --candidate-id candidate-a \
  --metric spearman \
  --output workdir/sequential/screen.json \
  --n 24
```

## Input integrity

`same_input_comparison` still decides a same-input claim from the visible manuscript body. When both sides stored `request_sha256`, a digest mismatch is reported as a packet-shell mismatch. A cache that never stored the digest is unchanged.

## Experimental data report

`scripts/exp_report.py` reads `prereg.json`, `metrics.json`, `paired.json`, `cost.json`, and `integrity.json` and writes `EXP-NNN.md`. Section 0 separates the engineering gate (`PASS` / `FAIL` / `BLOCKED`) from the scientific verdict (`WIN` / `INCONCLUSIVE` / `LOSS`). Section 9 scans the Markdown and fails if a paper id, title, or per-paper score appears.

```bash
PYTHONPATH=src python3 scripts/exp_report.py \
  --input-dir workdir/experiments/EXP-001 \
  --output workdir/experiments/EXP-001/EXP-001.md
```
