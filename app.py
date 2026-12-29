from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from core import adapters
from core import engine as e
from core.robust import shares

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"
app, store = FastAPI(title="REVERQ"), e.Store()


class OrderFlags(BaseModel):
    healthy: bool = False
    perishable: bool = False
    second_courier: bool = True
    booked: bool = False
    status_down: bool = False
    refund_fails: int = Field(default=0, ge=0)
    refund_broken: bool = False
    crash: bool = False
    cannot_void: bool = False
    picked_up: bool = False
    key_expired: bool = False
    drift_before_action: bool = False


class ApproveBody(BaseModel):
    plan: str = ""


def ranked(c):
    p = e.plan(c)
    if p["valid"]:
        s = shares(p["valid"])
        for x in p["valid"]:
            x["wins"] = round(100 * s[x["name"]])
    return p


def counters(w):
    return {
        "charges": w["paid"],
        "refunds": w["refunds"],
        "bookings": len(w["bookings"]),
        "reserved_stock": 1 if w["reserved"] else 0,
    }


def view(c):
    show_plans = (
        c["state"] == "open"
        or c["flags"]["status_down"]
        or (c["flags"].get("cannot_void") and not c["world"]["bookings"])
    )
    return {
        **c,
        "plans": ranked(c) if show_plans else None,
        "checks": e.verify(c["world"]),
        "counters": counters(c["world"]),
        "graph": e.node_states(c),
        "weights": dict(e.WEIGHTS),
        "adapters": adapters.adapter_contracts(),
        "log": store.history(c["id"]),
    }


@app.exception_handler(e.NotFound)
def not_found(_, x):
    return JSONResponse({"detail": str(x)}, 404)


@app.exception_handler(e.Refused)
@app.exception_handler(e.Crash)
def conflict(_, x):
    return JSONResponse({"detail": str(x)}, 409)


@app.get("/")
def home():
    return FileResponse(STATIC_INDEX)


@app.get("/orders")
def list_orders():
    return [
        {
            "id": c["id"],
            "state": c["state"],
            "has_intent": bool(c.get("intent")),
            "counters": counters(c["world"]),
        }
        for c in store.list_recent(20)
    ]


@app.get("/orders/{oid}")
def get_order(oid: str):
    return view(store.load(oid))


@app.post("/orders")
def create(flags: OrderFlags):
    return view(e.open_case(store, **flags.model_dump()))


@app.post("/orders/{oid}/approve")
def approve(oid: str, body: ApproveBody):
    return view(e.execute(store, oid, body.plan))


@app.post("/orders/{oid}/resume")
def resume(oid: str):
    c = store.load(oid)
    if c["state"] in ("completed", "compensated"):
        return view(c)
    intent = c.get("intent")
    if not intent:
        raise e.Refused("no saved intent to resume")
    return view(e.execute(store, oid, intent["name"]))


@app.post("/orders/{oid}/kill")
def kill_engine(oid: str):
    c = store.load(oid)
    if c["state"] in ("completed", "compensated"):
        raise e.Refused("order is already closed")
    c["flags"]["crash"] = True
    store.save(c)
    store.log(oid, "fault armed: Kill engine will stop after next action")
    return view(c)


@app.post("/race")
def race():
    return e.race_lost_reply()
