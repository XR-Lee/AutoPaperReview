# Competitor survey, December 2026

Survey date: 15 December 2026. Public sources only. No model was run, and no correlation in this note was recomputed. Every alignment number below is copied from the cited page. Where a table was recovered from HTML or PDF extraction, the note says so. A cell this survey could not verify is marked **unverified**.

This note answers one question: before any claim that AutoPaperReview (APR) is state of the art at matching human review outcomes, is OpenJudge the strongest open or publicly reproducible system it should be compared with?

The answer is no. OpenJudge has not published a human-alignment number. On the public record, stronger and larger measurements already exist, and they use protocols that do not line up with each other or with APR. The three systems worth running at a comparable budget are DeepReviewer-14B, NAIPv2, and a one-call OpenJudge `ReviewGrader` on the same model as APR. A one-call score from that same model, with no review harness, is a required control. The [recommendation](#recommendation) states what each run takes.

## What “comparable” means here

APR’s published rank, `forecast-k1`, is defined in [public calibration](public-calibration.md) and [published metrics](metrics.md).

- One model call per paper (`--cheap --holistic-mode forecast --holistic-samples 1`). The call simulates three seats (specialist, generalist, senior). Each seat puts a probability on the ICLR ratings 1, 3, 5, 6, 8, and 10. The rank is the mean of the three expected ratings, clamped to 1–10. Temperature is 0.7.
- The manuscript text goes in. Official ratings do not. In the locked rank command, related-work search is off, and the forecast call is not checked against the manuscript.
- Spearman and Kendall compare that rank with the mean official rating. A paper needs two ratings on {1, 3, 5, 6, 8, 10} and an accept or reject decision. AUC is accept versus reject, with ties counted as 0.5. Intervals in `src/autopaperreview/rank_metrics.py` are a 95% paper-level percentile bootstrap, 4000 resamples, seed `20261021`.

A system is in the same family when it reads the manuscript (not only the title and abstract), emits one numeric score, and that score is compared with the mean human rating or with accept/reject, on papers whose reviews and decisions were hidden from the model and were not used to fit it.

The release rank on the locked 192-paper dev set, tag `0.1.11`, is Spearman 0.6467 for grok-4.7 at the `forecast-k1` setting ([metrics](metrics.md), Gate 1). That number is a development-set measurement of APR against itself. It is not a comparison with another system. The [README’s 15-paper table](../README.md#benchmark-scope) is a separate, earlier public comparison. The README says to read it as a small sample, and it says that set was opened in more than one round.

## Why the published numbers cannot be sorted into one leaderboard

Five differences move Spearman and AUC by as much as the gap between systems.

1. **The target.** Correlation with the mean of several reviewers is higher than correlation with one reviewer, for the same underlying agreement. Stanford’s figure is the second kind. APR’s figure is the first.
2. **The sample.** A set that oversamples orals, spotlights, or the tails of the rating distribution produces a different Spearman and a different AUC from a random submission. Accuracy on a balanced set is not AUC on the venue’s natural accept rate.
3. **The input.** NAIPv2’s published result uses the title and abstract. Several agent systems read the full PDF. Those are different tasks.
4. **Training.** DeepReviewer and CycleReviewer are fine-tuned on ICLR reviews. A test year that appears in that training data is not a prospective test. Prompt-only systems (AIPR, ReviewerToo, Stanford’s dimensions before the regression) avoid that particular leak and can still memorize papers that were on the public web before the model’s cutoff.
5. **The statistic.** Decision accuracy, MAE, and ProReviewer’s score-alignment formula are not Spearman. ProReviewer’s formula is `max(0, 1 − |ŝ − s̄| / κ)` with `κ = 9` on a 1–10 scale ([arXiv:2606.13349](https://arxiv.org/abs/2606.13349)). An absolute error of one point produces 0.889 before averaging. A reported alignment near 0.88 is the neighborhood of a one-point MAE. CycleReviewer’s individual human reviewers sit near that MAE (proxy MAE 1.16). The formula does not measure rank correlation.

A rough ceiling, not a published statistic: if every pair of raters has correlation 0.41 and equal variance, the correlation of a new rater with the mean of `m` other raters is `0.41 × √(m / (1 + (m − 1) × 0.41))`. For `m = 3` that is about 0.53. For `m = 4` it is about 0.55. The 0.41 is Stanford’s human-versus-human Spearman on 147 ICLR 2025 papers, and the formula is the Pearson identity under those assumptions, applied here only as a sketch. A system that merely matches one human reviewer should land near 0.5 against a three-reviewer mean, not near 0.9. The README’s Opus interval on 14 papers, Spearman 0.851 with interval [0.425, 0.987], covers both of those stories.

There is no public shared task whose primary metric is Spearman against the mean official rating under a one-call, full-manuscript protocol. DeepReview-Bench is the closest shared ranking task. OpenJudge does not appear on it.

## Headline numbers

“Open?” means public code or weights a third party can run. “Hosted” means the scoring program is not public. Comparability is to APR `forecast-k1` as defined above.

| System | Open? | Reported human alignment | n | Data | Comparability |
| --- | --- | --- | --- | --- | --- |
| OpenJudge paper review | Code | No alignment number published by the project | — | — | Same output family (a score). No public ρ or AUC to cite |
| Stanford Agentic Reviewer | Hosted | ρ 0.42 vs one reviewer (human–human 0.41); AUC 0.75 (one human score: 0.84) | 147 test, 150 fit | ICLR 2025 | Partial. One reviewer, not the mean. Regression is fit on ICLR reviews. Model undisclosed |
| AIPR (GPT-5.4) | Analysis code only | ρ 0.60 [0.45, 0.71]; AUROC 0.87 [0.79, 0.93] | 100 | ICLR 2026, tier-balanced | Close on the metrics. Balanced sample. Scorer closed. Two passes plus search |
| AIPR (GPT-5.4-mini) | Analysis code only | ρ 0.52 [0.43, 0.59]; AUROC 0.82 [0.78, 0.87] | 300 | same venue, nested | Same caveats, larger n |
| AIPR Direct (GPT-5.4) | Prompt described, scorer closed | AUROC 0.80 [0.70, 0.88] | 100, paired | same papers as the row above | The one-paragraph control. Paired gap vs AIPR is 0.07 [−0.01, 0.16] |
| GPT-5.5 + DeepReviewer 2.0 workflow | Workflow paper is public; this run is a study | ρ 0.696 vs mean rating; review-level decision acc 0.870 | 600 papers, 3,600 AI reviews | ICLR 2026, 200 oral / 200 poster / 200 reject | Closest large published ρ vs the mean. Decision-balanced. Not one call. Authors say the scores are compressed |
| DeepReviewer-14B | Weights | Rating Spearman 0.4047; decision acc 0.6878; rating MAE 0.9243 | 634 | ICLR 2025 test of DeepReview-13K | Partial. Full text, fine-tuned on ICLR reviews. Decision acc is not AUC |
| NAIPv2 (Llama-3 8B) | Code and adapter | AUC 0.782; Spearman 0.432; acc 0.706 | 1,029 | ICLR 2025, title and abstract | Partial. Strongest large-n open AUC. Does not read the paper body |
| CycleReviewer-8B / 70B | Weights, custom license | ICLR 2025 Spearman 0.2786 / 0.2674 (Zhu et al.) | 634 | DeepReview-13K 2025 test | Partial. Fine-tuned. Weaker rank correlation than DeepReviewer-14B on that split |
| CycleReviewer-123B | Weights, custom license | Proxy MAE 0.92; decision acc 74.24% (human individual proxy MAE 1.16, decision acc 75.40%) | Test-split size **unverified** | Review-5k, ICLR 2024 | Partial. Proxy error vs the other reviewers, not Spearman vs the mean |
| ReviewerToo meta-review | Code URL **unverified** | Binary accept/reject acc 81.8% (average human 83.9%) | 1,963 | ICLR-2k, ICLR 2025, stratified | Partial. Accuracy, not Spearman or AUC. Multi-persona 120B ensemble |
| ScholarPeer | Paper; code URL **unverified** | Spearman 0.43 vs “human rankings” | 1,786 | ScholarEval, ICLR 2020–2025 | Partial. Full-manuscript multi-agent. Rank correlation in the same band as DeepReviewer, at a much higher token cost |
| ProReviewer (Qwen3-8B) | Code | Score alignment 0.88±0.11 and 0.90±0.11 in Table 1. Not Spearman | 1,000 | ICLR 2026 test | Weak for a rank claim. See the formula note above |
| ReviewGrounder | Code URL **unverified** | Rating MAE 0.8597; MSE 1.1607; decision acc 0.6809 | about 1.3k | REVIEWBENCH, from DeepReview-13K | Partial. MAE and accuracy. Spearman of the rating was not in the numeric section |
| OpenReviewer-8B | Weights | MAE 0.96±0.85 vs mean recommendation; exact match to some reviewer 55.5% | 400 | NeurIPS 2024 and ICLR 2025 | Partial. MAE on a renormalized 1–10 recommendation. No Spearman or AUC |
| TreeReview | Paper | Overall-rating MSE 2.12 (SEA-E 2.30 on the same 80) | 80 | 40 ICLR 2024 + 40 NeurIPS 2023 | Weak. Small n, MSE only |
| AI Scientist, as rerun by Zhu et al. | Original reviewer code is public | GPT-o1 Spearman 0.2991; decision acc 0.4167 on ICLR 2025 | 634 | DeepReview-13K 2025 test | Partial. This is Zhu et al.’s baseline, not a number Sakana published |
| Frontier prompt, 10-call mean (“Can we believe AI peer review?”) | Study, not a product | GPT-6-Sol Spearman 0.409; AUC 0.7138. Year split: 2025 ρ 0.5457 / AUC 0.7852; 2026 ρ 0.2345 / AUC 0.6185 | 200 (100 per year) | ICLR 2025 and 2026, stratified | Close on the metrics, ten calls rather than one. The year split is large |

Sources for every row are in the next section. Self-published GitHub reports are kept out of this table and listed under [Unreplicated public claims](#unreplicated-public-claims).

## System notes

### OpenJudge

[agentscope-ai/OpenJudge](https://github.com/agentscope-ai/OpenJudge), paper-review cookbook and [docs](https://agentscope-ai.github.io/OpenJudge/applications/paper_review/). The feature is dated 2026-01-27 in the repository history. The review grader emits an integer 1–6. Correctness is a separate 1–3 score.

The default `review_paper` path in [`cookbooks/paper_review/pipeline.py`](https://github.com/agentscope-ai/OpenJudge/blob/main/cookbooks/paper_review/pipeline.py), as fetched on 15 December 2026, makes four model calls: jailbreak, format, correctness, and review. Correctness and review run in parallel. A fifth call, criticality, runs only when the correctness score is above 1. Bibliography checks against CrossRef are optional and are not that model call. The model is whoever supplies the API. The project’s validation docs describe Spearman as a metric a user *can* compute. They do not report a Spearman, an AUC, a dataset, or an n for the paper-review grader.

This repository’s README already records a 15-paper comparison in which an OpenJudge arm was run as one call, not as this default path. See [What this repository already measured](#what-this-repository-already-measured). That is the only public alignment number this survey found for OpenJudge, and it is APR’s measurement.

### Stanford Agentic Reviewer (paperreview.ai)

[Tech overview](https://paperreview.ai/tech-overview), Yixing Jiang and Andrew Ng. Hosted. The model, prompts, and regression coefficients are not published.

Protocol: PDF, first 15 pages, LandingAI extraction, Tavily search over arXiv, then a review. Seven dimension scores are combined by a linear regression fit on 150 ICLR 2025 submissions and tested on 147 (300 sampled, 3 withdrawn submissions with no human scores excluded).

Reported on that test: Spearman between two human reviewers 0.41; Spearman between the AI score and one human reviewer 0.42; AUC for predicting acceptance 0.75 for the AI score and 0.84 for one human score. The page says the human AUC has an advantage because the decision was based partly on the human scores.

ScholarPeer’s later ScholarEval table does not give Stanford a score; the footnote says the hosted reviewer does not provide one ([arXiv:2601.22638](https://arxiv.org/html/2601.22638), Table 2 note).

This 0.42 is the number people quote as “human-level.” It is agreement with a single reviewer, on a scale where two humans also score 0.41. It is a different statistic from APR’s correlation with the mean rating. It is also a fitted regression, so the test is not a pure prompt.

### AIPR

Costa Georgantas, [arXiv:2606.15887](https://arxiv.org/abs/2606.15887), “Intelligence Is Not the Bottleneck.” Analysis code: [cogeor/aipr-score-validation](https://github.com/cogeor/aipr-score-validation). The prompts, rubric, and grading pipeline are proprietary. The paper says the weights of the five dimensions were set on a separate held-out set during product development, with no ICLR submissions in that fit, and that the ICLR labels were joined only after the scores were frozen. This survey did not inspect that pre-registration tag.

The score is a fixed weighted mean of five 0–100 dimensions. The model does not emit the overall directly. Cohort M is GPT-5.4-mini, n=300 (150 reject, 100 poster, 50 oral). Cohort H is GPT-5.4 on 100 of those papers. The venue is the ICLR cycle whose decisions were released in January 2026. The sample is tier-balanced; the paper says the venue’s natural accept rate is 27.4% and that a reweighted analysis is in an appendix. This survey did not extract a separate reweighted AUROC, so the figures below are the sampled ones.

Table 2: GPT-5.4-mini AUROC 0.82 [0.78, 0.87], Spearman against the mean reviewer rating 0.52 [0.43, 0.59]. GPT-5.4 AUROC 0.87 [0.79, 0.93], Spearman 0.60 [0.45, 0.71]. Intervals are 4,000-resample BCa bootstraps.

The pre-registered control, Direct (GPT-5.4), is one paragraph on the same model and the same PDF. AUROC 0.80 [0.70, 0.88]. The paired difference versus AIPR is 0.07, 95% interval [−0.01, 0.16], p=0.09. The paper’s own conclusion is that the pipeline does not buy a statistically resolved gain in discrimination. What it reports as gained is stability: median within-paper standard deviation 0.7 points for AIPR versus 2.8 for Direct, on 10 papers scored twice.

The pipeline is two passes. The reviewer pass is a long rubric. The audit pass can run up to eight OpenAlex searches. Dollar cost is not stated.

This is the strongest prompt-only full-PDF result this survey found that publishes both Spearman against the mean rating and AUROC with intervals. The scorer cannot be re-run from the repository.

### DeepReviewer 2.0, and the EMNLP 2026 measurement of that workflow

DeepReviewer 2.0’s own paper ([arXiv:2604.09590](https://arxiv.org/abs/2604.09590), code [ResearAI/DeepReviewer-v2](https://github.com/ResearAI/DeepReviewer-v2)) evaluates trace coverage, not score correlation. On 134 ICLR 2025 submissions, an untuned Step-3.5-Flash 196B model reaches strict major-issue coverage 37.26% (overall coverage 35.74%). It does not report Spearman or AUC.

The score number comes from a different paper: “From AI Reviewers to Evidence Assistants,” EMNLP 2026, [2026.emnlp-main.1296](https://aclanthology.org/2026.emnlp-main.1296.pdf). The study crosses GPT-5.5 and DeepSeek-V4-Pro with three workflows (DeepReviewer 2.0, ReviewGrounder, AgentReview) on 600 ICLR 2026 submissions: 200 oral, 200 poster, 200 reject, sampled across 0.5-point bins of the mean rating. That is 3,600 AI reviews. Human ratings were the reference. The prose states that the strongest setting, GPT-5.5 with DeepReviewer 2.0, reaches Spearman ρ = 0.696 against the mean human rating, and that the other five settings are weaker. The other five correlations are in a figure; this survey did not recover them as text.

Review-level decision accuracy on the same 600 papers, with a rating of 6 or higher counted as an accept recommendation for humans: GPT-5.5 + DeepReviewer 2.0 accuracy 0.870 and accept-class F1 0.901; GPT-5.5 + ReviewGrounder 0.805 / 0.863; GPT-5.5 + AgentReview 0.538 / 0.638; DeepSeek + DeepReviewer 2.0 0.769 / 0.905; DeepSeek + ReviewGrounder 0.718 / 0.723; DeepSeek + AgentReview 0.530 / 0.623; human reviews 0.726 / 0.711. This accuracy is computed per review against the paper’s final outcome, so each paper contributes six AI reviews. It is not a paper-level AUC.

The paper says the AI scores use a compressed range and a flatter fit than the diagonal, and it argues that scoring should stay with humans. The 0.696 is still the highest Spearman against a mean human rating that this survey could verify in a peer-reviewed paper. The sample gives equal weight to orals, posters, and rejects, so it is not a random ICLR draw. Call count and dollar cost for that GPT-5.5 run are not stated. DeepReviewer 2.0’s own system is a multi-stage agent on a 196B model, which is not a one-call budget.

### DeepReviewer-14B and DeepReview-Bench

Zhu et al., ACL 2025, [arXiv:2503.08569](https://arxiv.org/abs/2503.08569), [anthology](https://aclanthology.org/2025.acl-long.1420.pdf). Weights: [WestlakeNLP/DeepReviewer-14B](https://huggingface.co/WestlakeNLP/DeepReviewer-14B). Code and the CycleResearcher license: [zhu-minjun/Researcher](https://github.com/zhu-minjun/Researcher).

DeepReview-13K is ICLR 2024–2025. The test split is 652 ICLR 2024 papers and 634 ICLR 2025 papers (Table 1). The model is fine-tuned to generate a structured review and scores. “Rating Spearman” is rank correlation of the predicted rating with the dataset’s overall-rating label. The extracted text does not say whether that label is the mean of reviewer scores or another aggregate.

Table 2, DeepReviewer-14B, ICLR 2025: rating MSE 1.3410, MAE 0.9243, decision accuracy 0.6878, decision F1 0.6227, rating Spearman 0.4047, pairwise rating accuracy 0.6402. ICLR 2024: MSE 1.3137, MAE 0.9102, decision accuracy 0.6406, decision F1 0.6307, Spearman 0.3559, pairwise accuracy 0.6242.

Same table, selected baselines on ICLR 2025 Spearman / decision accuracy: CycleReviewer-8B 0.2786 / 0.6780; CycleReviewer-70B 0.2674 / 0.6782; AI Scientist with GPT-o1 0.2991 / 0.4167; AI Scientist with DeepSeek-R1 0.3237 / 0.4259; Agent Review with Claude-3.5-Sonnet −0.0219 / 0.5579; Agent Review with Gemini-2.0-Flash-Thinking 0.0968 / 0.6139.

NAIPv2’s authors say a DeepReview-style autoregressive review can take up to about three minutes per paper on an RTX 3090. That is their estimate, not a figure in the DeepReviewer paper. API dollars are not involved if the weights run locally. Evaluating this model on ICLR 2024 or 2025 papers that were in its training pool is not a fair prospective test.

### NAIPv2

ICLR 2026 conference paper, [PDF](https://proceedings.iclr.cc/paper_files/paper/2026/file/e953fd35e34a5214cbc8030cc6a8ba90-Paper-Conference.pdf), [arXiv:2509.25179](https://arxiv.org/abs/2509.25179). Code: [ssocean/NAIP](https://github.com/ssocean/NAIP) (`demo_v2.py` loads a LoRA adapter on Llama-3 and scores a title and an abstract, max length 512).

Test set: ICLR 2025 only, n=1,029, chosen so the test year is less likely to have been in the Llama-3 pretraining corpus. Training uses earlier ICLR years in NAIDv2 (24,276 submissions, 2021–2025, with the 2025 portion held out). The score is a pointwise head. Training is pairwise and debiased inside domain-year groups. The model does not write a review.

Table 1: NAIPv2 accuracy 0.706, F1 0.609, AUC 0.782, NDCG 0.771, Spearman 0.432. API pointwise (ChatGPT) AUC 0.654, Spearman 0.315. API pairwise AUC 0.655, Spearman 0.297. NAIPv1 AUC 0.605, Spearman 0.183. The starred rows (DeepReviewer 0.405, CycleReviewer, AgentReview, AI Scientist) are copied from earlier papers, not rerun on NAIDv2. The authors say they could not retrain those models, and that train/test overlap across papers is a real risk.

Table 11: title and abstract alone are the best input they tried. Adding the introduction drops Spearman to 0.321 (AUC 0.716). Adding the conclusion, a key-figure score, or a key-table description also drops Spearman below 0.432. On this dataset, reading more of the paper did not improve the published rank correlation.

Table 12 reprints DeepReview-13K numbers scaled by 100 (DeepReviewer’s 0.4047 appears as 40.47). Read that way, NAIPv2’s 2025 entry is 0.4082 against DeepReviewer-14B’s 0.4047, and its 2024 entry is 0.3322 against 0.3559. An 8B abstract model matches the 14B full-text reviewer on the 2025 ranking task of that split.

The paper says NAIPv1 reaches up to ten predictions per second on an RTX 3090, and that NAIPv2 keeps pointwise inference. A paired comparison of hundreds of papers is cheap next to one frontier-model review.

### CycleReviewer

Weng et al., ICLR 2025, [OpenReview PDF](https://proceedings.iclr.cc/paper_files/paper/2025/file/0a48036026dc7946ef6033ae14719cc5-Paper-Conference.pdf). Weights are released with DeepReviewer under the CycleResearcher license, which is not a standard permissive license; read `LICENSE.md` in that repository before redistributing.

On the Review-5k test set the paper reports, for the 123B model: proxy MSE 1.43, proxy MAE 0.92, decision accuracy 74.24%, macro F1 73.99. Individual human reviewers on the same proxy: MSE 2.34, MAE 1.16, decision accuracy 75.40%, macro F1 75.39. The proxy compares a score with the mean of the *other* reviewers, so a model trained to predict the mean can beat an individual reviewer on this metric without ranking papers better. Review-5k contains 4,991 ICLR 2024 papers. The extracted text does not state the test-split size. **Unverified:** n for Table 1.

The model simulates several reviewers and averages their overall scores (1–10). That is an ensemble inside one system, not one APR-style call. Zhu et al.’s later Spearman numbers, in the DeepReviewer section above, are the rank-correlation figures to use. They are lower than DeepReviewer-14B on both ICLR years.

### ReviewerToo

Sahu, Larochelle, Charlin, and Pal, [arXiv:2510.08867](https://arxiv.org/abs/2510.08867). Prompt-only personas plus a meta-reviewer, `gpt-oss-120b` on 8×H100, no fine-tuning. This survey did not find a code URL.

ICLR-2k: 1,963 ICLR 2025 submissions, stratified. All orals, spotlights, and desk rejects are included; posters and rejects are sampled; 500 withdrawn papers are added to the reject pool. The pool they describe is about 213 orals, 380 spotlights, 3,115 posters, 7,894 rejects, and 70 desk rejects before sampling.

Meta (all) binary accept/reject accuracy 81.8%. Average human reviewer 83.9%. Top 1% of humans 92.4% on their binary column. Five-way F1 for the meta-reviewer is 28.1 (precision 32.1, recall 32.4). Single personas are described as near 70% binary accuracy. Spearman and AUC do not appear in the extracted metric section. Binary accuracy on this stratified set is not APR’s AUC.

The cost is a panel of 120B calls, not one frontier call.

### ScholarPeer

Goyal et al., Google, [arXiv:2601.22638](https://arxiv.org/abs/2601.22638) (v2 HTML, 9 May 2026). Multi-agent, search-backed review. ScholarEval merges DeepReview-Bench (ICLR 2024–2025) with the AgentReview evaluation years (ICLR 2020–2023): 1,786 submissions.

Table 2 of the v2 HTML: ScholarPeer with Gemini 3.1 Pro has Spearman 0.43 against “human rankings,” H-Max overall 6.12 (1–10, where the authors anchor the best human review at 5). The same table leaves Stanford’s correlation blank. An earlier PDF table on DeepReview-13K prints 0.42 for ScholarPeer; treat 0.43 on ScholarEval as the later reported figure. The paper’s phrase is “human rankings,” not “mean official rating.” This survey did not confirm they are the same target.

Token cost, from the paper: about 429K input tokens and 26K output tokens per manuscript. On the 1,286-paper DeepReview-13K test, 20-way parallelism finished in about 20 hours, which they describe as about 56 seconds of amortized latency. That is a latency figure, not a dollar figure. At frontier-token prices this is many calls, not one.

H-Max and side-by-side win rates in the same paper are LLM-judge scores of review text. They are not outcome alignment. The judge-versus-human check they report is Pearson 0.53 on 100 papers.

### ProReviewer

[arXiv:2606.13349](https://arxiv.org/abs/2606.13349), code [UKPLab/arxiv2026-ProReviewer](https://github.com/UKPLab/arxiv2026-ProReviewer). A learned investigation policy over a review log. Trained on 4,011 ICLR 2025 papers, tested on 1,000 ICLR 2026 papers. The Qwen3-8B checkpoint is the public model the APR README names; the paper also trains Llama-3.1-8B.

The alignment metric is the score-alignment formula in the opening section, not Spearman. Table 1, as extracted, prints Score Alignment 0.88±0.11 and 0.90±0.11 for ProReviewer (Qwen3-8B). The extraction duplicates headers, so those two cells are not assigned to specific judges here. A DeepReview (Llama-3.1-8B) cell in the same table is marked best at 0.92±0.10. ProReviewer leads the paper’s average of actionability, grounding, technical depth, and verifiability (0.57 on the 0–1 scale for Qwen3-8B). Those four dimensions are LLM-judge scores.

Human pairwise preference, five conference reviewers, 50 papers: ProReviewer (Qwen3-8B) wins every listed matchup on those four text dimensions. Score alignment was not the human question. Win rates against DeepReview (8B): actionability 51.3/23.1, grounding 74.4/7.7, verifiability 61.5/15.4, depth 69.2/17.9 (win/lose).

Appendix Table 8, for a typical 16K-token paper: ProReviewer uses 15–20 model calls and about 70K tokens, against one call and about 20K tokens for a single pass. The episode cap is 30 steps. The APR README’s separate 15-paper run recorded about 24 calls and $0.85 per paper. That dollar figure is this repository’s measurement, on a run whose model the aggregate does not name.

### ReviewGrounder

ACL 2026, [2026.acl-long.1477](https://aclanthology.org/2026.acl-long.1477.pdf). Rubric-guided drafting plus a grounding stage. The numeric headline in the prose: rating MSE 1.1607, MAE 0.8597, decision accuracy 0.6809, decision F1 0.6699, on REVIEWBENCH, a sample of about 1.3k papers drawn from DeepReview-13K (ICLR 2024–2025; the paper says ICLR 2026 decisions were not yet out when the set was frozen). The drafter in that row is Phi-4-14B and the grounding model is GPT-OSS-120B. An extracted table row also shows 0.6939 in a leading column; this survey cites the prose figures and does not reconcile the extra cell.

The Spearman 0.7923 in that paper’s Table 4 is agreement between human experts and the automated *review-quality* judge, not correlation with paper ratings.

The paper says the code is available and does not put a URL in the extracted text. **Unverified:** repository location.

### OpenReviewer

Idahl and Ahmadi, [arXiv:2412.11948](https://arxiv.org/abs/2412.11948). Weights: [maxidl/Llama-OpenReviewer-8B](https://huggingface.co/maxidl/Llama-OpenReviewer-8B). Fine-tuned on reviews from ICLR and NeurIPS (the paper says 79,000 reviews). One greedy generation per paper.

On 400 held-out papers from NeurIPS 2024 and ICLR 2025, recommendations are renormalized to 1–10. OpenReviewer matches at least one human recommendation on 55.5% of papers, with mean absolute error 0.96±0.85 against the human mean. GPT-4o (2024-11-20), same prompts: 23.8% and 2.34±1.17. No Spearman and no accept/reject AUC.

### TreeReview and SEA

TreeReview, [arXiv:2506.07642](https://arxiv.org/abs/2506.07642). Hierarchical questions, prompted, not a single fine-tuned scorer. Evaluation set: 40 ICLR 2024 papers and 40 NeurIPS 2023 papers, sampled from the SEA test set, half accepted. The prose says overall-rating MSE is 2.12 for TreeReview and 2.30 for the fine-tuned SEA-E baseline. Spearman is not stated. The main claims of the paper are LLM-judge review quality and comment overlap, including a comparison with MARG on comment Jaccard.

SEA itself (Yu et al., 2024) was not re-read. NAIPv2’s Table 1, citing that work, lists SEA-EA (7B) at accuracy 0.582 and F1 0.563, with Spearman left blank. **Unverified** against the SEA paper.

### The AI Scientist reviewer

Original code: [SakanaAI/AI-Scientist](https://github.com/SakanaAI/AI-Scientist), `perform_review`. This repository’s README, from the upstream README at the time it was checked, describes a NeurIPS-style form and an ensemble whose default model is `gpt-4o-2024-05-13`. Sakana’s own papers, as checked here, do not publish a Spearman against human conference ratings. The numbers in circulation are other groups’ reruns:

- Zhu et al., Table 2, ICLR 2025, n=634: GPT-o1 Spearman 0.2991, decision accuracy 0.4167. DeepSeek-R1 Spearman 0.3237.
- ScholarPeer, ScholarEval, n=1,786: AI Scientist v2 with Gemini 3.1 Pro, Spearman 0.39 in the v2 HTML row read for this note (H-Max overall 4.60 on that same row).
- ProReviewer’s Table 1 evaluates AI-Scientist-v2 as a review-quality baseline. Its best score-alignment cells in the extracted row for Qwen3.5-397B-A17B are 0.83±0.12. That is the MAE-style formula, not Spearman.

### Repeated frontier prompts

“Can We Believe AI Peer Review?,” [arXiv:2610.19339](https://arxiv.org/abs/2610.19339). Not a named product. Two hundred papers, 100 from ICLR 2025 and 100 from ICLR 2026, stratified by subject area and mean human score. PDFs are converted to text and images and anonymized. Ten independent reviews per paper; correlations use the ten-score mean against the mean human score.

Table 1: GPT-6-Sol Spearman 0.409, AUC 0.7138. GPT-5.6-Sol AUC 0.7134. GPT-6-Luna AUC 0.6484. Within-paper score SD for GPT-6-Sol is 0.272, and 30.0%–56.5% of papers receive ten identical integer scores, depending on the configuration.

Appendix Table S9, GPT-6-Sol by year: 2025 Spearman 0.5457, AUC 0.7852 (all-label AUC); 2026 Spearman 0.2345, AUC 0.6185. GPT-5.6-Sol: 2025 Spearman 0.5206, AUC 0.7812; 2026 Spearman 0.2031, AUC 0.6185. The same prompting protocol moves by about 0.3 Spearman between the two years. A result measured only on 2025 does not, by itself, describe 2026.

Dollar cost is not stated. Ten full reviews are about ten times a one-call budget, before reasoning tokens.

### Systems checked because they are often named, without an outcome-alignment number to put in the table

- **MARG** ([arXiv:2401.04259](https://arxiv.org/abs/2401.04259), [allenai/marg-reviewer](https://github.com/allenai/marg-reviewer)). Multi-agent review generation. The evaluations this survey saw, including TreeReview’s comparison, are comment overlap and review text. No Spearman against mean rating was found.
- **Liang et al., NEJM AI 2024** ([doi:10.1056/AIoa2400196](https://doi.org/10.1056/AIoa2400196)). GPT-4 feedback overlap with human comments. Not a score-versus-decision study.
- **DeepReviewer 2.0’s own metrics** are issue coverage, cited above.
- **ReviewBench** ([doi:10.64898/2026.04.17.719279](https://doi.org/10.64898/2026.04.17.719279)) compares comment structure for humans, GPT-5.2, Gemini 3 Pro, and Reviewer3 on ICLR 2025, Nature Human Behaviour, and eLife. The abstract does not report Spearman or accept/reject AUC.
- **PaperBench and CORE-Bench** are replication benchmarks. They do not score conference submissions against reviewer ratings.
- **AgentReview** (Jin et al., EMNLP 2024, [github.com/Ahren09/AgentReview](https://github.com/Ahren09/AgentReview)) is a review-process simulation. Its rank correlation in Zhu et al. is near zero or negative for some models, and 0.0968 for Gemini on the ICLR 2025 split. Later studies use the code as a workflow baseline; those numbers are filed under the study that measured them.

## What this repository already measured

The [README](../README.md#benchmark-scope) prints an earlier comparison on 15 public OpenReview papers. The rank under test is `forecast-k1`, one call. The README says the repository has no id list for that table, and that the set was opened in more than one round. Intervals are the 4000-draw bootstrap above. These are APR’s measurements of other codebases, not numbers those projects published.

| System | Model as recorded | n | Spearman | AUC |
| --- | --- | --- | --- | --- |
| APR | Opus 5.5 | 14 | 0.851 [0.425, 0.987] | 1.000 |
| OpenJudge | Opus 5.5 | 15 | 0.883 [0.702, 0.950] | 0.890 [0.694, 1.000] |
| APR | Grok 4.7 | 15 | 0.761 [0.389, 0.939] | 0.800 |
| OpenJudge | Grok, mean of two runs | 15 | 0.724 [0.374, 0.910] | 0.740 [0.500, 0.932] |
| APR | GPT-6 Astra | 15 | 0.706 [0.325, 0.902] | 0.780 [0.500, 1.000] |
| OpenJudge | GPT-6 Astra | 15 | 0.515 [0.171, 0.786] | 0.640 [0.409, 0.900] |
| ProReviewer | not recorded | 15 | 0.327 [−0.162, 0.714] | 0.560 [0.300, 0.833] |
| Sakana reviewer | not recorded | 15 | 0.372 [0.046, 0.670] | 0.540 [0.364, 0.750] |

The README’s cost table for that run, rank-only: OpenJudge Opus 5.5, $0.41 per paper at one call; ProReviewer, about 24 calls and $0.85 per paper; Sakana, about 9 calls and $0.86 per paper. APR Opus on the same table is $0.66 per paper. The OpenJudge row is not the four- or five-call default.

On the README’s tune split with Opus 5.5, n=29 because a safety classifier refused one paper, OpenJudge Spearman is 0.635 [0.345, 0.830] and AUC is 0.879 [0.748, 0.972]. Three APR `forecast-k1` draws score 0.858, 0.837, and 0.815, each with AUC 1.000. The Opus ordering on the 15-paper table does not survive that split. Grok 4.7 on the tune split (n=30) is close: OpenJudge 0.629 [0.315, 0.836], AUC 0.816 [0.662, 0.938], against APR draws of 0.656/0.857 and 0.582/0.761.

The Spearman intervals on 15 papers run from roughly 0.4 to 0.95. A point estimate of 0.88 and a point estimate of 0.85 are not a ranking of the field.

## Unreplicated public claims

These are public, and they are not established. This survey did not recompute them. They should not be the bar, and they should not be ignored if someone claims the field has been searched.

**economics-paper-reviewer**, [eval note](https://github.com/viplee110/economics-paper-reviewer/blob/main/eval/stanford_agentic_reviewer_comparison_N300.md). A six-role skill, run on 300 randomly sampled ICLR 2026 submissions (seed 110057; 49 accepted, 131 rejected, 19 desk-rejected, 101 withdrawn; 1,170 individual ratings). The note says labels were opened after the reviews were validated. It also says the run was a controlled agentic execution rather than a locked runner, that the model is not named, that external literature search was not run on every paper, and that at least one input still contained status-like metadata.

Reported for `acceptance_likelihood_score`: Spearman 0.713 and Pearson 0.719 against the mean human rating (Pearson interval [0.659, 0.769]); Spearman 0.486 against individual ratings (interval [0.441, 0.528]); a single human versus the mean of the other reviewers, Spearman 0.394 (interval [0.344, 0.441]). AUC 0.950, with withdrawn and desk-rejected papers counted as negatives. The authors say that label definition inflates AUC. A linear map from ten dimension scores, fit on 150 papers and tested on 150, has test Spearman 0.778. That last number is a fitted score, in the same family as Stanford’s regression.

If the 0.713 were reproduced with a named model, a locked runner, and accept/reject labels that exclude desk rejects and withdrawals, it would be the highest mean-rating Spearman in this survey, on a protocol close to APR’s, and it would sit above the author’s own human-versus-mean figure of 0.394. Until then it is one repository’s markdown.

**tirandagan/agentic-paper-reviewer**, an independent reimplementation of the Stanford pipeline. Two runs of 14 ICLR 2025 papers. The README reports Spearman 0.66 and 0.74 against human ratings, and AUC 0.85 and 0.82. The run-2 interval they print is [0.34, 0.93]. The run-2 score uses a two-parameter rescale fit on those same 14 papers. n=14 cannot separate this from Stanford’s 0.42.

**P-Accept**, [RESULTS.md](https://github.com/mikutyan4/P-Accept/blob/main/RESULTS.md). A calibration study, not a review system with a paper. The file reports, among other rows, Gemini 4 Neon naive verbalized probability on held-out ICLR 2025: n=115, ROC-AUC 0.812, Spearman 0.542 against rating. A wider unfiltered slice in the same file: n=184, ROC-AUC 0.669, Spearman 0.493. **Unverified** beyond the presence of that file. No methods appendix was reviewed here.

## Verdict

OpenJudge is not the strongest comparable competitor.

It is a public, runnable reviewer with a 1–6 score and a documented multi-grader pipeline. It has published no Spearman and no AUC. The only alignment evidence is this repository’s own small comparison: on 15 papers the OpenJudge point estimates sometimes exceed APR’s, the intervals overlap, the OpenJudge arm was one call rather than the default four or five, and the Opus ordering reverses on the tune split of 29 papers. That is a reason to keep OpenJudge in the next comparison. It is not a reason to treat OpenJudge as the top of the field.

Who is strongest depends on the constraint:

- **Highest verified Spearman against the mean human rating, full manuscript, in a paper:** GPT-5.5 run in a DeepReviewer 2.0 workflow, ρ = 0.696, n=600 ICLR 2026 papers balanced across oral, poster, and reject (EMNLP 2026). The sample is not a random draw, the call budget is not one call, and the paper’s point is that these scores are the wrong thing to automate.
- **Highest verified result that publishes a confidence interval on both Spearman and AUROC, prompt-only, full PDF:** AIPR with GPT-5.4, Spearman 0.60 [0.45, 0.71], AUROC 0.87 [0.79, 0.93], n=100, tier-balanced ICLR 2026. The scorer is closed. The one-paragraph baseline on the same model reaches AUROC 0.80, and the pipeline’s gain is not significant at that n.
- **Strongest open system on a large ICLR test:** NAIPv2, AUC 0.782 and Spearman 0.432, n=1,029 ICLR 2025 papers, title and abstract only. DeepReviewer-14B is the open full-text reviewer beside it: Spearman 0.4047 and decision accuracy 0.6878, n=634. On DeepReview’s 2025 test the two Spearmans are 0.4082 and 0.4047. An abstract-only 8B model matches the best open full-text reviewer on that split. NAIPv2’s own ablation says adding later sections of the paper made the correlation worse.
- **Stanford’s 0.42 is not a lower bar for APR.** It is correlation with one reviewer. Humans on the same page score 0.41 against each other. The sketch above puts a one-reviewer-level system near 0.5 against a three-reviewer mean.
- **ReviewerToo’s 81.8%** binary accuracy, against 83.9% for the average human reviewer on 1,963 stratified ICLR 2025 papers, is the closest published “matches human decisions” claim. It is accuracy on a constructed set, from a 120B ensemble, and the paper does not report Spearman or AUC.
- **The year effect is large.** The ten-call frontier study reports GPT-6-Sol Spearman 0.5457 on its ICLR 2025 half and 0.2345 on its ICLR 2026 half. A leaderboard frozen on 2025 does not settle 2026.

No system in this survey has been scored on APR’s papers, and APR has not been scored on DeepReview-Bench, NAIDv2, ScholarEval, or ICLR-2k. A win or a loss against OpenJudge on 15 papers does not identify the leader.

## Recommendation

Run three systems, plus one control, on one pre-registered public set. Freeze the scores before joining ratings. Use the same mean official rating and the same accept/reject labels for every arm. Report Spearman, Kendall, and accept/reject AUC with the paper-level bootstrap already in `rank_metrics.py`. Keep the set large enough that a 0.05 gap is visible; the 15-paper intervals are several tenths wide. Use a year that is outside DeepReviewer and CycleReviewer’s training pool. Strip decision pages, reviewer text, and status lines from the model input. Publish the set definition and the code versions. Do not fit a regression on the test papers and then quote the fitted score as the system.

1. **DeepReviewer-14B.** One generation per paper from the public 14B weights. This is the open full-text reviewer with the best published rating Spearman on a large held-out ICLR split (0.4047, n=634). Running it takes a GPU that can serve a 14B model. NAIPv2’s authors estimate up to about three minutes per paper on an RTX 3090 for this class of autoregressive review. Marginal API cost is zero after the weights are local. Skip any paper that was in the DeepReview-13K training split.

2. **NAIPv2.** One forward pass on the title and abstract, from [ssocean/NAIP](https://github.com/ssocean/NAIP) and the published LoRA. This is the open model with the best published AUC on a large ICLR 2025 test (0.782, n=1,029) and a Spearman of 0.432. The paper’s speed class is many papers per second on one consumer GPU. It is not an equal *scientific* budget: it never sees the experiments. It is the right floor. If a full-manuscript rank does not beat this arm on the same papers, the manuscript is not what the rank is using. Their Table 11 says extra sections did not help on their own test.

3. **OpenJudge `ReviewGrader`, one call, same model as the APR arm.** That is the comparison the README started, at a matched call count. The score is the 1–6 integer. Spearman does not need a scale mapping; MAE does, and this repository already says it has no such mapping. Record the default pipeline (jailbreak, format, correctness, review, and criticality only if correctness is above 1) as a separate, higher-budget row so the two OpenJudge protocols stay distinct. On the README’s 15-paper cost table, one Opus 5.5 OpenJudge call was $0.41. The default path is four or five calls and has no published dollar figure. CrossRef checks, if enabled, are HTTP, not another model call.

**Control, same model, one short prompt, one score.** AIPR’s Direct arm is the evidence that this control can reach AUROC 0.80 when the engineered pipeline reaches 0.87, with a paired gap that includes zero. “Can we believe AI peer review?” shows that ten calls of a frontier model average to Spearman 0.409 overall and that the number depends on the year. The equal-budget version of that study is one call. A harness that does not beat this control on the same papers has not shown that the harness is the source of the rank.

Leave these for a second budget, and label them as such:

- AIPR, if the operator will send manuscripts to that service or the authors release the scorer. Cite the published intervals. Do not treat a closed scorer as reproduced.
- ReviewerToo or ScholarPeer, if the question expands from “does the score rank papers?” to “does the review text help?”. ScholarPeer’s published rank correlation (0.43) is in the DeepReviewer band, at roughly 429K input tokens per paper. ReviewerToo’s published metric is binary accuracy, from a 120B panel.
- Stanford’s hosted reviewer, only as an external number (ρ 0.42 vs one human, AUC 0.75, n=147). The site does not expose a batch API in the tech overview, and the regression weights are unpublished, so it cannot be an equal-budget rerun.

ProReviewer and the Sakana reviewer stay in the README’s feature comparison. On rank correlation, ProReviewer’s own paper does not report Spearman, Zhu et al.’s AI Scientist baselines are near 0.30, and this repository’s 15-paper Spearmans are 0.327 and 0.372 with intervals that include weak and moderate values. They are the wrong pair to carry a state-of-the-art claim about ranking.

## What a state-of-the-art claim would need

A claim that APR’s rank matches human review outcomes better than other public systems would need all of the following, on one set, computed after the scores were frozen:

- Spearman against the mean official rating, and accept/reject AUC, with paper-level intervals.
- The same-model one-call control, DeepReviewer-14B, NAIPv2, and one-call OpenJudge in the same table.
- A human reference on those papers: one reviewer against another, and one reviewer against the mean of the others. Stanford’s 0.41 and ReviewerToo’s 83.9% are from other samples. They are not a ceiling for a new sample.
- The year of the papers, and a statement of which models were trained on that year.
- Natural-prevalence AUC, or an explicit note that the sample was stratified. Report both if the sample was balanced.
- Cost per paper in calls and, where an API was used, dollars. Rank-only cost and full-review cost stay in separate rows, as the README already does.
- No paper titles, forum ids, or per-paper scores in this repository.

The 15-paper table, the tune split, and the locked dev-set rank answer narrower questions. They do not, separately or together, identify the strongest public reviewer.
