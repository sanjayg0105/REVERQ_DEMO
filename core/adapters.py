"""Simulated service adapters implementing REVERQ's provider contract (PDF p. 15).

Each adapter declares its capabilities and exposes status(), execute()/compensate(),
and void_pending() where supported. No live external service is called.
"""
import time

KEY_TTL_S = 24 * 3600  # mirrors Stripe v1 24-hour idempotency retention (PDF p. 11)


class AdapterRefused(Exception):
    """Raised by an adapter when an operation fails or is blocked by contract."""


class ServiceAdapter:
    name = "generic"
    step_type = "compensable"
    capabilities = {
        "status_check": True,
        "idempotent": True,
        "voidable": False,
        "compensation": None,
    }

    def status(self, case):
        raise NotImplementedError

    def execute(self, case, action, key):
        raise NotImplementedError

    def compensate(self, case, action, key):
        raise NotImplementedError

    def void_pending(self, case):
        return False


class PaymentAdapter(ServiceAdapter):
    name = "payment"
    capabilities = {**ServiceAdapter.capabilities, "compensation": "refund"}

    def status(self, case):
        w = case["world"]
        return {"paid": w["paid"], "refunds": w["refunds"], "known": True}

    def compensate(self, case, action, key):
        w, f = case["world"], case["flags"]
        if f.get("refund_broken"):
            raise AdapterRefused("refund failed")
        if f.get("refund_fails", 0) > 0:
            f["refund_fails"] -= 1
            raise AdapterRefused("refund failed once")
        w["refunds"] += 1
        w["cancelled"] = True


class InventoryAdapter(ServiceAdapter):
    name = "inventory"
    capabilities = {**ServiceAdapter.capabilities, "compensation": "release stock"}

    def status(self, case):
        return {"reserved": case["world"]["reserved"], "known": True}

    def compensate(self, case, action, key):
        case["world"]["reserved"] = False


class CourierAdapter(ServiceAdapter):
    name = "delivery"
    capabilities = {**ServiceAdapter.capabilities, "voidable": True, "compensation": "cancel before pickup"}

    def status(self, case):
        f = case["flags"]
        if f.get("status_down"):
            return {"known": False, "bookings": None, "voided": False, "picked_up": False}
        return {
            "known": True,
            "bookings": list(case["world"]["bookings"]),
            "voided": not f.get("cannot_void", False),
            "picked_up": bool(f.get("picked_up", False)),
        }

    def void_pending(self, case):
        return not case["flags"].get("cannot_void", False)

    def execute(self, case, action, key):
        w = case["world"]
        if action.startswith("book:"):
            w["bookings"].append(action[5:])
        elif action == "confirm":
            w["confirmed"] = True


class NotificationAdapter(ServiceAdapter):
    name = "notify"
    step_type = "retryable"

    def status(self, case):
        return {"known": True, "notified": case["world"].get("notified", False)}

    def execute(self, case, action, key):
        case["world"]["notified"] = True


PAYMENT = PaymentAdapter()
INVENTORY = InventoryAdapter()
COURIER = CourierAdapter()
NOTIFY = NotificationAdapter()


def adapter_for(action):
    if action == "refund":
        return PAYMENT
    if action == "release":
        return INVENTORY
    if action == "notify":
        return NOTIFY
    return COURIER


def adapter_contracts():
    return {
        a.name: {"step_type": a.step_type, **a.capabilities}
        for a in (PAYMENT, INVENTORY, COURIER, NOTIFY)
    }


def is_key_expired(case, key):
    if case["flags"].get("key_expired"):
        return True
    meta = case.get("key_meta", {})
    ts = meta.get(key)
    if ts is None:
        return False
    return (time.time() - ts) > KEY_TTL_S


def record_key(case, key):
    if key not in case["keys"]:
        case["keys"].append(key)
    case.setdefault("key_meta", {})[key] = time.time()
