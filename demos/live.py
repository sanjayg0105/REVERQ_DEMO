"""Courier services as real HTTP servers: real timeouts and late requests."""
import json, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from core import engine as e

class Courier:
    def __init__(self, fault=None):
        self.booked, self.void, lock, me = set(), set(), threading.Lock(), self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                verb, key = self.path.strip("/").split("/")
                if verb == "status" and fault == "status_down": return self.reply(503)
                if verb == "book":
                    if fault in ("delayed", "dropped", "status_down"): time.sleep(.6)
                    if fault != "dropped":
                        with lock:
                            if key not in me.void: me.booked.add(key)
                    if fault == "reply_lost": time.sleep(.6)
                if verb == "void":
                    with lock: me.void.add(key)
                self.reply(200, {"booked": key in me.booked})
            def reply(self, code, body=None):
                try:
                    self.send_response(code); self.end_headers()
                    self.wfile.write(json.dumps(body).encode())
                except OSError: pass       # the client already gave up
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
    def call(self, verb, key="ORD-1"):
        url = f"http://127.0.0.1:{self.server.server_port}/{verb}/{key}"
        with urllib.request.urlopen(urllib.request.Request(url, method="POST"), timeout=.2) as r:
            return json.load(r)

def blind(a, b):
    try: a.call("book")
    except OSError: b.call("book")
    return "completed"

def check_only(a, b):
    try: a.call("book")
    except OSError:
        try: booked = a.call("status")["booked"]
        except OSError: return "escalated"
        if not booked: b.call("book")
    return "completed"

def reverq(a, b):
    try: a.call("book"); return "completed"
    except OSError: pass
    try:
        a.call("void")                      # first: nothing can be booked after this
        booked = a.call("status")["booked"]  # so this answer is final
    except OSError: return "escalated"
    chosen = e.plan(e.new_case(booked=booked))["valid"][0]["name"]
    if chosen.startswith("B"): b.call("book")
    return "completed"

def run(strategy, fault):
    a, b = Courier(fault), Courier()
    outcome = strategy(a, b)
    time.sleep(.9)                           # let late requests arrive
    n = len(a.booked) + len(b.booked)
    for c in (a, b): c.server.shutdown(); c.server.server_close()
    return outcome, n

if __name__ == "__main__":
    for fault in ("reply_lost", "delayed", "dropped", "status_down"):
        for s in (blind, check_only, reverq):
            outcome, n = run(s, fault)
            print(f"{fault:12} {s.__name__:11} {outcome:10} bookings={n}")
