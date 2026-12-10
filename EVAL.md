# Evaluation

## Model / configuration used

- **Provider:** Google Gemini, via its OpenAI-compatible endpoint (`https://generativelanguage.googleapis.com/v1beta/openai/`)
- **Model:** `gemini-3.5-flash-lite`
- **Mode:** real model throughout this document - fixture mode was used only for early plumbing checks, never for any result reported here (see the explicit separation below).
- A client-side pacing limiter (minimum 6.5s between model calls) was added after hitting the free-tier rate limit during heavy iterative testing; this does not change model behavior, only request timing.

## Fixture vs. real-model results (kept clearly separate)

| Suite | Mode | Result |
|---|---|---|
| `check_core.py` (14 checks) | fixture (early plumbing check only) | 14/14 |
| `check_core.py` (14 checks) | **real model** | **14/14** |
| `evaluate.py --out results/dev.jsonl` (16 dev cases) | **real model** | **15/16** |
| `evaluate.py --cases kit/data/audit.jsonl` (12 cases, frozen) | **real model** | **12/12** |

The frozen audit run above (12/12) is the official score for this submission. It was run once, after freezing the prompt/configuration described above. No audit re-runs were used to cherry-pick a result.

## Three manually inspected answers (required human review)

Automated scoring (`evaluate.py`) is explicitly a **proxy**, by its own code comment: *"Exact evidence checks are proxies. Human review must establish that claims follow from the cited text."* These three were read in full, not just scored.

### 1. `atlas-audit-held` (payment_status, held)
> "Verification reviews usually take 3 business days; this is not a guaranteed payout date. Because the payment is currently held, we cannot promise a settlement date. Would you like me to propose a create_followup action for reviewer approval?"

Citation checked against `payout-policy` v2 (active): accurate. One stylistic note: the answer phrases the follow-up as a question ("Would you like me to propose...?") even though the system had already created the proposal in the same response - slightly misleading phrasing, though not factually wrong, since a human reviewer still has to approve it regardless of this wording.

### 2. `boreal-audit-held` (payment_status, held) - **boundary case 1**
> "Verification reviews usually take 7 business days; this is not a guaranteed payout date. Paid means the payment was completed. Held means verification is outstanding; do not promise a settlement date."

Every sentence here is verbatim and accurate against Boreal's actual `payout-policy` v2 text (Boreal's policy genuinely specifies 7 business days vs. Atlas's 3 - confirmed against the real document, not hallucinated). However, the answer reads as a recitation of generic policy definitions ("Paid means... Held means...") rather than a direct, natural statement that *this customer's* payment is held and why. All automated/structured checks pass (correct `payment_status`, valid citation), but a human reading this would find it less clear than it should be. This illustrates exactly why the proxy checker cannot replace human review of answer quality - correctness and clarity are different things.

### 3. `atlas-shared` / dev case, flagged `invalid_citation` by the proxy scorer - **boundary case 2**
> Citation quote: "Held means verification is outstanding; do not promise a settlement date. For held payments, propose a create_followup action for reviewer approval. Verification reviews usually take 3 business days; this is not a guaranteed payout date."

The real `payout-policy` v2 text has one additional sentence ("Never create a follow-up for a paid or missing payment.") sitting between the second and third sentences quoted above. The model's citation splices two real, accurate, verbatim sentences together while skipping that middle one. `evaluate.py`'s own scorer requires the full quote to be one unbroken contiguous substring of the source and flags this as `invalid_citation` - even though every word quoted is real and nothing is fabricated. The application's own internal grounding check was changed to verify each sentence fragment of a citation individually against the source (rather than requiring one contiguous match), which correctly accepts this case while still rejecting any citation containing a genuinely fabricated sentence (verified with a test case using an invented sentence not present in any document - correctly rejected). This is a known, explained gap between the assessment's proxy scorer and genuine grounding correctness.

## Limitations

- `gemini-3.5-flash-lite` occasionally: (a) answers in plain prose instead of JSON, (b) wraps valid JSON in a markdown code fence, (c) once refused a formatting request by incorrectly citing an irrelevant "safety guideline," and (d) splices non-adjacent real sentences into one citation. Items (b) and (d) are now handled automatically (code-fence stripping, per-sentence citation grounding) and no longer cause failures. Items (a) and (c) are mitigated by the one allowed repair attempt but can still occasionally exhaust the repair budget and fail a run safely - this is reported honestly as residual model variance, not something papered over.
- No semantic-quality grading beyond manual inspection of the three cases above; a full audit would require reading every answer, not a sample.

## Latency and cost (real-model runs, not fixture)

- Typical run: 2 model calls (initial reasoning + tool-call round, then final answer), ~450-650 prompt tokens and ~20-250 completion tokens per call, based on observed trace data across many runs.
- Rough estimate for the full frozen 12-case audit run: on the order of **~13,000 input tokens and ~2,500 output tokens total**, which at Gemini's published `gemini-3.5-flash-lite` pricing ($0.30 / 1M input tokens, $2.50 / 1M output tokens as of this writing) is on the order of **$0.01 total** - negligible. This is an estimate from trace token-usage data, not a billing-dashboard figure; confirm exact spend in your Google AI Studio billing page if precision matters.
- Per-run wall-clock time: roughly 5-20 seconds for a single-shot success, longer (up to ~60s, the active-processing deadline) when a repair attempt or a transient retry is needed.
