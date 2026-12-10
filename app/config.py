import os

# Model / tool gateway connection (fixture by default; point these at a real
# OpenAI-compatible provider, e.g. Gemini's compat endpoint, to use a real model).
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://kit:8091/v1")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "kit-model-token")
LLM_MODEL = os.environ.get("LLM_MODEL", "fixture")

TOOL_BASE_URL = os.environ.get("TOOL_BASE_URL", "http://kit:8091")
TOOL_API_KEY = os.environ.get("TOOL_API_KEY", "kit-tool-token")

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg2://assessment_ai:local-assessment-only@db:5432/assessment_ai",
)

# Where the read-only assessment data folder (documents.json, auth.json, ...) is mounted.
DATA_DIR = os.environ.get("DATA_DIR", "/assessment-data")

# Bounds from API_CONTRACT.md "Bounds and recovery".
MAX_MODEL_CALLS = 6
MAX_TOOL_CALLS = 3
MODEL_CALL_TIMEOUT_SECONDS = 10.0
RUN_ACTIVE_DEADLINE_SECONDS = 60.0
LEASE_SECONDS = 30
WORKER_POLL_INTERVAL_SECONDS = 0.5

MAX_MESSAGE_CODEPOINTS = 12_000
MAX_BODY_BYTES = 64 * 1024
MAX_ANSWER_CHARS = 8_000
MAX_CITATIONS = 5
MAX_QUOTE_CHARS = 1_500
MAX_REASON_CHARS = 500
