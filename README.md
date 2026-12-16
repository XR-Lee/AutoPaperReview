English | [Simplified Chinese](README.zh-CN.md)

# AutoPaperReview

For research ideas before experiments, use the [Auto Proposal Review harness](docs/proposal-review.md). It can review a standalone proposal or every candidate in an AutoPaperDraft contribution file. The proposal harness is Linux-only (`fcntl` and `renameat2`).

AutoPaperReview (APR) is a local pipeline that reviews a manuscript. It has two uses, and each one is a separate run:

- **[Review report](#track-a)** is the default. After `init`, a normal `run` writes a seven-dimension review with an evidence ledger, a contributions audit, and a fatal-flaw check. The outputs are a Markdown report, `review_report.pdf` when reportlab is installed, and an annotated manuscript PDF.
- **[Venue score and benchmark](#track-b)** is optional and off by default. A `holistic` forecast plus a `rate` stage with `apr-fusion-v1` produces the `forecast-k1` rank. The release numbers are the 2026-11-25 Gate 1 and Gate 2 results. The 15-paper table is an earlier comparison.

![Left: a synthetic annotated page from the review report. Right: holdout rank cards from the earlier 15-paper glance. The page is an invented tracking note, not a real submission. Those cards read Opus 5.5 Spearman 0.851 and Grok 4.7 Spearman 0.761. The release numbers are the 2026-11-25 gates.](docs/assets/hero.png)

The right half comes from the optional benchmark track. The cards are the earlier 15-paper glance, not the release number.

Version `0.1.11`, alpha. Python 3.10–3.13. MIT license. APR doesn't replace a human reviewer.

<a id="track-a"></a>

## Review report

This is the default use, and it doesn't compute a venue score. For the forecast and the holdout numbers, see [Venue score and benchmark](#track-b).

### What you get

| Piece | What it is |
| --- | --- |
| Contributions and ledger | The claims the manuscript makes, the evidence it offers, and what's still missing. |
| Seven dimension scores | Originality, importance, claims supported, experimental soundness, writing, community value, and prior-work context. The bands are 2/4/6/8/10. |
| Fatal-flaw check | APR keeps a label such as leakage or an unfair baseline only when the excerpt is in the paper **and** a second call, `fatal-verify`, agrees that the excerpt states that class. The `missing_closest_neighbor` label comes from related-work search, not from that call. |
| Review report | `review_report.md`, next to `review.toml`. With reportlab installed, the same stage also writes `review_report.pdf`. |
| Bilingual option | Set `bilingual = true` on `execute_review` and on `report` to write `en` and `zh-Hans` in one file. Export fails if a pair is missing. A failed `zh-Hans` pass keeps the English review and retries translation on the next run. |
| Annotated original PDF | The annotator highlights each cited evidence item, tags it in the margin (`E1`, `E2`, …), and adds a PDF comment from `APR reviewer`. |
| Related work, if you add the stage | Keyword and metadata search (arXiv, OpenAlex, Semantic Scholar). The search doesn't send manuscript prose. |

The default judgments are `contributions`, `ledger`, `dimensions`, and `fatal`. `init` uses `DeterministicManuscriptAdapter`, so the first local run needs no API key and no `holistic` judgment.

### Synthetic preview

The figure and the excerpt come from the invented tracking note in `examples/synthetic/`. The note isn't a submission, and it isn't one of the holdout papers. The run uses `FixtureReviewAdapter`: the sentences are that fixture's review, rendered by the real report stage. The example doesn't run `rate` or compute `forecast-k1`. The report states that it assigns no overall 0–10 score. The ICLR "reject" line in the fixture is a written venue conclusion stored on the package.

![Annotated synthetic page. The methods sentence is highlighted and tagged E1, and a comment pop-up names Weakness 1 (critical).](docs/assets/annotated-preview.png)

The highlight marks evidence `E1`. From the package, the annotator writes this PDF comment:

> **E1** · Weakness 1 (critical)
>
> A first-time reader can easily read 'image-level split' as a normal train/test split. It is not.
>
> Highlighted on page 1.

The same id also appears in the second issue, the question, the seven dimension scores, and the fixture's ICLR reject and TMLR major-revision notes. The margin tag points into the evidence index, and the comment says which point the evidence supports.

The report cites the same id for the required revision. The generated file repeats each section in `zh-Hans`, and [the Chinese page](README.zh-CN.md) shows that wording. The following abbreviated English excerpt comes from `review_report.md` after `autopaperreview run examples/synthetic/review.toml`:

```markdown
## Weaknesses

- The evaluation does not establish sequence independence, so the deployment claim is unsupported. [E1]

## Dimension Scores

- claims_supported — 2.0/10 [E1]
  The deployment claim is not supported by the reported split or uncertainty.
- experimental_soundness — 2.0/10 [E1]
  Image-level split of eight temporally related images is not an independent test.

### I001  (critical, blocking)

> Eight temporally related images from one specimen were randomly divided at image level.

Why this matters: the eight images are temporally related and come from one specimen,
so the test images are near-duplicates of the training images. The generalization
and deployment claims do not follow.

Required action: Use specimen- or sequence-level holdout and report results on a
genuinely independent test set.
```

<a id="comparison"></a>

### What a score does not give you

A Spearman value doesn't tell an author what to revise. On the benchmark holdout, APR isn't more accurate than OpenJudge on every metric. The following table shows what the APR package adds, and what three other codebases document differently:

| | APR | OpenJudge paper review | ProReviewer | Sakana reviewer |
| --- | --- | --- | --- | --- |
| Evidence-grounded quote | Quote, evidence id, and a required action. If a major issue has no quote, the export gate can fail the export. | Review prose. The public pipeline doesn't store a quote-to-span contract. | Review log of claims, questions, and notes. The project page links log lines back to the paper. | Free-text strengths and weaknesses from extracted PDF text. |
| Numbered PDF markers and comment pop-ups | Yes. Margin tag `E#`, highlight, and a PDF comment authored by `APR reviewer`. | Not in the public paper-review pipeline. | Not in the public repository. The demo traces log entries, not PDF pop-ups. | Not in `perform_review`. |
| Second check before a fatal label | Yes. `fatal-verify` must agree that the excerpt states the class. `missing_closest_neighbor` comes from related-work search, not from that call. | The criticality grader reclassifies correctness findings, including false positives. The contract differs. | Not described as a second excerpt check. | Not described. |
| Rank from a probability over official ratings | Yes. One call, three seats, probabilities on 1/3/5/6/8/10, rank = mean expected rating. | Integer score 1–6. | Not described. | Ensemble of integer overall scores in the published reviewer. Not a probability vector. |
| Venue scale | ICLR bins from the 1–6 decision. Format profiles `iclr2027` and `aaai2027` (page limit, anonymity). AAAI is format only. | Optional venue **name** on a discipline rubric. The published score is 1–6, not the ICLR bin set. | Not a pinned ICLR/AAAI format profile. | The published prompt follows a NeurIPS-style form (soundness, presentation, contribution, overall, confidence). |
| Bilingual export | `en` and `zh-Hans` in one file. Export fails if a pair is missing. A failed `zh-Hans` pass keeps English and retries next run. | One language per run, `en` or `zh`. | Not described. | Not described. |
| Related work without sending the manuscript | Keyword and id/title/DOI lookups. Prose stays local. A provider that fails doesn't add a cap. | Bibliography check against CrossRef. The skill also names arXiv and DBLP. It sends reference metadata, not a five-family related-work search. | Not described. | Not described. |
| Confidentiality guard for a public repository | `scripts/check_confidentiality.py` rejects review workdirs, page images, and submission-id patterns. | Not part of that project. | Not part of that project. | Not part of that project. |

### Quickstart

1. Install the package. The `pdf` extra installs PyMuPDF and reportlab, which produce the annotated manuscript and `review_report.pdf`. The `visual` extra installs page rendering for the format check. Without these extras, you still get the Markdown and JSON outputs.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[pdf,visual]"
```

2. Create a project. `init` writes a deterministic adapter, prompt files, and `review.toml`. Keep real manuscripts in a gitignored directory such as `reviews/`, `workdir/`, `papers/`, or `uploads/`.

```bash
autopaperreview init reviews/my-paper --project-id my-paper --title "My paper review"
```

   To start from a PDF, add `--pdf paper.pdf`. `init` writes the text in reading order to `manuscript.txt`, with a `[Page N]` line at each page break, and copies the PDF as `manuscript.pdf`. Running headers, page numbers, and the margin line numbers of a review copy are removed. To review the main paper alone, see [Main-PDF review](#main-pdf).

3. Replace `reviews/my-paper/manuscript.txt` with your manuscript. To call a model, edit the `execute_review` stage as in the following example. `OpenAICompatibleAdapter` calls an OpenAI-compatible chat API. The Pipeline section shows how the stages connect.

   - The key stays in the environment, in `APR_MODEL_API_KEY` by default. APR doesn't write it into the TOML, the request log, or the stage signature.
   - The `deny` network policy still allows a loopback server. A remote host needs `allow_remote = true`, `requires_network = true`, and `network_policy = "allow"`. The run manifest then records that the manuscript left the machine.
   - `base_url` is the API root (`…/v1`), not a URL with the key in its query string.
   - The model timeout defaults to 7200 seconds.

```toml
[project]
network_policy = "allow"

[[stages]]
id = "review"
type = "execute_review"
depends_on = ["prompt_packets", "ledger"]
[stages.params]
adapter = "autopaperreview.model_exec:OpenAICompatibleAdapter"
base_url = "https://api.example.com/v1"
model = "your-model-id"
api_key_env = "APR_MODEL_API_KEY"
allow_remote = true
requires_network = true
bilingual = true
judgments = ["contributions", "ledger", "dimensions", "fatal"]

[[stages]]
id = "report"
type = "report"
depends_on = ["consensus"]
[stages.params]
bilingual = true
```

Leave `holistic` and `rate` out of this file unless you want the [venue score](#track-b). `cheap = true` is a rank-only shortcut: it skips the contributions, ledger, dimension, and fatal-flaw judgments.

   To run the same judgments through a local CLI, such as Claude Code or Codex CLI, set `command` in place of `base_url`. `model` is the label recorded for the run.

   - Each call runs the command once, in an empty temporary directory, without credential variables or `APR_*` variables. The prompt goes on stdin. `{system_file}` in the command becomes a file that holds the system prompt, and `{model}` becomes `model`.
   - stdout is the reply. A Claude Code `--output-format json` envelope is unwrapped, and one JSON object is recovered from the text, a `json` fence, or the last balanced object. A schema retry sends the earlier reply and the error as one prompt.
   - APR cannot see where the CLI sends the manuscript. The stage needs `allow_remote = true` and `network_policy = "allow"`, and the run manifest records that the manuscript left the machine.
   - The command sends text only, so `visual_inspect` still needs an HTTP endpoint. A rerun reuses a finished judgment only when the command line is unchanged; changing a flag such as `--effort` calls the model again.
   - A command transport replaces figure-inspection instructions in the user message it sends, and the run records `modality` `text`. The stored prompt packet, an HTTP chat transport, and `visual_inspect` keep the page-inspection wording. `python3 scripts/modality_rank_compare.py --prompt-digest` prints the two user-message digests and does not call a model.

```toml
[stages.params]
adapter = "autopaperreview.model_exec:OpenAICompatibleAdapter"
command = ["claude", "-p", "--model", "{model}", "--effort", "high", "--tools", "", "--safe-mode", "--no-session-persistence", "--output-format", "json", "--system-prompt-file", "{system_file}"]
model = "claude-opus-5-5"
allow_remote = true
requires_network = true
timeout_seconds = 3600
```

4. Optional: add a format check or related-work search. `init` doesn't add these stages. For the format check, set `profile` to `iclr2027` or `aaai2027`.

```toml
[[stages]]
id = "pages"
type = "render_pages"
depends_on = ["ingest"]
[stages.params]
profile = "iclr2027"

[[stages]]
id = "format"
type = "format_check"
depends_on = ["pages"]
[stages.params]
profile = "iclr2027"
```

For related-work search, add the `search` stage. Search runs only if the TOML includes it. When it's present, `novelty` and `rate` must depend on it. Live search needs `network_policy` set to `metadata_only` or `allow`. If every provider fails, the status is `degraded` and the score doesn't drop. `venue` takes the same values as `profile` and loads that venue's deadline file. It doesn't change the rating scale in the review text.

```toml
[[stages]]
id = "search"
type = "related_work_search"
depends_on = ["ingest"]
[stages.params]
venue = "aaai2027"
mode = "live"
requires_network = true
```

5. Run the pipeline. A second run reuses each stage whose signature still matches.

```bash
autopaperreview validate reviews/my-paper/review.toml
autopaperreview run reviews/my-paper/review.toml
```

The synthetic example runs without an API key:

```bash
PYTHONPATH=src python3 -m autopaperreview validate examples/synthetic/review.toml
PYTHONPATH=src python3 -m autopaperreview run examples/synthetic/review.toml
```

6. Annotate the PDF. When `report` runs with PyMuPDF installed and `manuscript.pdf` next to the text, that stage already writes `annotated_manuscript.pdf`. To annotate later without another model call, run:

```bash
autopaperreview annotate reviews/my-paper/review.toml --pdf path/to/manuscript.pdf
```

To color highlights by the Strengths, Weaknesses, and Questions in the Markdown, and not only by the claims on the package, pass `--review`. By default, `annotate` writes `<run>/annotated_manuscript.pdf`.

<a id="main-pdf"></a>

### Main-PDF review

A conference reviewer reads the main paper: the body and the reference list. `--main-only` builds a project that reads that and nothing else.

```bash
autopaperreview init reviews/my-paper --project-id my-paper --pdf paper.pdf --main-only
```

- The main paper ends where the appendix or supplementary material begins. APR takes that page from the PDF outline: an entry titled Appendix or Supplementary Material, or the first top-level entry after the reference list. Without one, it looks for an appendix heading after the reference list. `--main-pages 1-10` sets the range instead and implies `--main-only`.
- `manuscript.pdf` holds only the main pages, so figure checks and the annotated PDF cover the pages the text covers. When the appendix starts partway down a page, that page stays in the PDF and its text is cut at the heading.
- The project has one closed-book route, `M0`. It has no `artifacts/` directory, no integrity stage, no supplement, and no related-work search. The `ledger` and `agenda` stages read the same manuscript text.
- `source_pdf.json` records the pages kept, how the end was found, and the extractor. When no appendix is found, every page is kept and `detection` is `none`.

The MCP tool `init_project` takes the same options: `pdf_path`, `main_only`, and `main_pages`. Given `pdf_path` without `manuscript_path`, it extracts the text from the PDF.

### Where the files land

| Path | Contents |
| --- | --- |
| `review_report.md` | Next to `review.toml`, with a second copy under `<run>/stages/report/`. Evidence ids link to the evidence index. |
| `review_report.pdf` | The same report, in both places, whenever reportlab is installed. No flag skips it. |
| `annotated_manuscript.pdf` | Next to `review.toml` when the report stage finds a sibling PDF. `annotate` writes the run-directory copy unless you pass `--output`. A quote that isn't in the PDF becomes a page-level note and stays in the index. |
| `<run>/run_manifest.json` | Stage status, signatures, and whether the manuscript left the machine. |
| `<run>/stages/<id>/` | Package JSON and prompt packets. A model stage also stores the raw request and response bytes with their SHA-256. |

`<run>` is `<run_root>/<run_id>`, and `init` sets `run_root` to `.runs`. A later `run` reuses any stage whose signature and output hashes still match. If you change the export gate, APR reruns the report and keeps the ingest, search, and judgment results. Don't commit `review_report.md`, `review_report.pdf`, or `annotated_manuscript.pdf`.

### Pipeline

```mermaid
flowchart TD
  src["Manuscript text, optional sibling PDF"] --> ingest
  ingest --> ledger --> agenda
  ingest --> packets["Prompt packets"]
  packets --> review["execute_review"]
  review --> evidence["Contributions, ledger, 7 dimensions"]
  review --> fatal["Fatal class, then fatal-verify"]
  evidence --> consensus
  fatal --> consensus
  consensus --> report["Report Markdown and review_report.pdf"]
  src --> report
  report --> pdf["Annotated PDF, E# tag and comment"]
```

The synthetic example stops at a fixture `execute_review` and a bilingual report. It has no `rate` stage and calls no model.

### Commands

```text
autopaperreview init            Create a local project from text or a PDF (deterministic or agent adapter)
autopaperreview validate        Check TOML, the DAG, and local paths
autopaperreview run             Run or resume; exit 3 while a stage awaits a drop
autopaperreview status          Run state, awaiting drops, and outputs as JSON
autopaperreview submit          Check an agent drop, then write it
autopaperreview mcp             Serve the review tools to an MCP client over stdio
autopaperreview inspect         Print a run manifest
autopaperreview annotate        Highlights, margin tags, and comments
autopaperreview doctor          Optional extras and adapters
```

<a id="agent-mcp"></a>

### Agent harness and MCP

An author agent can find `review.revision_feedback` in the outputs of `status` or MCP `report`. Check `manuscript_sha256`, then read the quote, evidence, requested action and completion check in each task. Each listed contribution has its own status. Dispatch edits for `revision_requested`, preserve a claim marked `no_revision_requested`, and send `needs_review` for further assessment. Rerun APR on the edited manuscript. See the [feedback evaluation](benchmarks/agent_feedback/README.md).

A coding agent such as Claude Code or Codex CLI can act as the reviewer. APR writes the prompt packets, the agent reads them and writes a judgment drop, and APR checks the drop before the report runs. APR needs no API key in this mode. The agent's model reads the manuscript, so the manuscript goes wherever that model runs. APR can't see that egress, and `manuscript_left_machine` stays false.

Create an agent project. Its `execute_review` stage uses `AgentJudgmentAdapter` with `fixture_path = "judgment.json"` and `verify_excerpts = true`.

```bash
autopaperreview init reviews/my-paper --project-id my-paper --adapter agent
```

Register the MCP server. Every path a tool receives must resolve inside a `--root` directory. The default root is the server's working directory.

```bash
claude mcp add autopaperreview -- autopaperreview mcp --root /abs/path/to/reviews
```

For Codex CLI, add this to `~/.codex/config.toml`:

```toml
[mcp_servers.autopaperreview]
command = "autopaperreview"
args = ["mcp", "--root", "/abs/path/to/reviews"]
```

Then ask the agent to review the manuscript. The tools are `init_project`, `validate`, `run`, `status`, `read_input`, `drop_template`, `submit_drop`, and `report`.

| Step | What happens |
| --- | --- |
| `run` | Stages run until `execute_review` finds no drop. That stage becomes `awaiting_input`, the stages after it become `pending`, and stages that don't depend on it still run. The call sends one progress notification per stage. |
| `status`, `drop_template` | The packets to read, the drop path, and the `packet_sha256` digests to echo. The template lists the seven dimensions and the `sar_bands_v1` clauses, with no default clause. |
| `read_input` | A packet or a page render. Text comes back in pages of `max_chars`, so a long manuscript fits the client's output limit. |
| `submit_drop` | The stage's own checks: digests, schema, all seven dimensions, and quotes that resolve in the manuscript. A rejected drop isn't written. |
| `run`, `report` | The review stage reads the drop, then consensus and report run. `report` returns `review_report.md`. |

The same loop works from a shell. `run` exits with code 3 while a stage awaits a drop, `status` prints JSON, and `submit` checks a drop file before it writes the drop:

```bash
autopaperreview run reviews/my-paper/review.toml       # awaiting_input
autopaperreview status reviews/my-paper/review.toml --detail
autopaperreview submit reviews/my-paper/review.toml my-drop.json
autopaperreview run reviews/my-paper/review.toml       # success
```

`visual_inspect` with `AgentFindingsInspector` and `related_work_search` with `mode = "agent"` wait the same way when their `findings_path` is declared and the file is missing. A run holds a lock on its run directory, so a second `run` of the same project returns `busy` and leaves the manifest alone. A tool call can't cancel a stage that is already running. Every packet repeats the manuscript text, so read the manuscript once and then only the route instructions of the other packets.

<a id="known-gaps"></a>

### Known gaps

None of the following has a configuration option, and this README doesn't add one.

- You can't switch off `review_report.pdf`. Whenever reportlab is installed, the report stage writes that PDF next to `review.toml` and under the report stage directory. Without reportlab, the stage still writes the Markdown and JSON and skips the PDF.
- There's no venue-specific official review form. `review_report.pdf` is a PDF rendering of this project's own Markdown report. It isn't an ICLR form or an AAAI form.
- `profile` on `render_pages` and `format_check`, and `venue` on `related_work_search`, accept `iclr2027` or `aaai2027`. These names select only format, anonymity, and deadline checks. They don't change the seven dimension bands, and they don't select a score formula. AAAI here isn't a second rating scale. `decision_bin` uses the ICLR bins in [Venue score and benchmark](#track-b) as its rating scale.

<a id="track-b"></a>

## Venue score and benchmark

This track is optional and off by default. It's separate from the review report: the seven dimension bands and the fatal-flaw pass **do not move** `forecast-k1`. To turn it on, add a `holistic` judgment in mode `forecast` and a `rate` stage with `coefficient_set = "apr-fusion-v1"`:

```toml
judgments = ["contributions", "ledger", "dimensions", "fatal", "holistic"]
holistic_mode = "forecast"
holistic_samples = 1

[[stages]]
id = "rate"
type = "rate"
depends_on = ["consensus"]
[stages.params]
coefficient_set = "apr-fusion-v1"
```

Put the first three keys in the `execute_review` stage's `[stages.params]`.

With `cheap = true`, the run keeps the holistic call and skips contributions, ledger, dimensions, and fatal. That rank-only run is what the holdout table measures.

### Results at a glance

![Holdout Spearman and AUC by system, including GPT-6 Astra. Error bars are 95% bootstrap intervals. APR Opus AUC is a bar at 1.000.](docs/assets/holdout-glance.png)

APR's bars use the rank-only `forecast-k1`. Error bars are 95% paper-level bootstrap intervals (4000 resamples, seed `20261021`). The chart still draws the APR Opus AUC bar. Its interval is degenerate, [1.000, 1.000], because the score separates accept from reject perfectly on the 14 finished papers. APR Opus has n=14 and the other rows have n=15. The intervals are wide. GPT-6 Astra is the third model on the chart, with n=15 for APR and for OpenJudge. This chart is the earlier 15-paper comparison in [What the benchmark measured](#benchmark-scope). The release numbers are [Published ranks, 2026-11-25](#published-ranks). For how the pipelines differ and where the score moved, see [Method and ablation](#method).

<a id="published-ranks"></a>

### Published ranks, 2026-11-25

These are the release numbers for a finished manuscript. They use locked `forecast-k1`: one sample, three seats, rank = clamped mean expected rating. The candidate is this release's code with `--grounded-weaknesses`. The comparison arm is the previous main without that flag. Differences are candidate minus that arm. Intervals are a paired stratified bootstrap: 4000 resamples, seed `20261029`, percentiles 0.025 and 0.975. The gate reports do not publish a separate interval around each absolute Spearman. An interval that contains zero is not a change under the promotion rule. Rank MAE is better when its interval lies entirely below zero. Neither report names a paper, a title, or a per-paper score. Venue-bin tables and the protocol are in [docs/metrics.md](docs/metrics.md).

These tables are tag `0.1.11` dated 2026-11-25. They are not a measurement of current `pre-release`, and they are not a measurement of `main` after that tag. Promotion [#93](https://github.com/XR-Lee/AutoPaperReview/pull/93) on 2026-12-03 skipped Gate 2.

**Gate 1, locked dev set, n=192.** Model grok-4.7, reasoning effort xhigh, 2026-11-25. Four tiers of 48. Parse failures 0. Pipeline failures 0. Status PASS. Report: [benchmarks/promotion/reports/2026-11-25-gate1-grok192-candidate-vs-main.md](benchmarks/promotion/reports/2026-11-25-gate1-grok192-candidate-vs-main.md).

| Metric | This release | Previous main | Difference | 95% interval |
| --- | ---: | ---: | ---: | --- |
| Spearman | 0.6467 | 0.6002 | +0.0466 | [−0.0082, 0.1029] |
| Kendall tau-b | 0.4720 | 0.4367 | +0.0352 | [−0.0112, 0.0821] |
| Accept/reject AUC | 0.8446 | 0.8494 | −0.0048 | [−0.0410, 0.0302] |
| MAE | 1.1247 | 1.1987 | −0.0740 | [−0.1271, −0.0187] |

Bias (rank minus the mean official rating) is −0.2656 on this release and −0.3306 on the previous main. Rank MAE is better. The other three rank intervals contain zero. The AUC point estimate is slightly lower. Seats whose last-weakness quote resolves: 490/576 = 0.8507, paired difference +0.8507 [0.8160, 0.8854]. The previous main did not ask for a quote.

**Gate 2, private holdout, n=24.** Model claude-opus-5-5, reasoning effort xhigh, 2026-11-25. Six papers in each of the same four tiers. Scored once. The holdout was not used to change a prompt or a score. Parse failures after the one allowed retry: 0. Pipeline failures: 0. Status PASS. Report: [benchmarks/promotion/reports/2026-11-25-gate2-opus-holdout-candidate-vs-main.md](benchmarks/promotion/reports/2026-11-25-gate2-opus-holdout-candidate-vs-main.md).

| Metric | This release | Previous main | Difference | 95% interval |
| --- | ---: | ---: | ---: | --- |
| Spearman | 0.6168 | 0.6282 | −0.0114 | [−0.1021, 0.0680] |
| Kendall tau-b | 0.4371 | 0.4871 | −0.0499 | [−0.1485, 0.0449] |
| Accept/reject AUC | 1.0000 | 1.0000 | +0.0000 | [0.0000, 0.0000] |
| MAE | 1.1033 | 1.1112 | −0.0079 | [−0.0933, 0.0720] |

Bias is −0.7422 on this release and −0.7737 on the previous main. Every primary rank interval contains zero. AUC is 1.0000 on both arms. n=24, with 8 accepts and 16 rejects, so that value is a small-sample result. Seats whose last-weakness quote resolves: 62/72 = 0.8611, paired difference +0.8611 [0.7778, 0.9444].

### How the forecast becomes a rank

![Three invented probability rows and their mean expected rating, 5.49. Not a holdout paper.](docs/assets/forecast-panel.png)

One `holistic` call reads the full manuscript packet. The defaults are mode `forecast`, K = 1, and temperature 0.7. On the longest papers, APR caps the source text at 240,000 characters. The call answers as the three seats defined in `anchors.FORECAST_SEATS`:

- **Specialist**: closest prior work, baselines, and whether that area would treat the gain as real.
- **Generalist**: a strong reader from a nearby area, who checks whether the paper is clear, whether the claims follow, and whether the problem matters outside its niche.
- **Senior**: whether the area would build on the result.

Each seat writes a one-sentence summary, up to two strengths and two weaknesses, the official rating it would most likely submit, six probabilities, and a confidence from 1 to 5. The call also writes `predicted_mean` (the chair mean) and a 1–6 decision. Neither of these is the rank. The seat confidence also isn't the confidence printed on the review form. That field is a parameter of the `rate` stage, not a model output.

```text
expected rating = p1·1 + p3·3 + p5·5 + p6·6 + p8·8 + p10·10
rank            = mean of the three expected ratings, clamped to 1–10
bin             = decision 1,2,3,4,5,6  →  ICLR 1,3,5,6,8,10
```

APR normalizes probabilities that don't sum to one before it counts them. It counts an official rating outside {1, 3, 5, 6, 8, 10} as `off_scale` and keeps it. To make the arithmetic visible, the figure uses invented weights run through `expected_rating` and `forecast_mean` (rank 5.4933).

The venue rating in the report is `decision_bin` of that 1–6 decision, not the rank snapped down. Here's an invented example that comes from neither a holdout paper nor the figure: rank 5.53 with decision 4 reports rating 6. Snapping that rank down reports 5 (`snap_down`). The rank and the rating can differ by one bin.

APR records a verified venue cap and doesn't apply it to this rank. The forecast call isn't checked against the manuscript, but the fatal-flaw call is. The older `apr-iclr-cap-v2` dimension formula produces a number that a verified flaw can lower. That number isn't the one in the holdout table.

<a id="benchmark-scope"></a>

### Earlier 15-paper public comparison

This section is not the release number. The release numbers are [Published ranks, 2026-11-25](#published-ranks). The cells below are the earlier public comparison with other systems. The repository still has no id list for that 15-paper table.

The holdout and tune-30 numbers measure the rank, not a full review.

They come from a rank-only run: `calibrate-eval` with `--cheap --holistic-mode forecast --holistic-samples 1 --related-work off --coefficient-set apr-fusion-v1`. That's one forecast call per paper. Contributions, the ledger, dimension scores, the fatal-flaw check, `fatal-verify`, and related-work search didn't run. The Spearman, Kendall, AUC, MAE, and bias values in the following table check only the continuous `forecast-k1` rank. They don't check the written review, the weaknesses, the dimension bands or sub-scores, the fatal labels, or the annotated PDF. The USD/paper figures in the cost table are also rank-only costs. A full review also writes the other outputs, and it costs considerably more.

Spearman and AUC in the table use the rank. The decision-bin rating was not evaluated on this holdout.

The holdout has **15 public OpenReview papers**. Spearman and Kendall compare the system score with the **mean official human rating**. AUC measures how well the score separates accepted from rejected papers. Intervals are a 95% paper-level percentile bootstrap: 4000 resamples, seed `20261021`, with the procedure in `src/autopaperreview/rank_metrics.py`.

APR's score in this table is the shipped rank, `forecast-k1`: the mean expected rating on 1–10. The table rounds values to three decimals. For full precision, see [`docs/assets/holdout15-aggregate.json`](docs/assets/holdout15-aggregate.json). Neither that file nor this README contains a paper id or title.

| System | Model, as recorded | n | Spearman | Kendall | AUC | MAE | Bias |
| --- | --- | --- | --- | --- | --- | --- | --- |
| APR | Opus 5.5 | 14 | 0.851 [0.425, 0.987] | — | 1.000 | 0.796 | −0.513 |
| APR | Grok 4.7 | 15 | 0.761 [0.389, 0.939] | — | 0.800 | 1.330 | −0.848 |
| APR | GPT-6 Astra | 15 | 0.706 [0.325, 0.902] | — | 0.780 [0.500, 1.000] | — | — |
| OpenJudge | Opus 5.5 | 15 | 0.883 [0.702, 0.950] | 0.756 [0.579, 0.882] | 0.890 [0.694, 1.000] | — | — |
| OpenJudge | Grok, run 1 | 15 | 0.712 [0.348, 0.892] | 0.593 [0.291, 0.799] | 0.700 [0.481, 0.900] | — | — |
| OpenJudge | Grok, run 2 | 15 | 0.700 [0.359, 0.889] | 0.575 [0.283, 0.794] | 0.740 [0.500, 0.932] | — | — |
| OpenJudge | Grok, mean of the two runs | 15 | 0.724 [0.374, 0.910] | 0.605 [0.312, 0.828] | 0.740 [0.500, 0.932] | — | — |
| OpenJudge | GPT-6 Astra | 15 | 0.515 [0.171, 0.786] | — | 0.640 [0.409, 0.900] | — | — |
| ProReviewer | not recorded | 15 | 0.327 [−0.162, 0.714] | 0.272 [−0.124, 0.607] | 0.560 [0.300, 0.833] | 1.711 | −1.078 |
| Sakana AI Scientist reviewer | not recorded | 15 | 0.372 [0.046, 0.670] | 0.302 [0.039, 0.570] | 0.540 [0.364, 0.750] | 2.244 | −2.211 |

![Bar chart of Spearman and accept/reject AUC on the holdout, including GPT-6 Astra, with 95% bootstrap intervals.](docs/assets/holdout-ranking.png)

Read the table as a small sample, not a leaderboard:

- **On Opus 5.5, OpenJudge ranks higher than APR** (Spearman 0.883 versus 0.851). APR's Opus AUC is 1.000 and OpenJudge's is 0.890. APR has **14** papers, not 15. The Spearman intervals overlap. On tune-30 that lead reverses. See [What the ablations show](#ablations).
- On Grok 4.7, APR is slightly ahead of both OpenJudge Grok runs: Spearman 0.761 versus 0.712 and 0.700, and AUC 0.800 versus 0.700 and 0.740. Those intervals overlap too.
- On GPT-6 Astra, both systems have n=15. APR leads OpenJudge on Spearman (0.706 versus 0.515) and on AUC (0.780 versus 0.640). The 95% intervals overlap on both metrics, so the lead is directional and not significant at this n. This OpenJudge row uses the same 1-call harness as the other OpenJudge rows, not the public default of 4 model calls, or 5 when correctness is above 1.
- ProReviewer and the Sakana reviewer are near chance on accept/reject (AUC 0.560 and 0.540), but their Spearman intervals still reach about 0.7.
- The aggregate has no APR Kendall and no OpenJudge MAE or bias. OpenJudge's published review score is an integer on 1–6. An MAE against a 1–10 human mean needs a mapping between the scales, and this repository doesn't have one.
- With both Opus and Grok, APR scores **below** the human mean (bias −0.51 on Opus, −0.85 on Grok 4.7). The aggregate has no Astra bias.
- Opus scored 14 of 15 papers. The run note says the missing paper timed out. The aggregate names the model Opus 5.5 and doesn't record the effort setting. The same note calls the run max effort.
- A dash means the aggregate has no such cell. No cell here comes from interpolation.

<a id="other-models"></a>

### Where the other models come from

This repository doesn't include OpenJudge, ProReviewer, or Sakana. The following descriptions come from their public docs, as checked when this README was written. The **holdout model** is whatever the aggregate records, and the aggregate records less detail than the upstream defaults specify.

- **OpenJudge** paper review ([agentscope-ai/OpenJudge](https://github.com/agentscope-ai/OpenJudge)) uses several graders: safety, correctness, a 1–6 scholarly score, a criticality pass that can mark a finding as a false positive, and BibTeX checks against CrossRef. The aggregate's OpenJudge rows are Opus 5.5, two Grok runs, and GPT-6 Astra. The file doesn't record the Grok version.
- **ProReviewer** ([UKPLab/arxiv2026-ProReviewer](https://github.com/UKPLab/arxiv2026-ProReviewer), arXiv:2606.13349) is a multi-step agent with a review log. The public checkpoint is a Qwen3-8B model, and the API path accepts other models. This holdout doesn't record which one ran. About 24 calls per paper means a multi-step loop, not a single score.
- **Sakana's AI Scientist reviewer** ([SakanaAI/AI-Scientist](https://github.com/SakanaAI/AI-Scientist) `perform_review`) returns NeurIPS-style scores, strengths, weaknesses, and accept/reject from extracted PDF text. The upstream README's default review model is `gpt-4o-2024-05-13`, with an ensemble. This holdout doesn't record the model or the ensemble settings.

### Cost and time

| System | Model calls | USD total | USD / paper | Minutes / paper |
| --- | --- | --- | --- | --- |
| APR Opus 5.5 | not in the aggregate | — | 0.66 | ~5.3, from the run note, not the aggregate |
| APR Grok 4.7 | not in the aggregate | — | 0.11 | ~2.9, from the run note, not the aggregate |
| APR GPT-6 Astra | not in the aggregate | — | — | not recorded |
| OpenJudge Opus 5.5 | 15 (1 / paper) | 6.16 | 0.41 | not recorded |
| OpenJudge Grok run 1 | 15 | 0.94 | 0.063 | not recorded |
| OpenJudge Grok run 2 | 15 | 0.97 | 0.065 | not recorded |
| OpenJudge GPT-6 Astra | 15 (1 / paper) | — | — | not recorded |
| ProReviewer | 364 (~24 / paper) | 12.77 | 0.85 | not recorded |
| Sakana reviewer | 137 (~9 / paper) | 12.88 | 0.86 | not recorded |

These dollar amounts cover the rank-only forecast calls behind the holdout table. A full review costs considerably more.

### Tuning split

The tuning split isn't a confirmation set. Its file has point estimates and no bootstrap intervals. Opus is missing one of the 30 papers, and the file doesn't say why.

| Split | Model | n | Spearman | AUC |
| --- | --- | --- | --- | --- |
| tune-30 | Opus 5.5 | 29 | 0.858 | 1.000 |
| tune-30 | Grok 4.7 | 30 | 0.656 | 0.857 |

`forecast-k1` stays the shipped rank. Don't replace it because a later number looks better on this split. For details, see [public calibration](docs/public-calibration.md).

<a id="method"></a>

### Method and ablation

The holdout charts show the shipped rank, `forecast-k1`, next to three other systems. Two things are easy to miss there: OpenJudge isn't the same kind of review, and the rank didn't rise through a series of similar steps.

#### APR and OpenJudge, per paper

APR has two different runs. The table measures one forecast call. The default `run` writes a review and doesn't move that number. OpenJudge's public default is a multi-grader pipeline, and this repository doesn't ship that code. The following description comes from OpenJudge `cookbooks/paper_review` at [commit c2fdc38](https://github.com/agentscope-ai/OpenJudge/blob/c2fdc38314cd971b03d4d9333cd2c9f24d85c27f/cookbooks/paper_review/pipeline.py), plus the call count in the cost table. For ProReviewer and Sakana, see [What a score does not give you](#comparison).

- **What the score is.** APR's benchmark reads `forecast-k1`: one call with three seats, each giving a probability over 1/3/5/6/8/10. The rank is the mean of the three expected ratings. The 1–6 decision from that same call is the bin on the review form, not the rank. OpenJudge's published recommendation is the review grader's integer 1–6 (`result.review.score`). Correctness is a separate 1–3 score, and it doesn't replace the 1–6.
- **How many model calls.** The APR number in the table comes from 1 forecast call (`--cheap`). OpenJudge's default `review_paper` makes 4 model calls: jailbreak, format, correctness, and review. It makes a 5th, criticality, only when the correctness score is above 1. A `.bib` file is optional. If you pass one, CrossRef checks it, and that check isn't another model call. The holdout cost table records OpenJudge as 1 call per paper, so that row isn't this default pipeline.
- **What gets checked against the paper.** APR keeps a dimension score only when the quoted excerpt is in the manuscript. It keeps a fatal class only when a second call, `fatal-verify`, agrees. OpenJudge can mark a correctness finding as a false positive, but its public pipeline doesn't require the review sentence to match a span in the PDF. That pipeline takes the PDF as input, and a TeX package is a separate entry point. It renders pages as images only if you set `use_vision_for_pdf`.
- **What you get back.** APR's default run writes the seven-dimension review and the evidence ledger. With PyMuPDF installed, it also writes `annotated_manuscript.pdf` with margin numbers (`E1`, `E2`) and pop-up comments. OpenJudge's `generate_report` writes Markdown that covers safety, correctness, the 1–6 review, and criticality. It doesn't write numbered comments onto the source PDF.

<a id="ablations"></a>

#### What the ablations show

The gaps are the useful part, so this section reports them in text instead of another grouped chart. Point estimates are in [`docs/assets/ablation-aggregate.json`](docs/assets/ablation-aggregate.json) and [`docs/assets/tune30-r14-r15-aggregate.json`](docs/assets/tune30-r14-r15-aggregate.json). Where an interval appears, it's a 95% paper-level bootstrap interval: 4000 resamples, seed `20261021`.

The step that moves the rank is replacing the weighted seven-dimension score and the decision bin with the averaged expected rating. Spearman on the Grok 4.7 holdout (n=15):

- Weighted seven-dimension score: 0.452 [−0.130, 0.870]
- r2 mean-k1: 0.667 [0.228, 0.895]
- Shipped forecast-k1: 0.761 [0.389, 0.939]

On the tune split (n=30), the score average beats the bin. The mean-k1 readout scores 0.601/0.780 (Spearman/AUC), and the bin scores 0.485/0.658. That's why the benchmark uses `rank_score`. The review form still prints the bin.

Later variants on that holdout stay within the noise. `panel-k2` scores 0.705 [0.313, 0.890], next to 0.761 [0.389, 0.939] for `forecast-k1`, and the intervals overlap. Holdout-15 was opened in rounds 2, 8, and 11, so it isn't one untouched holdout. n is 14 or 15.

OpenJudge's Opus lead on the holdout doesn't hold on tune-30. On the holdout, OpenJudge scores 0.883 against APR's 0.851. The tune-30 comparison uses the same scaffold and Opus 5.5 (n=29, because the safety classifier refused 1 paper). There, OpenJudge scores Spearman 0.635 [0.345, 0.830] and AUC 0.879 [0.748, 0.972]. The file records that OpenJudge effort as xhigh and doesn't record the APR effort for these draws. Three APR `forecast-k1` draws score 0.858, 0.837, and 0.815, each with AUC 1.000. Each draw leads by 0.18 to 0.22 Spearman and by about 0.12 AUC. On Grok 4.7 (n=30), the two are close: OpenJudge scores 0.629 [0.315, 0.836] with AUC 0.816 [0.662, 0.938], against APR draws of 0.656/0.857 and 0.582/0.761.

Two later ideas didn't help:

- **r14 dated-k1** asks the panel to review as of the manuscript's writing time, with no hindsight. Grok lands at 0.554/0.766, below the earlier Grok draws. Opus (n=29) lands at 0.827/0.985 and correlates 0.985 with the main forecast, inside the range of the Opus draws, 0.815 to 0.858. Dating the review didn't add a new ranking signal.
- **r15 duo-k1** averages that panel with a separate full-report referee, with equal weights. On Grok, the average is 0.493/0.775. The referee alone is 0.421/0.749, and the panel alone on that run is 0.619/0.801, so averaging in the referee lowered the score. The Opus duo run has no number because the referee calls timed out.

`forecast-k1` was preregistered before the holdout, not picked on it. On the Grok tune split, chair-k1 (0.684/0.866) is slightly higher than `forecast-k1` (0.656/0.857). On Opus, the other readouts range from 0.842 to 0.875.

### Reproduce the benchmark

Use public OpenReview data only. Put the cache in a gitignored directory such as `reviews/`. Don't commit the manifest, the cache, forum ids, titles, or a split-id file. This repository doesn't contain the id list for the 15-paper table, so a new listing doesn't reproduce those cells.

`calibrate-eval` has five subcommands: `list`, `fetch`, `prepare`, `run`, and `report`.

1. List one public venue group. `--listing` accepts `ICLR 2024 oral`, `ICLR 2024 spotlight`, `ICLR 2024 poster`, `ICLR 2024 rejected`, `ICLR 2025 oral`, `ICLR 2025 spotlight`, `ICLR 2025 poster`, and `ICLR 2025 rejected`. `--limit` defaults to 20. The command prints JSON with public forum ids and titles to stdout. Keep that JSON out of Git.

```bash
autopaperreview calibrate-eval list --listing "ICLR 2025 poster" --limit 20
```

2. Write the manifest yourself from that output. Each entry needs `forum_id` and `decision` (`accept` or `reject`). `listing` is optional. In the following example, `REPLACE_ME` is a placeholder, not a paper.

```json
{
  "papers": [
    {"forum_id": "REPLACE_ME", "decision": "accept", "listing": "ICLR 2025 poster"}
  ]
}
```

3. Fetch the public PDFs and the held-out official ratings, then build prompt packets. `--pdf-fallback` defaults to `arxiv`, and `--max-pages` defaults to 40.

```bash
autopaperreview calibrate-eval fetch --manifest reviews/public-eval/manifest.json --cache reviews/public-eval
autopaperreview calibrate-eval prepare --cache reviews/public-eval
```

4. Score with the locked rank-only flags. The bundled chat adapter requires `--mode adapter`. A remote endpoint also needs `--allow-remote`, `--requires-network`, and `--network-policy allow`. `--cheap` keeps the holistic call and skips contributions, ledger, dimensions, and fatal. With `--related-work off`, related-work search doesn't run. The default `--mode` is `agent`, which waits for a hand-written judgment file and doesn't call a model.

```bash
autopaperreview calibrate-eval run \
  --cache reviews/public-eval \
  --mode adapter \
  --adapter autopaperreview.model_exec:OpenAICompatibleAdapter \
  --base-url "https://api.example.com/v1" \
  --model "your-model-id" \
  --allow-remote \
  --requires-network \
  --network-policy allow \
  --cheap \
  --holistic-mode forecast \
  --holistic-samples 1 \
  --related-work off \
  --coefficient-set apr-fusion-v1
```

`calibrate-eval run` defaults to `--fixed-set none` and scores the cache you fetched. Add `--fixed-set iclr-dev --model-id "your-model-id" --effort xhigh` to score the locked 192-paper dev set (48 papers in each tier). Those two flags are required for that set, and the forecast-k1 flags in the command above have to match the manifest.

5. Build the two reports. They measure different things. `calibrate-eval report` scores the venue bin (`our_bin`, the decision bin) against the human mean, so its numbers don't match the holdout table. That table's Spearman and AUC use the continuous `forecast-k1` rank. `scripts/rank_eval.py --mode locked` reads `rank_score` and, by default, scores the locked fixed ICLR dev set in `benchmarks/fixed_eval/` (`--fixed-set iclr-dev`). That run requires `--model-id` and `--effort`. `--fixed-set none` scores the whole cache, which is how the earlier 15-paper table was computed. The release numbers are Gate 1 and Gate 2 in [docs/metrics.md](docs/metrics.md). `--resamples` defaults to 4000. The bootstrap seed is `20261021`, set inside `rank_metrics.py`, not a flag. The cache and `--output` must be gitignored paths such as `reviews/` or `workdir/`. The commands refuse a tracked path inside the checkout. A fixed-set run whose papers do not match the manifest digest exits 2. See [docs/fixed-eval.md](docs/fixed-eval.md).

```bash
autopaperreview calibrate-eval report \
  --cache reviews/public-eval \
  --output reviews/public-eval/bin-report.md
PYTHONPATH=src python3 scripts/rank_eval.py \
  --cache reviews/public-eval \
  --output reviews/public-eval/rank-metrics.json \
  --mode locked \
  --model-id "your-model-id" \
  --effort xhigh \
  --resamples 4000
```

Don't pass `--only-ids` with `--fixed-set iclr-dev`. `--ids` on `scripts/rank_eval.py` has to match the dev set when `--fixed-set iclr-dev` is on. `--holdout-file` scores the private holdout and is only for a README number change. This README does not publish those ids.

## Proposal review

A title and a short description can be reviewed without a PDF (`prompt_packet` with `input_mode = "proposal"`). Two measurements are easy to mix up. They are not the same number.

### Idea score against the final review

`autopaperreview proposal-review` compresses an ICLR submission abstract into an early proposal and scores idea dimensions on 1–5. There is no results section and no PDF on that path. The comparison is the official final mean reviewer score, parsed with the per-year scale in `profiles/rating_scales.json`. The abstract is anonymized before it is split into source units. How to run it is in [docs/proposal-review.md](docs/proposal-review.md).

The fixed100, confirm100, replications199, top-20%, and 84-NLP headline numbers in the table below are committed aggregates. Per-paper rows are not in git. Set `APR_PROPOSAL_REPRO_DIR` to recompute them. The cohorts are stratified by the final score, so the correlation is a within-sample association. The three ICLR intervals are 3000-draw percentile bootstraps inside those final-score strata. The 84-proposal interval is a separate 2000-draw ordinary bootstrap (`random.Random` seed 11752, index percentile), not that tier bootstrap. There is no prospective trace. These proposals were scored after the conference, not before the work was done. The unit tests do not call a model. `scripts/reproduce_proposal_rank.py` prints the committed aggregates, and recomputes them when the external directory is set.

![Higher proposal scores sit next to higher final review scores. Fixed test n=100, Spearman 0.677. Independent confirm n=100, Spearman 0.597. Two replications n=199, Spearman 0.522. Dots are unlabeled. Each cohort is stratified by the final score.](docs/assets/proposal_score_vs_final_review.png)

| Cohort | n | Spearman | 95% interval | Accept/reject AUC |
| --- | ---: | ---: | --- | ---: |
| Fixed test | 100 | 0.677 | [0.559, 0.772] | 0.812 |
| Independent confirm | 100 | 0.597 | [0.465, 0.713] | 0.794 |
| Two replications | 199 | 0.522 | [0.400, 0.637] | 0.805 |

The two-replication AUC uses the 141 papers that have a decision. On those 199 papers, the top 20% by the APR score is 40 papers and holds 23 whose final mean is at least 7, against about 10.05 expected from a random 40. On 84 real pre-experiment NLP proposals from the AI-Researcher study, Spearman against expert idea scores was 0.273 [0.045, 0.472] and the AUC at 6.625/10 was 0.681 [0.434, 0.885]. That interval is the 2000-draw bootstrap, not the 3000-draw tier bootstrap used for the ICLR cohorts.

### What this release runs

The shipped path is `proposal_audit_v1`. A proposal packet takes originality from `proposal_originality_bands_v1` and keeps the other dimensions on `sar_bands_v1`. A manuscript packet still uses `sar_bands_v1` for every dimension, including originality. This path is separate from the harness behind the figure, and it emits clause ids on 2/4/6/8/10 rather than the 1–5 idea score above. On the ClaimNov later-realized 50 ([issue #33](https://github.com/XR-Lee/AutoPaperReview/issues/33)), a grok-4.7-build run from before the proposal originality bands scored clause or-6 on 49 of 50 items and or-8 on the remaining 1. A cutoff at 4 catches none of them (false-alarm rate 0.000). A cutoff at 6 flags 0.980 [0.940, 1.000]. That run does not measure the new bands. The rerun command is in [benchmarks/claimnov_pilot/README.md](benchmarks/claimnov_pilot/README.md) and has not been executed. See also [docs/metrics.md](docs/metrics.md).

## Confidentiality

This repository is public. Keep manuscripts, page renders, reviews, submission ids, and forum ids in a gitignored directory. The only preview images are the synthetic note and the allowlisted PNG files in `docs/assets/`. To generate them, run:

```bash
python3 scripts/render_readme_figures.py
```

With `--zh`, the same command writes Chinese labels for the hero image, the ranking chart, and the forecast panel. It doesn't overwrite the English files. The annotated page stays the English fixture. The script takes no key and doesn't read any holdout paper.

CI runs `python3 scripts/check_confidentiality.py`. If someone pushes confidential content, don't force-push `main`. Report the commit SHAs instead. For the policy, see [CONFIDENTIALITY.md](CONFIDENTIALITY.md).

The network policy is a declaration that the runner enforces on stage metadata. It isn't an operating-system firewall.

## Limitations

**Review report**

- Related-work search can return a partial or degraded result. A failed provider must not tighten a cap, and the report should say the search was incomplete.
- Format profiles can reject an over-length or non-anonymous PDF. They don't set the forecast.
- You can't switch off `review_report.pdf`, and there's no venue-specific official review form. See [Known gaps](#known-gaps).

**Venue score and benchmark**

- The release rank is Gate 1 (grok-4.7, n=192, 2026-11-25) and Gate 2 (claude-opus-5-5, n=24, 2026-11-25). Gate 1 rank MAE is better than the previous main. The other primary rank intervals on Gate 1 contain zero. Every primary rank interval on Gate 2 contains zero. Gate 2 accept/reject AUC is 1.0000 on 24 papers (8 accepts and 16 rejects).
- Tag `0.1.11` (2026-11-25) holds the Gate 1 and Gate 2 reports. Promotion #93 on 2026-12-03 skipped Gate 2. Those reports are not current `pre-release` evidence and they are not later `main` evidence.
- Both gates score one forecast call. They do not measure the seven-dimension review, the fatal labels, or the annotated PDF. `--grounded-weaknesses` changes the written weaknesses. On Gate 1 it does not move Spearman, Kendall, or AUC outside an interval that contains zero.
- The proposal figure is a within-sample association on stratified cohorts. The shipped `proposal_audit_v1` path is separate. On ClaimNov later-realized 50, a run from before `proposal_originality_bands_v1` scored originality or-6 on 49 of 50 ([issue #33](https://github.com/XR-Lee/AutoPaperReview/issues/33)). That rerun has not been executed.
- The 15-paper table scores one rank-only forecast call. It doesn't measure the written review, the dimension bands, the fatal labels, or the annotated PDF. The decision-bin venue rating was not the number compared with humans. A full review costs considerably more than the USD/paper column shows.
- Fifteen papers, one Opus timeout, and bootstrap intervals from about 0.4 to about 1.0 mean that a 0.02 Spearman gap isn't a finding.
- With both Opus and Grok, APR scores below the human mean.
- At the reported effort, Opus costs about $0.66 and takes several minutes per paper. One call in that table timed out. The default model-call budget is 7200 seconds.
- `forecast-k1` isn't checked against an excerpt. Fatal-flaw verification and dimension scores are real outputs, but they aren't why the rank correlates.
- On this holdout, OpenJudge on Opus has the higher Spearman. On tune-30 that lead doesn't hold. See [What the ablations show](#ablations).
- On GPT-6 Astra, APR leads OpenJudge on Spearman and on AUC, and the n=15 intervals overlap. That lead is directional. See [Venue score and benchmark](#track-b).
- The models behind the ProReviewer and Sakana runs weren't recorded, so those rows compare systems, not models.

## Status

AutoPaperReview `0.1.11` is alpha software for Python 3.10–3.13, released under the MIT license.

The core is a local DAG (directed acyclic graph) with TOML configuration, Pydantic records, a content-hash cache, and adapters. Prompts in `src/autopaperreview/prompts/` are versioned with the pipeline. Parsers and model vendors stay behind the adapters.

All pull requests target `pre-release` and merge only when CI is fully green. `main` only takes promotions from `pre-release`. A promotion is allowed only when the fixed benchmark in [benchmarks/promotion/benchmark-v1.md](benchmarks/promotion/benchmark-v1.md) passes. Gate 1 and Gate 2 passed for the review code this release publishes. This release changes the version and the published metrics. It does not change prompts. See [Branching](docs/branching.md) and [published metrics](docs/metrics.md).

Further reading in this repository: [architecture](docs/architecture.md), [public calibration](docs/public-calibration.md), [related-work search](docs/related-work-search.md), and [first-read writing](docs/first-read-review.md). [docs/oss-experiment-gaps.md](docs/oss-experiment-gaps.md) is a gap list dated 2026-08-29. It predates `forecast-k1`. For the current comparison, use the comparison matrix in this README.
