import pytest
from fastapi.testclient import TestClient

from core import adapters
import app as reverq_app
from core import engine as e


@pytest.fixture
def api(tmp_path, monkeypatch):
    db_path = str(tmp_path / "p3.db")
    monkeypatch.setattr(reverq_app, "store", e.Store(db_path))
    client = TestClient(reverq_app.app, raise_server_exceptions=False)
    return client, db_path


def test_get_order_and_list_orders(api):
    client, _ = api
    assert client.get("/orders/ORD-MISSING").status_code == 404
    created = client.post("/orders", json={}).json()
    oid = created["id"]
    fetched = client.get(f"/orders/{oid}")
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["id"] == oid
    assert body["counters"] == {"charges": 1, "refunds": 0, "bookings": 0, "reserved_stock": 1}
    assert len(body["graph"]["nodes"]) == 6
    assert {n["id"] for n in body["graph"]["nodes"]} == {"order", "payment", "inventory", "delivery", "confirm", "notify"}
    assert body["weights"] == e.WEIGHTS
    assert set(body["adapters"].keys()) == {"payment", "inventory", "delivery", "notify"}

    listed = client.get("/orders").json()
    assert listed and listed[0]["id"] == oid


def test_kill_and_resume_recovery_api(api):
    client, db_path = api
    oid = client.post("/orders", json={}).json()["id"]
    assert client.post(f"/orders/{oid}/resume").status_code == 409

    killed = client.post(f"/orders/{oid}/kill")
    assert killed.status_code == 200
    assert killed.json()["flags"]["crash"] is True

    r1 = client.post(f"/orders/{oid}/approve", json={"plan": "C: Refund"})
    assert r1.status_code == 409
    assert "stopped" in r1.json()["detail"]

    after_crash = client.get(f"/orders/{oid}").json()
    assert after_crash["intent"]["name"] == "C: Refund"
    assert after_crash["world"]["reserved"] is False
    assert after_crash["world"]["refunds"] == 0

    r2 = client.post(f"/orders/{oid}/resume")
    assert r2.status_code == 200
    done = r2.json()
    assert done["state"] == "compensated"
    assert done["world"]["refunds"] == 1
    assert all(done["checks"].values())
    assert e.Store(db_path).load(oid)["state"] == "compensated"
    assert client.post(f"/orders/{oid}/kill").status_code == 409


def test_race_endpoint_live_comparison(api):
    client, _ = api
    r = client.post("/race")
    assert r.status_code == 200
    data = r.json()
    assert data["blind"]["passed"] is False
    assert len(data["blind"]["world"]["bookings"]) == 2
    assert data["reverq"]["passed"] is True
    assert len(data["reverq"]["world"]["bookings"]) == 1
    assert data["reverq"]["state"] == "completed"


def test_cannot_void_escalates_with_owner_deadline_alert(api):
    client, _ = api
    c = client.post("/orders", json={"cannot_void": True}).json()
    assert c["state"] == "escalated"
    assert c["plans"]["valid"] == []
    assert c["escalation"]["owner"] == e.DEFAULT_OWNER
    assert c["escalation"]["deadline"].endswith("Z")
    assert "ALERT" in c["escalation"]["alert"]
    assert client.post(f"/orders/{c['id']}/approve", json={"plan": "B: Switch courier"}).status_code == 409


def test_picked_up_irreversible_blocks_refund(api):
    client, _ = api
    c = client.post("/orders", json={"picked_up": True}).json()
    assert c["state"] == "open"
    assert c["world"]["bookings"] == ["courier-1"]
    assert [p["name"] for p in c["plans"]["valid"]] == ["Use existing booking"]


def test_key_expired_rechecks_before_retry(tmp_path):
    store = e.Store(str(tmp_path / "exp.db"))
    c = e.open_case(store, key_expired=True)
    r = e.execute(store, c["id"], "B: Switch courier")
    assert r["state"] == "completed"
    assert any("key expired check" in line for line in store.history(c["id"]))


def test_drift_before_action_aborts_and_escalates(tmp_path):
    store = e.Store(str(tmp_path / "drift.db"))
    c = e.open_case(store, drift_before_action=True)
    r = e.execute(store, c["id"], "B: Switch courier")
    assert r["state"] == "escalated"
    assert r["escalation"] is not None
    assert "courier-external" in r["world"]["bookings"]
    assert any("recheck drift" in line for line in store.history(c["id"]))


def test_version_fenced_lease_blocks_stale_write(tmp_path):
    store = e.Store(str(tmp_path / "fence.db"))
    c = e.open_case(store)
    v1 = store.lease(c["id"], "w1")
    assert v1 >= 1
    store.release(c["id"], "w1")
    v2 = store.lease(c["id"], "w2")
    assert v2 > v1
    with pytest.raises(e.Refused, match="stale worker lease version"):
        store.save_fenced(c, "w1", v1)
    store.save_fenced(c, "w2", v2)


def test_completed_order_runs_retryable_notify_and_adapter_contracts(tmp_path):
    store = e.Store(str(tmp_path / "notify.db"))
    c = e.open_case(store)
    r = e.execute(store, c["id"], "B: Switch courier")
    assert r["state"] == "completed"
    assert r["world"]["notified"] is True
    assert adapters.adapter_contracts()["notify"]["step_type"] == "retryable"
