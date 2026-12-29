"""REVERQ core: simulated service adapters, planner, simulator, scorer, verifier."""
import copy
import datetime
import json
import sqlite3
import threading
import time
import uuid
import networkx as nx
from core import adapters

WEIGHTS = {"L": .35, "I": .25, "F": .25, "T": .15}
STEPS = nx.DiGraph([
    ("order", "payment"),
    ("order", "inventory"),
    ("payment", "delivery"),
    ("inventory", "delivery"),
    ("delivery", "confirm"),
    ("confirm", "notify"),
])

GRAPH_META = {
    "order":     {"label": "Order created",         "type": "compensable", "undo": "cancel order"},
    "payment":   {"label": "Payment captured",      "type": "compensable", "undo": "refund"},
    "inventory": {"label": "Inventory reserved",    "type": "compensable", "undo": "release stock"},
    "delivery":  {"label": "Delivery booking",      "type": "compensable", "undo": "cancel before pickup"},
    "confirm":   {"label": "Order confirmation",    "type": "pivot",       "undo": None},
    "notify":    {"label": "Customer notification", "type": "retryable",   "undo": None},
}

DEFAULT_OWNER = "oncall-sre"
ESCALATION_SLA_MIN = 30


class Crash(Exception): pass
class Refused(Exception): pass
class NotFound(Refused): pass


class Store:
    def __init__(self, path="reverq.db"):
        self._lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.executescript("""
            create table if not exists cases(
                id text primary key,
                data text,
                owner text,
                lease real default 0,
                version integer default 0
            );
            create table if not exists log(n integer primary key, id text, event text);
        """)
        cols = {r[1] for r in self.db.execute("pragma table_info(cases)")}
        if "version" not in cols:
            self.db.execute("alter table cases add column version integer default 0")

    def save(self, c):
        data = json.dumps(c)
        with self._lock:
            self.db.execute(
                "insert into cases(id,data) values(?,?) on conflict(id) do update set data=?",
                (c["id"], data, data),
            )

    def save_fenced(self, c, worker, version):
        """Write case data only if worker still holds the exact lease fencing version."""
        data = json.dumps(c)
        with self._lock:
            cur = self.db.execute(
                "update cases set data=? where id=? and owner=? and version=?",
                (data, c["id"], worker, version),
            )
            if cur.rowcount != 1:
                raise Refused("stale worker lease version")

    def load(self, i):
        with self._lock:
            row = self.db.execute("select data from cases where id=?", (i,)).fetchone()
        if not row:
            raise NotFound("unknown order")
        return json.loads(row[0])

    def list_recent(self, limit=20):
        with self._lock:
            rows = self.db.execute(
                "select data from cases order by rowid desc limit ?", (limit,)
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def log(self, i, event):
        with self._lock:
            self.db.execute("insert into log(id,event) values(?,?)", (i, event))

    def history(self, i):
        with self._lock:
            return [r[0] for r in self.db.execute("select event from log where id=? order by n", (i,))]

    def lease(self, i, worker):
        """Acquire a time-limited lease and return a monotonic fencing version (or 0/False)."""
        now = time.time()
        with self._lock:
            cur = self.db.execute(
                "update cases set owner=?, lease=?, version=coalesce(version,0)+1 "
                "where id=? and (lease<? or owner=?)",
                (worker, now + 30, i, now, worker),
            )
            if cur.rowcount != 1:
                return 0
            row = self.db.execute("select version from cases where id=?", (i,)).fetchone()
            return row[0] if row else 0

    def release(self, i, worker):
        with self._lock:
            self.db.execute("update cases set lease=0 where id=? and owner=?", (i, worker))


DEFAULTS = dict(
    healthy=False,
    perishable=False,
    second_courier=True,
    booked=False,
    status_down=False,
    refund_fails=0,
    refund_broken=False,
    crash=False,
    cannot_void=False,
    picked_up=False,
    key_expired=False,
    drift_before_action=False,
)


def _escalation_record(case_id, reason, owner=DEFAULT_OWNER, sla_minutes=ESCALATION_SLA_MIN):
    deadline = (
        datetime.datetime.now(datetime.timezone.utc)
        + datetime.timedelta(minutes=sla_minutes)
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {
        "reason": reason,
        "owner": owner,
        "deadline": deadline,
        "alert": f"ALERT [{owner}]: {case_id} escalated — {reason} (due {deadline})",
    }


def _mark_escalated(store, case, reason, owner=DEFAULT_OWNER):
    case["state"] = "escalated"
    esc = _escalation_record(case["id"], reason, owner=owner)
    case["escalation"] = esc
    store.save(case)
    store.log(case["id"], esc["alert"])
    return case


def new_case(**flags):
    """An order whose delivery request has just timed out."""
    f = {**DEFAULTS, **flags}
    return {
        "id": "ORD-" + uuid.uuid4().hex[:6],
        "flags": f,
        "state": "open",
        "keys": [],
        "key_meta": {},
        "escalation": None,
        "world": {
            "paid": 1,
            "refunds": 0,
            "reserved": True,
            "bookings": ["courier-1"] if f["booked"] else [],
            "confirmed": False,
            "cancelled": False,
            "notified": False,
        },
    }


def open_case(store, **flags):
    """Record a timeout. Unconfirmed or unvoidable status is held and escalated at once."""
    c = new_case(**flags)
    reason = event = None
    if c["flags"]["status_down"]:
        reason, event = "delivery status unknown", "status unknown: case held and marked escalated"
    elif c["flags"]["cannot_void"] and not c["world"]["bookings"]:
        reason = "pending delivery request cannot be voided"
        event = "void failed: pending request may still arrive; case held and escalated"
    elif c["flags"]["picked_up"] and not c["world"]["bookings"]:
        c["world"]["bookings"] = ["courier-1"]
    store.save(c)
    store.log(c["id"], "delivery request timed out")
    if reason:
        store.log(c["id"], event)
        _mark_escalated(store, c, reason)
    return c


def call(case, action, key):
    """Simulated provider via service adapter. A repeated key has no second effect."""
    if key in case["keys"]:
        return
    adapter = adapters.adapter_for(action)
    try:
        if action in ("refund", "release"):
            adapter.compensate(case, action, key)
        else:
            adapter.execute(case, action, key)
    except adapters.AdapterRefused as exc:
        raise Refused(str(exc)) from exc
    adapters.record_key(case, key)


def verify(w):
    n, refunded = len(w["bookings"]), w["refunds"] == w["paid"]
    done = w["confirmed"] and not w["refunds"] and w["reserved"] and n == 1
    cancelled = not w["confirmed"] and refunded and not w["reserved"] and n == 0
    return {
        "completion": done or cancelled,
        "money": w["confirmed"] or refunded,
        "stock": not (w["refunds"] and w["reserved"]),
        "delivery": n <= 1,
        "effects": w["refunds"] <= w["paid"],
    }


def compensation_order():
    undo = {"payment": "refund", "inventory": "release"}
    return [undo[s] for s in reversed(list(nx.topological_sort(STEPS))) if s in undo]


def candidates(case):
    if case["world"]["bookings"]:
        return {"Use existing booking": ["confirm"]}
    return {
        "A: Retry": ["book:courier-1", "confirm"],
        "B: Switch courier": ["book:courier-2", "confirm"],
        "C: Refund": compensation_order(),
    }


def factors(name, f):
    """Illustrative inputs: cost in rupees, irreversibility, failure chance, minutes."""
    if name.startswith("A"):
        cost, irr, fail, mins = 50, 2, .2 if f["healthy"] else .6, 10 if f["healthy"] else 40
        if f["perishable"] and not f["healthy"]:
            mins = 360
    elif name.startswith("B"):
        cost, irr, fail, mins = 150, 3, .2, 20
    elif name.startswith("C"):
        cost, irr, fail, mins = 400, 6, .1, 30
    else:
        cost, irr, fail, mins = 0, 0, 0, 5
    return {"L": min(cost / 50, 10), "I": irr, "F": fail * 10, "T": min(mins / 10, 10)}, mins


def plan(case):
    f = case["flags"]
    if f["status_down"]:
        return {"valid": [], "rejected": {"all plans": "delivery status is unknown: hold and escalate"}, "close_call": False}
    if f.get("cannot_void") and not case["world"]["bookings"]:
        return {
            "valid": [],
            "rejected": {"all plans": "pending request cannot be voided: another booking could duplicate delivery"},
            "close_call": False,
        }
    valid, rejected = [], {}
    for name, actions in candidates(case).items():
        fac, mins = factors(name, f)
        if f.get("picked_up") and name.startswith("C"):
            rejected[name] = "parcel already collected (irreversible): seek return instead"
            continue
        if name.startswith("B") and not f["second_courier"]:
            rejected[name] = "no second courier"
            continue
        if f["perishable"] and mins > 120:
            rejected[name] = "misses the delivery deadline"
            continue
        trial = copy.deepcopy(case)  # simulate on a copy, without faults
        trial["flags"].update(refund_fails=0, refund_broken=False, key_expired=False, drift_before_action=False)
        for i, a in enumerate(actions):
            call(trial, a, f"sim-{i}")
        broken = [k for k, ok in verify(trial["world"]).items() if not ok]
        if broken:
            rejected[name] = "breaks: " + ", ".join(broken)
            continue
        score = round(sum(WEIGHTS[k] * fac[k] for k in WEIGHTS) + 1e-9, 2)
        valid.append({"name": name, "actions": actions, "score": score, "factors": fac})
    valid.sort(key=lambda p: p["score"])
    close = len(valid) > 1 and valid[1]["score"] - valid[0]["score"] < .5
    return {"valid": valid, "rejected": rejected, "close_call": close}


def node_states(case):
    """Live state of every node in the PDF dependency graph (p. 7)."""
    w, f = case["world"], case["flags"]
    delivery_state = (
        "unknown" if f.get("status_down")
        else "failed" if (f.get("cannot_void") and not w["bookings"])
        else "success" if w["bookings"]
        else "compensated" if w.get("cancelled") or w["refunds"]
        else "pending"
    )
    order_state = "compensated" if w.get("cancelled") or (w["refunds"] and not w["reserved"]) else "success"
    payment_state = "compensated" if w["refunds"] else "success"
    inventory_state = "compensated" if not w["reserved"] else "success"
    confirm_state = (
        "success" if w["confirmed"]
        else "compensated" if w["refunds"]
        else "blocked"
    )
    notify_state = "success" if w.get("notified") else "pending"
    states = {
        "order": order_state,
        "payment": payment_state,
        "inventory": inventory_state,
        "delivery": delivery_state,
        "confirm": confirm_state,
        "notify": notify_state,
    }
    edges = [[u, v] for u, v in STEPS.edges()]
    nodes = [
        {"id": nid, **GRAPH_META[nid], "state": states[nid]}
        for nid in ("order", "payment", "inventory", "delivery", "confirm", "notify")
    ]
    return {"nodes": nodes, "edges": edges}


def _recheck_before_action(store, case, action, key):
    """Recheck external service state before every action (PDF p. 16, 22, 23)."""
    adapter = adapters.adapter_for(action)
    st = adapter.status(case)
    if not st.get("known", True):
        return False, "external status became unknown before " + action
    if case["flags"].get("drift_before_action") and action.startswith("book:"):
        case["flags"]["drift_before_action"] = False
        case["world"]["bookings"].append("courier-external")
        store.log(case["id"], "recheck drift: unexpected booking courier-external detected before " + action)
        return False, "external state drifted: courier-external already booked"
    if adapters.is_key_expired(case, key):
        store.log(case["id"], f"key expired check for {key}: verified service status before retry")
        if action.startswith("book:") and st.get("bookings"):
            return False, "expired key recheck found existing booking; refusing duplicate"
        if action == "refund" and st.get("refunds", 0) >= case["world"]["paid"]:
            adapters.record_key(case, key)
            store.log(case["id"], f"expired key recheck: refund already settled for {key}")
    return True, None


def execute(store, oid, name, worker="w1"):
    token = store.lease(oid, worker)
    if not token:
        store.load(oid)  # raises NotFound("unknown order") if oid does not exist
        raise Refused("another worker holds this order")
    try:
        case = store.load(oid)
        if case["state"] in ("completed", "compensated"):
            return case
        if case["flags"]["status_down"]:
            raise Refused("status unknown: escalated")
        if case["flags"].get("cannot_void") and not case["world"]["bookings"]:
            raise Refused("pending request cannot be voided: escalated")
        # A saved intent wins after a restart, so recovery never changes course midway.
        intent = case.get("intent")
        if not intent:
            options = plan(case)
            chosen = next((p for p in options["valid"] if p["name"] == name), None)
            if not chosen:
                raise Refused("plan is not valid for the current state")
            intent = case["intent"] = {"name": name, "actions": chosen["actions"]}
            case["state"] = "open"
            store.save_fenced(case, worker, token)
            store.log(oid, "scores: " + ", ".join(f'{p["name"]} = {p["score"]:.2f}' for p in options["valid"]))
            for k, why in options["rejected"].items():
                store.log(oid, f"rejected {k}: {why}")
            store.log(oid, f"approved {name}")
        else:
            store.log(oid, f"resuming saved intent: {intent['name']}")

        for action in intent["actions"]:
            key = f"{oid}:{action}"
            if key not in case["keys"]:
                ok_recheck, why = _recheck_before_action(store, case, action, key)
                if not ok_recheck:
                    _mark_escalated(store, case, why)
                    return case
            for attempt in (1, 2, 3):
                try:
                    store.log(oid, f"intent {action} (attempt {attempt})")
                    call(case, action, key)
                    store.save_fenced(case, worker, token)
                    store.log(oid, f"done {action}")
                    break
                except Refused as e:
                    store.save_fenced(case, worker, token)
                    store.log(oid, str(e))
                    time.sleep(.05 * attempt)
            else:
                _mark_escalated(store, case, f"action {action} failed after 3 attempts")
                return case
            if case["flags"]["crash"]:
                case["flags"]["crash"] = False
                store.save_fenced(case, worker, token)
                store.log(oid, "CRASH: engine stopped during recovery (saved intent preserved)")
                raise Crash("engine stopped during recovery")

        ok = all(verify(store.load(oid)["world"]).values())
        if ok:
            case["state"] = "compensated" if case["world"]["refunds"] else "completed"
            case["escalation"] = None
            if case["state"] == "completed" and not case["world"].get("notified"):
                try:
                    call(case, "notify", f"{oid}:notify")
                    store.log(oid, "done notify (retryable)")
                except Refused as e:
                    store.log(oid, f"notify deferred: {e}")
            store.save_fenced(case, worker, token)
            store.log(oid, "verified: " + case["state"])
        else:
            _mark_escalated(store, case, "post-execution verification failed")
        return case
    finally:
        store.release(oid, worker)


def race_lost_reply():
    """Run a live side-by-side simulation: Blind retry vs REVERQ on a lost reply after booking."""
    # Blind retry: sends book:courier-1 (reply lost, actually succeeded), retries with a new key
    blind = new_case(booked=True)
    blind_log = [
        "initial request book:courier-1 timed out (reply lost; booking actually succeeded)",
        "blind retry skips status check and calls book:courier-2 with a NEW key",
    ]
    call(blind, "book:courier-2", "blind-new-key-1")
    blind_log.append("done book:courier-2 (DUPLICATE BOOKING)")
    blind_checks = verify(blind["world"])

    # REVERQ: checks status first, sees existing booking, confirms without rebooking
    tmp_store = Store(":memory:")
    rq = open_case(tmp_store, booked=True)
    chosen = plan(rq)["valid"][0]["name"]
    rq_done = execute(tmp_store, rq["id"], chosen, worker="race-rq")
    rq_log = tmp_store.history(rq["id"])
    rq_checks = verify(rq_done["world"])

    return {
        "scenario": "Reply lost after courier-1 succeeded",
        "blind": {
            "strategy": "Blind retry",
            "state": "unsafe (duplicate booking)" if not all(blind_checks.values()) else "ok",
            "world": blind["world"],
            "checks": blind_checks,
            "passed": all(blind_checks.values()),
            "log": blind_log,
        },
        "reverq": {
            "strategy": "REVERQ",
            "plan": chosen,
            "state": rq_done["state"],
            "world": rq_done["world"],
            "checks": rq_checks,
            "passed": all(rq_checks.values()),
            "log": rq_log,
        },
    }
