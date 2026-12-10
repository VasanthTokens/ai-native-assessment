# Implementation notes (read this before the walkthrough call)

You need to be able to explain every one of these in your own words - that's
the explicit requirement of the assessment. This file is the map; the code
comments explain the "why" inline too.

## Layout

- `app/main.py` - FastAPI routes (`/healthz`, `/v1/runs`, `/v1/runs/{id}`,
  `/v1/runs/{id}/approve`, `/v1/runs/{id}/trace`). Does almost no business
  logic itself - it validates the request, writes durably, and returns.
- `app/worker.py` - the actual orchestration: claims queued runs, runs the
  retrieval -> model -> tool -> validate loop, and separately claims approved
  actions and executes them exactly once.
- `app/db.py` - the four tables: `runs`, `actions`, `trace_events`,
  `documents` (seeded policy text).
- `app/auth.py` - loads `auth.json` once; tenant/role come only from the
  bearer token, never from the request body.
- `app/retrieval.py` - deterministic keyword routing (payment_id present ->
  payout-policy; "bank"/"account" -> account-policy; "fee"/"charge"/etc ->
  fees-policy; otherwise no evidence at all) against the seeded `documents`
  table, filtered to `status=active, authority=policy` only.
- `app/llm.py` - the OpenAI-compatible chat-completions client, tool schema,
  and system prompt.
- `app/tools.py` - the only code that talks to the kit gateway's read/write
  tools.
- `app/hashing.py` - canonical JSON + SHA-256 for the action payload hash and
  the run idempotency fingerprint.

## Decisions worth defending out loud

**Why retrieval is deterministic code, not a model decision.** Topic
selection (which policy document applies) is plain keyword matching against
Postgres, not something the model decides. This keeps grounding auditable:
we know exactly which document was handed to the model before it ever
answers, and a prompt-injection attempt inside a document can't change which
document gets retrieved in the first place.

**Why unsupported topics never reach the model.** If no active policy
document matches the topic at all (e.g. "insurance claim policy"), the code
returns `needs_human` directly without a model call. There's nothing to
ground an answer in, so there's nothing for the model to usefully add - and
this guarantees the "invent no facts" requirement rather than hoping the
model refuses correctly every time. This is a deliberate trade-off between
cost/determinism and "always use a live model call"; if you'd rather always
call the model even with empty evidence and rely on the system prompt to
force `needs_human`, that's a one-line change in `worker.py`
(`process_run`) - flag it in your README either way.

**Why the worker, not the model, decides the final payment_status/action.**
After the model calls `get_payment_status`, `_validate_and_clamp_result` in
`worker.py` checks the model's claimed `payment_status` and
`proposed_action` against the *real* tool result and overrides them if they
disagree (e.g. forces `proposed_action: null` for a paid payment even if the
model proposed one). The model supplies the natural-language answer and
picks the citation; your code is the final authority on what's true and
what's allowed to happen.

**Why a citation must be an exact substring of the one document retrieved.**
The model is only ever shown one evidence document per run. A citation
whose `document_id`/`version` doesn't match that document, or whose `quote`
isn't literally contained in its text, is rejected and triggers the single
allowed repair attempt (or failure, if already used). This is what makes
"grounded" a checked property instead of an assumption.

**Why approval is idempotent by payload hash, not by action_id alone.**
`payload_hash` is computed once, when the action is first proposed, over
`{type, tenant_id, payment_id, reason}` - frozen at that moment. Approving
requires the caller to echo back that exact hash. A tampered or stale hash
is rejected (409) even if the action_id is right. Concurrent duplicate
approvals of the *same already-approved* action just return the current
action state (200/202) rather than re-approving.

**Why execution retries are safe.** `execute_action` retries
`create_followup` up to 5 times with backoff on transient errors (including
the deliberate "commit then disconnect" fault). This is safe only because
the idempotency key and payload are both frozen before the first attempt:
the gateway returns the *same* receipt for a retried call with the same key
and payload, so retrying never creates a second follow-up.

**Why `make seed` upserts into Postgres instead of your app reading
`documents.json` directly at request time.** `payments.json` is intentionally
never read by the app directly - the kit gateway is the only path to
payment data, which forces every payment lookup through the same
tenant-scoping code path. `documents.json` is different: it's genuinely our
own application's durable state (an indexed, queryable store), so it's
seeded into Postgres once via `make seed` (idempotent upsert on
`(tenant_id, document_id, version)`), and retrieval queries the database
from then on.

## Known gaps / what to do next if you have time

- `evaluate.py`'s scoring is a proxy (see its own docstring) - you still need
  to manually read at least three real-model runs' answers and evidence for
  the assessment's "inspect at least three answers" requirement.
- No admin fault-injection tests are included yet (`invalid_json_once`,
  `rate_limit_once`, `unknown_tool`, `foreign_tenant`, `loop`,
  `commit_then_disconnect` via `/__admin/config`) beyond what the approval
  test exercises implicitly. Worth adding explicit tests that set each fault
  and assert the run fails safely (for model faults) or still succeeds
  without a duplicate effect (for the write fault).
- The "optional depth" sections (concurrency demo with two workers, a
  review-experience UI, cost accounting, etc.) are not attempted here -
  intentionally, since core correctness should come first.
