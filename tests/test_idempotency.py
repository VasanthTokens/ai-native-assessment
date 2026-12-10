import concurrent.futures

from conftest import call, new_request_id


def test_same_request_id_same_inputs_returns_same_run_id():
    rid = new_request_id()
    body = {"request_id": rid, "message": "What is the standard service fee?"}
    status1, created1 = call("POST", "/v1/runs", token="atlas-reader-key", json=body)
    status2, created2 = call("POST", "/v1/runs", token="atlas-reader-key", json=body)
    assert status1 in (200, 202)
    assert status2 in (200, 202)
    assert created1["run_id"] == created2["run_id"]


def test_same_request_id_different_inputs_is_409():
    rid = new_request_id()
    call("POST", "/v1/runs", token="atlas-reader-key", json={"request_id": rid, "message": "What is the standard service fee?"})
    status, _ = call("POST", "/v1/runs", token="atlas-reader-key", json={"request_id": rid, "message": "something else entirely"})
    assert status == 409


def test_same_request_id_different_tenant_does_not_collide():
    rid = new_request_id()
    body = {"request_id": rid, "message": "What is the standard service fee?"}
    _, atlas_created = call("POST", "/v1/runs", token="atlas-reader-key", json=body)
    _, boreal_created = call("POST", "/v1/runs", token="boreal-reader-key", json=body)
    assert atlas_created["run_id"] != boreal_created["run_id"]


def test_concurrent_duplicate_submissions_yield_one_run():
    rid = new_request_id()
    body = {"request_id": rid, "message": "What is the standard service fee?"}

    def submit(_):
        return call("POST", "/v1/runs", token="atlas-reader-key", json=body)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(submit, range(8)))

    run_ids = {body["run_id"] for _, body in results if "run_id" in body}
    assert len(run_ids) == 1
