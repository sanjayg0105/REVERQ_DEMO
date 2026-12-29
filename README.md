# REVERQ — Transaction Recovery Console

**Recover safely. Explain clearly. Verify the result.**

REVERQ is a rule-based transaction recovery demo built with **Python, FastAPI, SQLite, NetworkX, and plain HTML/CSS/JS** (zero external CDNs, zero extra runtime dependencies). Payment, inventory, courier, and notification services are simulated via dedicated adapters in `core/adapters.py`.

## Quick Start

```bash
pip install -r requirements.txt
pytest -v
python -m demos.compare      # Blind retry vs fixed rollback vs REVERQ
python -m demos.live         # Real local HTTP timeout / late-request faults
python -m demos.sweep        # Exhaustive 256-scenario fault sweep (unsafe=0)
python -m core.robust       # Weight robustness across 10,000 random weight vectors
python -m core.generic      # Generic workflow planner (order + travel + benchmark)
uvicorn app:app        # Open http://127.0.0.1:8000
```

Requires Python 3.9+. Delete `reverq.db` to reset persisted demo history.

## 3-Minute Hackathon Demo Script

1. **0:00 – 0:30 · Problem & Lost-Reply Race**
   - Open `http://127.0.0.1:8000` → click **Lost-Reply Race** → **Run lost-reply race**.
   - Show side by side: *Blind retry* creates **2 bookings** (`RULES FAIL`), while *REVERQ* checks status, confirms the existing booking, and finishes with **1 booking** (`ALL 5 RULES PASS`).

2. **0:30 – 1:15 · Dependency Graph, Simulation & Close Call**
   - Switch to **Recovery Console** → click **Inject delivery timeout**.
   - Point out live counters (`Charges=1, Refunds=0, Bookings=0, Reserved stock=1`), the 6-node SVG dependency graph (`COMPENSABLE`, `PIVOT`, `RETRYABLE`), and the close-call banner (`B: Switch courier = 2.60` vs `A: Retry = 2.95`, margin `0.35 < 0.50`).
   - Expand **What-if weight sliders**, drag **Loss (L)** up to show the ranking flip to `A: Retry` (explicitly labeled *what-if view only* — hard rules and backend weights never change), then click **Reset to report weights**.
   - Click **Approve** on **B: Switch courier** → verify `completed`, `Bookings=1`, `Notify=SUCCESS`, and all 5 consistency rules passing.

3. **1:15 – 2:10 · Crash & Resume (Mid-Recovery Persistence)**
   - Click **Inject delivery timeout** → click **Kill engine (crash demo)** → approve **C: Refund**.
   - Point out the inline error banner (no browser `alert()`), automatic reload from SQLite (`Reserved stock=0, Refunds=0`), `Saved intent: C: Refund` badge, and **Resume recovery** button.
   - Refresh the browser page to prove persistence, then click **Resume recovery** → order finishes `compensated` with `Refunds=1` and all 5 rules passing.

4. **2:10 – 2:50 · Safe Refusal & Escalation**
   - Check **Status unavailable** → **Inject delivery timeout**: immediately `escalated` with owner (`oncall-sre`), UTC deadline, and alert. Nothing is refunded or rebooked.
   - Expand **Advanced PDF safeguards (Phase 3)** and show **Pending request cannot be voided** (escalates with alert) or **External drift before action** (aborts on pre-action recheck).

5. **2:50 – 3:00 · Verification Proof**
   - Run `pytest -v` (`36 passed`) and `python -m demos.sweep` (`scenarios=256 runs=208 unsafe=0`).

## API Endpoints

- `GET /` — Recovery console UI (cwd-safe path)
- `GET /orders` — List recent persisted cases
- `GET /orders/{oid}` — Load full order view (`404` for unknown order)
- `POST /orders` — Inject delivery timeout with validated flags (`422` on invalid input)
- `POST /orders/{oid}/approve` — Execute approved plan (`404` unknown, `409` conflict/crash)
- `POST /orders/{oid}/resume` — Resume saved intent with same idempotency keys
- `POST /orders/{oid}/kill` — Arm simulated crash for next action
- `POST /race` — Live side-by-side Blind Retry vs REVERQ comparison

## Scope & Roadmap Limitations

- **Simulated services:** Payment, inventory, courier, and notification adapters (`core/adapters.py`) are deterministic simulations; no live Stripe/courier integrations exist.
- **Database:** SQLite is used for zero-setup portability; **PostgreSQL** remains a roadmap item.
- **No auth/RBAC:** Authentication, role permissions, and historical ML weight tuning are not implemented in this hackathon prototype.
- See `docs/CHECKLIST.md` for the full PDF-to-code mapping and conflict notes.
