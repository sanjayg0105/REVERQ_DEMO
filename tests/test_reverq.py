import pytest
from core import engine as e

@pytest.fixture
def s(tmp_path): return e.Store(str(tmp_path / "t.db"))
def make(s, **f):
    c = e.new_case(**f); s.save(c); return c
def best(c): return e.plan(c)["valid"][0]["name"]

def test_report_scores(s):
    assert [p["score"] for p in e.plan(make(s))["valid"]] == [2.6, 2.95, 5.0]
def test_t1_existing_booking(s):
    c = make(s, booked=True); r = e.execute(s, c["id"], best(c))
    assert r["state"] == "completed" and len(r["world"]["bookings"]) == 1
def test_t2_refund_fails_once(s):
    c = make(s, refund_fails=1); r = e.execute(s, c["id"], "C: Refund")
    assert r["state"] == "compensated" and r["world"]["refunds"] == 1
def test_t3_crash_and_resume(s):
    c = make(s, crash=True)
    with pytest.raises(e.Crash): e.execute(s, c["id"], "C: Refund")
    r = e.execute(s, c["id"], "C: Refund")
    assert r["state"] == "compensated" and r["world"]["refunds"] == 1
def test_t4_status_unknown(s):
    c = e.open_case(s, status_down=True)
    assert c["state"] == "escalated" and not e.plan(c)["valid"]
    with pytest.raises(e.Refused): e.execute(s, c["id"], "C: Refund")
    assert s.load(c["id"])["world"]["refunds"] == 0
def test_t5_healthy_courier(s):
    p = e.plan(make(s, healthy=True))["valid"][0]
    assert p["name"] == "A: Retry" and p["score"] == 1.5
def test_t6_deadline(s):
    assert best(make(s, perishable=True, second_courier=False)) == "C: Refund"
def test_t7_two_workers(s):
    c = make(s); assert s.lease(c["id"], "w1")
    with pytest.raises(e.Refused): e.execute(s, c["id"], "B: Switch courier", "w2")
def test_t8_refund_cannot_complete(s):
    c = make(s, refund_broken=True); r = e.execute(s, c["id"], "C: Refund")
    assert r["state"] == "escalated" and not all(e.verify(r["world"]).values())
def test_rules_catch_bad_states():
    w = e.new_case()["world"]                     # paid, stock held, no delivery
    assert not e.verify(w)["completion"]
    assert not e.verify({**w, "refunds": 1})["stock"]
    assert not e.verify({**w, "bookings": ["a", "b"]})["delivery"]
