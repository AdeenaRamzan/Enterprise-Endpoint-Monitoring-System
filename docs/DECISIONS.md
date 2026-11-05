# Decisions Log

Decisions made while executing `PRODUCT_PLAN.md` that are **not** already fixed in the plan's Section 2, or that deviate from it. Each has an ID, date, and rationale.

| ID | Date | Decision | Rationale / plan deviation |
|---|---|---|---|
| D-001 | 2026-11-05 | **The Next.js `frontend/` is "the console"** and the target for Phase 1.7 / 6.4 / 8.3 UI work. | The plan assumed a vanilla-JS console and said not to migrate to a framework. The repo's real primary UI (launched by `run_system.bat`, newest commits) is already Next.js 16 / React 19. Owner confirmed this choice. Deviates from the plan's "stays HTML, vanilla JS, CSS" rule. The backend inline HTML console and the PyQt6 desktop console are kept working (hard rule 5: no deletions) but are not the investment target. |
| D-002 | 2026-11-05 | Keep current ports (`:8000` backend, `:3000` frontend dev) working during the transition; introduce HTTPS `:8443` in Phase 1.2 as the production default without breaking dev. | Hard rule 6: never break the app. The frontend proxies `/api/*` to `:8000`; flipping everything to `:8443` at once would break dev before TLS is wired. |
| D-003 | 2026-11-05 | Restructure maps `backend/` → `server/`. Keep `frontend/` (web console) and `console/` (PyQt6 desktop console) as-is. Add `tools/`, `tests/`, `docs/`. | The plan's target layout lists `server/ agent/ console/ installer/ tools/ docs/ tests/` and assumed `console/` was the web UI. Reality has a separate `frontend/`. Renaming `console/` (PyQt) away would churn many references for no gain, so it stays; the mapping is documented in AUDIT.md. |
