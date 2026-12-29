"""A planner driven only by a workflow definition: no step names in its logic."""
import json, random, time
import networkx as nx

def step(needs, undo, *providers): return {"needs": needs, "undo": undo, "providers": providers}
ORDER = {"payment": step([], "refund", "bank"), "inventory": step([], "release stock", "store"),
         "delivery": step(["payment", "inventory"], "cancel delivery", "courier-1", "courier-2"),
         "confirm": step(["delivery"], None, "shop")}
TRAVEL = {"payment": step([], "refund", "bank"), "flight": step(["payment"], "cancel flight", "air"),
          "hotel": step(["payment"], "cancel hotel", "hotel-1", "hotel-2"),
          "itinerary": step(["flight", "hotel"], None, "mail")}

def plan(wf, done, failed, down=(), irreversible=()):
    graph = nx.DiGraph([(d, s) for s, v in wf.items() for d in v["needs"]])
    graph.add_nodes_from(wf)
    order = list(nx.lexicographical_topological_sort(graph))   # rejects cycles
    done, plans, rejected = set(done), {}, {}
    for p in wf[failed]["providers"]:                          # forward recovery
        name = f"continue with {p}"
        if p in down: rejected[name] = "provider unavailable"
        else: plans[name] = [f"{s} via {p if s == failed else wf[s]['providers'][0]}"
                             for s in order if s not in done]
    locked = [s for s in order if s in done and (s in irreversible or not wf[s]["undo"])]
    if locked: rejected["compensate"] = "cannot undo " + ", ".join(locked)
    else: plans["compensate"] = [wf[s]["undo"] for s in reversed(order) if s in done]
    return {"plans": plans, "rejected": rejected, "escalate": not plans}

CASES = [("Order: courier-1 down", ORDER, ["payment", "inventory"], "delivery", ["courier-1"], []),
         ("Travel: hotel-1 down", TRAVEL, ["payment", "flight"], "hotel", ["hotel-1"], []),
         ("Travel: no hotel", TRAVEL, ["payment", "flight"], "hotel", ["hotel-1", "hotel-2"], []),
         ("Travel: no hotel, fixed flight", TRAVEL, ["payment", "flight"], "hotel", ["hotel-1", "hotel-2"], ["flight"])]

def bench(n):
    r = random.Random(1)
    wf = {f"s{i}": step([f"s{r.randrange(i)}" for _ in range(min(i, 2))], "undo", "a", "b") for i in range(n)}
    start = time.perf_counter()
    plan(wf, [f"s{i}" for i in range(n - 1)], f"s{n-1}", ["a"])
    return round((time.perf_counter() - start) * 1000, 1)

if __name__ == "__main__":
    out = [(c[0], (r := plan(*c[1:]))["plans"], r["rejected"]) for c in CASES]
    print(json.dumps({"cases": out, "bench": {n: bench(n) for n in (10, 100, 1000, 5000)}}, indent=1))
