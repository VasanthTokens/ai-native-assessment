import time
import uuid

import httpx
import pytest

BASE_URL = "http://api:8090"


@pytest.fixture(scope="session", autouse=True)
def _wait_for_api():
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{BASE_URL}/healthz", timeout=2)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise RuntimeError("api did not become healthy in time")


def call(method, path, token=None, json=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(timeout=15) as client:
        r = client.request(method, f"{BASE_URL}{path}", headers=headers, json=json)
    body = {}
    try:
        body = r.json()
    except ValueError:
        pass
    return r.status_code, body


def wait_terminal(token, run_id, seconds=180):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        status, body = call("GET", f"/v1/runs/{run_id}", token=token)
        if status == 200 and body.get("status") in ("succeeded", "failed"):
            return body
        time.sleep(0.3)
    raise AssertionError(f"run {run_id} did not reach a terminal status in time")


def new_request_id():
    return "test-" + uuid.uuid4().hex
