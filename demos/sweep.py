"""Run every valid plan under every combination of eight fault switches."""
import itertools
from core import engine as e
KEYS = "healthy perishable second_courier booked status_down refund_broken refund_fails crash".split()

def sweep():
    real_sleep, e.time.sleep = e.time.sleep, lambda _: None
    scenarios = runs = unsafe = 0
    try:
        for bits in itertools.product([False, True], repeat=len(KEYS)):
            flags = dict(zip(KEYS, bits)); flags["refund_fails"] = int(flags["refund_fails"])
            s = e.Store(":memory:"); scenarios += 1
            for p in e.plan(e.new_case(**flags))["valid"]:
                c = e.open_case(s, **flags)
                try: r = e.execute(s, c["id"], p["name"])
                except e.Crash: r = e.execute(s, c["id"], p["name"])
                w = r["world"]; runs += 1
                closed_badly = r["state"] != "escalated" and not all(e.verify(w).values())
                unsafe += len(w["bookings"]) > 1 or w["refunds"] > 1 or closed_badly
    finally: e.time.sleep = real_sleep
    return scenarios, runs, unsafe

if __name__ == "__main__": print("scenarios=%d runs=%d unsafe=%d" % sweep())
