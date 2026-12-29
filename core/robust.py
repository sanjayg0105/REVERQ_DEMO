"""How often does each plan win if the business chose other weights?"""
import json, random
from core import engine as e
_r = random.Random(7)
W = [[v / sum(x) for v in x] for x in ([_r.expovariate(1) for _ in range(4)] for _ in range(10000))]

def shares(valid):
    wins = dict.fromkeys((p["name"] for p in valid), 0)
    for w in W:
        wins[min(valid, key=lambda p: sum(a * p["factors"][k] for a, k in zip(w, "LIFT")))["name"]] += 1
    return {n: c / len(W) for n, c in wins.items()}

if __name__ == "__main__":
    print(json.dumps({k: shares(e.plan(e.new_case(healthy=h))["valid"])
                      for k, h in (("unstable", False), ("healthy", True))}, indent=1))
