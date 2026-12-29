import concurrent.futures
import pytest
from fastapi.testclient import TestClient

import app as reverq_app
from core import engine as e


@pytest.fixture
def api(tmp_path, monkeypatch):
    db_path = str(tmp_path / "api.db")
    monkeypatch.setattr(reverq_app, "store", e.Store(db_path))
    client = TestClient(reverq_app.app, raise_server_exceptions=False)
    return client, db_path


def test_home_serves_html_from_any_cwd(api, tmp_path, monkeypatch):
    client, _ = api
    monkeypatch.chdir(tmp_path)
    r = client.get("/")
    assert r.status_code == 200
    assert "REVERQ — Transaction Recovery Console" in r.text


def test_create_persists_and_completes(api):
    client, db_path = api
    r = client.post("/orders", json={})
    assert r.status_code == 200
    body = r.json()
    oid = body["id"]
    assert body["state"] == "open"
    assert [p["name"] for p in body["plans"]["valid"]] == [
        "B: Switch courier",
        "A: Retry",
        "C: Refund",
    ]
    assert all(isinstance(p["wins"], int) for p in body["plans"]["valid"])

    # Verify persistence via an independent Store connection.
    reopened = e.Store(db_path)
    assert reopened.load(oid)["state"] == "open"
    assert len(reopened.history(oid)) == 1

    r2 = client.post(f"/orders/{oid}/approve", json={"plan": "B: Switch courier"})
    assert r2.status_code == 200
    done = r2.json()
    assert done["state"] == "completed"
    assert all(done["checks"].values())
    assert reopened.load(oid)["state"] == "completed"
    assert any("verified: completed" in entry for entry in reopened.history(oid))

    # Idempotent repeat approve on completed order.
    r3 = client.post(f"/orders/{oid}/approve", json={"plan": "B: Switch courier"})
    assert r3.status_code == 200
    assert r3.json()["state"] == "completed"


def test_unknown_order_returns_404(api):
    client, _ = api
    r = client.post("/orders/ORD-NOPE/approve", json={"plan": "B: Switch courier"})
    assert r.status_code == 404
    assert r.json()["detail"] == "unknown order"


def test_invalid_order_flags_rejected_with_422(api):
    client, _ = api
    assert client.post("/orders", json={"refund_fails": "not-an-int"}).status_code == 422
    assert client.post("/orders", json={"refund_fails": -1}).status_code == 422


def test_invalid_plan_and_lease_conflict_return_409(api):
    client, _ = api
    oid = client.post("/orders", json={}).json()["id"]

    bad_plan = client.post(f"/orders/{oid}/approve", json={"plan": "Does not exist"})
    assert bad_plan.status_code == 409
    assert bad_plan.json()["detail"] == "plan is not valid for the current state"

    assert reverq_app.store.lease(oid, "other-worker")
    leased = client.post(f"/orders/{oid}/approve", json={"plan": "B: Switch courier"})
    assert leased.status_code == 409
    assert leased.json()["detail"] == "another worker holds this order"


def test_status_down_and_crash_resume_via_api(api):
    client, _ = api
    esc = client.post("/orders", json={"status_down": True}).json()
    assert esc["state"] == "escalated"
    assert esc["plans"]["valid"] == []
    r = client.post(f"/orders/{esc['id']}/approve", json={"plan": "C: Refund"})
    assert r.status_code == 409

    crash = client.post("/orders", json={"crash": True}).json()
    r1 = client.post(f"/orders/{crash['id']}/approve", json={"plan": "C: Refund"})
    assert r1.status_code == 409
    assert "stopped" in r1.json()["detail"]

    r2 = client.post(f"/orders/{crash['id']}/approve", json={"plan": "C: Refund"})
    assert r2.status_code == 200
    assert r2.json()["state"] == "compensated"
    assert r2.json()["world"]["refunds"] == 1


def test_negative_refund_fails_in_engine_does_not_loop():
    case = e.new_case(refund_fails=-1)
    e.call(case, "refund", "k1")
    assert case["world"]["refunds"] == 1


def test_store_thread_safety(tmp_path):
    store = e.Store(str(tmp_path / "concurrent.db"))
    ids = []
    for _ in range(20):
        c = e.open_case(store)
        ids.append(c["id"])

    def work(oid):
        e.execute(store, oid, "B: Switch courier", worker=oid)
        return store.load(oid)["state"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(work, ids))
    assert results == ["completed"] * len(ids)
