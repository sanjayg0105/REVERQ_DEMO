"""Measured comparison with two deliberately simple baselines."""
from core import engine as e
import tempfile, os
def baseline(case, actions):
    for i, a in enumerate(actions):
        try: e.call(case, a, f"base-{i}")      # new key, no status check, no retry
        except e.Refused: pass
    return case["world"]
def reverq(plan, **flags):
    s = e.Store(os.path.join(tempfile.mkdtemp(), "c.db")); c = e.new_case(**flags); s.save(c)
    return e.execute(s, c["id"], plan or e.plan(c)["valid"][0]["name"])["world"]
def show(w): return f'bookings={len(w["bookings"])} refunds={w["refunds"]} rules={"PASS" if all(e.verify(w).values()) else "FAIL"}'
for title, flags, plan in [("Reply lost after booking", {"booked": True}, None), ("Refund fails once", {"refund_fails": 1}, "C: Refund")]:
    retry = e.compensation_order() if plan else ["book:courier-1", "confirm"]
    print(title)
    print("  Blind retry/one-shot:", show(baseline(e.new_case(**flags), retry)))
    print("  Fixed rollback      :", show(baseline(e.new_case(**flags), e.compensation_order())))
    print("  REVERQ              :", show(reverq(plan, **flags)))
