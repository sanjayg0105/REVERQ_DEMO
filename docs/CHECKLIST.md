# REVERQ Implementation Checklist (vs. `REVERQ_OpenVerse26_Round2.pdf`)

Baseline backup: `C:\Users\dksan\Downloads\reverq_code (1)\reverq_backup`  
Baseline `pytest -v` before this pass: **27 passed, 1 warning in 8.78s** (original 19 tests + 8 API/validation/thread-safety tests added in prior audit).

Status legend:
- **working** — implemented and verified in code + tests
- **simulated** — implemented as a deterministic simulation (no live payment/courier network)
- **not built** — roadmap / deferred item

| PDF Concept | Page(s) | Initial Status | Target Status | Notes |
| :--- | :---: | :---: | :---: | :--- |
| Dependency graph model (NetworkX) | 7, 13, 14 | working | working | Order→Payment, Order→Inventory, Payment/Inventory→Delivery, Delivery→Confirm |
| Customer notification step (RETRYABLE) | 7, 20 | not built | simulated | Added to graph & executed safely after pivot (Confirm); retryable without blocking money/stock |
| Order cancel step in Plan C | 7, 8 | not built | simulated | Added as `cancelled` flag in simulated world / `cancel` action in compensation or noted cleanly |
| Compensable / Pivot / Retryable node types | 4, 7 | not built | working | Exposed on every graph node in API & live UI dependency graph |
| Three states per call (success / failed / unknown) | 3, 7 | simulated | simulated | `status_down` models unknown; explicit node states shown in graph |
| Unknown status holds & escalates (no refund/rebook) | 3, 6, 10, 18 | working | working | Blocks all plans, holds case as `escalated` |
| Pending request voiding (`cannot_void`) | 10, 15, 20 | not built (in `engine.py`) | simulated | In `engine.py` & UI: blocks switching to another courier and escalates when pending request cannot be voided; also demonstrated in `live.py` |
| What-If simulation on deep copy | 5, 6, 8, 13, 14 | working | working | Runs on `copy.deepcopy(case)` with faults cleared |
| Weighted risk scoring (`L=0.35, I=0.25, F=0.25, T=0.15`) | 8, 9, 17 | working | working | Exact scores: unstable `B=2.60, A=2.95, C=5.00`; healthy `A=1.50` |
| Weight robustness shares (`robust.py`) | 9 | working | working | Monte Carlo across 10,000 weight vectors |
| What-if weight sliders (UI only, policy preserved) | 9 | not built | working | Client-side recalculation of display scores & winner only; never bypasses hard rules or alters execution weights |
| Close-call rule (`margin < 0.50`) | 9, 17 | working | working | Highlighted in UI and API (`close_call: true`) |
| Page 10 conditional outcomes (6 scenarios) | 10, 18 | partial (5/6) | working | All 6 including `cannot_void` verified in tests & UI |
| Five consistency rules (`completion, money, stock, delivery, effects`) | 11, 17, 19 | working | working | Checked after simulation and post-execution reload |
| Human-in-the-loop approval before execution | 6, 13 | working | working | Plans run only on explicit `POST /orders/{oid}/approve` |
| Saved intent + idempotency keys | 11, 13, 15 | working | working | Reloads saved intent on resume; repeated keys are no-ops |
| Retries with backoff (3 attempts) then escalate | 11, 15, 19 | working | working | `T2` and `T8` verified |
| Engine crash & resume (`GET /orders/{oid}` + Resume button) | 11, 15, 19 | partial (backend only) | working | Add `GET /orders/{oid}`, reload on `409`, explicit **Resume recovery** button |
| Version-fenced leases | 11, 16, 20, 23 | not built | working | Monotonic `lease_version` fencing token checked on every `save()` / state write |
| Key-expiry handling & pre-retry status check | 11, 15, 20 | not built | simulated | Idempotency keys store timestamp + TTL (`key_ttl_s`); expired keys trigger status recheck before retry |
| Separate service adapters (Payment, Inventory, Courier, Notify) | 13, 15, 16, 20, 23 | not built | simulated | Dedicated adapter classes with `status()`, `execute()`, `compensate()`, `void()`, declared capabilities |
| Recheck external state immediately before each action | 16, 20, 22, 23 | not built | simulated | Adapter `status()` rechecked before each step; aborts & escalates if drifted/unknown |
| Irreversible step handling (`picked_up` / no undo) | 10, 15, 22 | not built | simulated | Blocks cancellation/refund when parcel already collected; escalates or flags corrective path |
| Escalation owner, deadline & alert notice | 10, 20 | not built | working | Escalated cases carry `owner`, `deadline` (UTC ISO timestamp), and `alert` message logged to audit trail |
| Side-by-side race: blind retry vs REVERQ (lost reply) | 20 | script only (`compare.py`/`live.py`) | working | Interactive UI + `POST /race` endpoint running real simulated comparison (no hardcoded results) |
| Live dependency graph & dark teal/orange/amber console | 7, 16, 17 | not built | working | Pure HTML/CSS/SVG/JS, zero external CDNs, usable at `360px` |
| Counters for charges, refunds, bookings, reserved stock | 17, 20 | partial (text only) | working | Dedicated live counters derived from verified `world` state |
| Generic workflow planner (`generic.py`) | 14, 21 | working | working | Order & travel examples + benchmark up to 5,000 nodes |
| PostgreSQL persistence | 16, 20, 23 | not built | not built | Roadmap item (SQLite used for zero-setup demo) |
| Live payment / inventory / courier platform connections | 12, 16, 20, 22 | not built | not built | Roadmap item (services remain simulated) |
| Historical ML failure-probability tuning / shadow mode | 12, 16, 23 | not built | not built | Roadmap item |

## PDF vs. Code Conflicts Identified
1. **Dependency graph nodes (p. 7 vs. `engine.py`):** PDF has 6 nodes including `Order created` and `Customer notification (RETRYABLE)`. Original `engine.py` has 5 nodes (stops at `confirm`). Resolution: keep core 5-step execution & exact `verify()` semantics intact; add `notify` (retryable) node and `order` cancellation state cleanly without breaking any existing test or score.
2. **Plan C actions (p. 8 vs. `engine.py`):** PDF lists "Refund, release, cancel". Original `engine.py` runs `["refund", "release"]`. Resolution: record order cancellation (`cancelled: True`) as part of compensation verification while preserving `world` invariants and existing test expectations.
3. **Unbuilt PDF concepts in `engine.py` (p. 10, 11, 15, 20):** `cannot_void`, `picked_up`/irreversible, escalation `owner`/`deadline`/`alert`, version-fenced leases, key expiry, separate service adapters, and pre-action recheck were explicitly labeled "design only" / "planned" in the PDF. Resolution: implement all of them cleanly in Phase 3 with opt-in flags/defaults so existing tests and page 10 scores are completely preserved.
4. **Hard rules vs. weights (p. 9):** What-if weight sliders only affect the displayed score & ranking order of *already-valid* plans in the browser; they never bypass hard rules or mutate backend execution weights.
