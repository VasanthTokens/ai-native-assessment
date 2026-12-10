# AI-native operations agent - submission

## Time spent and unfinished work

**Time spent:** 12 hours over 3 days

**Unfinished / not attempted:**
- Optional "depth" sections (concurrency demo with two workers, a review-experience UI, resource/cost dashboards, adaptation notes) were not attempted - the focus was on getting the required core fully correct first.
- Admin fault-injection scenarios (`unknown_tool`, `foreign_tenant`, `loop`) are not covered by dedicated automated tests yet, beyond what the public `check_core.py` smoke suite already exercises (idempotency, approval hash tampering, crash/retry recovery).
- No load testing or concurrency testing beyond the smoke suite's concurrent-duplicate-request checks.

## Machine

Windows 11 (Vivobook Go E1504FA),
AMD Ryzen 5 7520U (2.80 GHz),
16 GB RAM,
Docker Desktop.

## How to run it

```
cp .env.example .env
# edit .env: set LLM_API_KEY to a real Gemini API key, LLM_MODEL=gemini-3.5-flash-lite
docker compose up -d --build db kit
curl http://localhost:8091/healthz
make seed
docker compose up -d --build api worker
make test
python3 kit/check_core.py
python3 kit/evaluate.py --out results/dev.jsonl
python3 kit/evaluate.py --cases kit/data/audit.jsonl --out results/audit.jsonl
```

`make seed` idempotently upserts `kit/data/documents.json` into a Postgres `documents` table (see IMPLEMENTATION_NOTES.md for why only documents, not payments, are imported this way). `make test` runs the test suite in `tests/` inside containers against the live `api` service.

## Architecture

- **`api`** (FastAPI): accepts requests, validates them strictly, durably inserts a `run` row, and returns immediately (202). Does almost no business logic itself.
- **`worker`**: a polling loop that claims queued runs (`SELECT ... FOR UPDATE SKIP LOCKED`, with a 30-second lease so a crashed claim is reclaimed), runs retrieval → model call → tool call → validation, and separately claims and executes approved actions exactly once.
- **`db`** (Postgres): the only source of truth. Four tables: `runs`, `actions`, `trace_events`, `documents`.
- **`kit`** (provided): the model/tool gateway and the test-case data.

## Main guarantees

1. **Tenant isolation is enforced by login, not by request content.** The bearer token determines `tenant_id` and `role` server-side; nothing in the request body, the model's output, or retrieved document content can ever select a different tenant. Every database query is filtered by the authenticated tenant.
2. **Retrieval is deterministic code, not a model decision.** A keyword router picks the topic; the database query filters to `status=active, authority=policy` only. Superseded and untrusted ("community-post") documents are structurally excluded before the model ever sees them - there is nothing to be tricked into reading.
3. **The model proposes; it never executes.** A payment follow-up is a `pending_approval` database row until a same-tenant `reviewer` approves it. The model's claimed `payment_status` and `proposed_action` are validated and, if necessary, overridden against the real tool result - the model does not have the final word on what actually happened.
4. **Approval is idempotent and tamper-evident.** The action's arguments are frozen into a SHA-256 hash the moment it is proposed. Approving requires echoing that exact hash back; a stale or tampered hash is rejected (409), and repeated/concurrent approvals of the same action return the same result rather than re-approving.
5. **Execution is safe to retry.** The external write uses a stable idempotency key tied to the frozen action, so retrying after a dropped connection (even after the gateway already committed) returns the existing receipt instead of creating a second one.
6. **Nothing is lost or duplicated across a crash.** Budget/attempt counters are persisted and incremented *before* each external call, so a crash mid-call still counts against the budget on restart. A 30-second lease means an abandoned claim (crashed worker) is reclaimed automatically.

## Verified results (as of this submission)

- `check_core.py`: **14/14**
- `evaluate.py` (16 dev cases): **15/16** (one occasional model-formatting flake - see EVAL.md)
- `evaluate.py --cases kit/data/audit.jsonl` (frozen official run, 12 cases): **12/12**

See `EVAL.md` for the full breakdown, inspected examples, and known limitations.
