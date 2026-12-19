# LedgerFlow — Status

**Last updated:** 2026-12-19 (security pass and README screenshots)

For the full "why" behind any of these — architecture decisions, tradeoffs,
things fixed and why they broke — that detail lives in `RECAP.md` (kept
local, not in this repo).

---

## Current status

Live locally via Docker (`http://localhost`), multi-tenant (open
registration, every account's data is fully private), 189 backend tests
passing. Actively developed.

## Known blockers

- No public hosting yet. HTTPS is now built in (Caddy issues the certificate once a domain is set), so going online is a domain + DNS step

## Changelog

- Security pass from the December code review: HTTPS through Caddy (local
  CA on localhost, public certificate once a domain is set) with HSTS and
  security headers; Secure session cookie by default; sign-up closes after
  the first account (or invite code / open, via `REGISTRATION_MODE`); login
  lockout now per username + IP with one generic error; passwords 8 to 72
  bytes; password change signs out other devices; malformed IDs return 404;
  upload caps (10 MB, 50 PDF pages) and imports moved off the event loop;
  schema from Alembic only (plus a fix so a brand-new database migrates
  cleanly); database password moved to `.env`; dependencies upgraded
  (FastAPI/Starlette, python-multipart, pdfminer.six, Next.js 16.5) with
  pip-audit and npm audit both clean; CI now also builds a fresh database
  from the migrations. README screenshots use made-up demo data
- Income page now shows an at-a-glance monthly status badge (Fully
  received / Partially received / Overdue / Pending / Nothing expected)
  next to the month selector, plus a "% received" progress bar in the
  monthly summary — same status logic already used for individual entries,
  just rolled up for the whole month
- Caddy went down (`resource deadlock avoided` reading the bind-mounted
  Caddyfile — a Docker Desktop for Mac mount glitch, not a config problem)
  and stayed down since nothing was set to restart it. Fixed properly:
  `restart: unless-stopped` on every service plus a real Docker healthcheck
  on Caddy, so a crash now self-heals automatically. Also added a
  standalone watchdog (`scripts/healthcheck.sh` + a LaunchAgent, checking
  every 2 minutes) that fires a native Mac notification if the app goes
  down and Docker's own restart didn't fix it — had to move the actual
  running script out of `~/Documents` to `~/Library/Application Support/`
  since macOS silently blocks LaunchAgents from reading files there
- Full pre-launch verification pass: clean git/CI state, 189/189 backend
  tests passing, all Docker containers healthy, and a live smoke test
  covering import, auto-categorisation, duplicate detection, AI insights,
  and PDF export — all working. Real account data confirmed untouched.
  Given the green light to actually start using the app day-to-day
- Added a pie chart for the Dashboard's top spending categories (alongside
  the existing budget-vs-spend bar chart, not replacing it); removed emoji
  category icons everywhere in the UI (transactions, budgets, income,
  settings, PnL report) for a cleaner look, and dropped the icon picker from
  category creation — a handful of other stray emoji (mobile menu
  hamburger/close, recurring-income marker, category-chip delete) replaced
  with plain text too
- Fixed two more real bugs hit live: (1) AI categorisation could silently
  report success with 0 transactions changed when Ollama returned nothing
  usable, instead of telling the user AI wasn't available; (2) the
  `/dashboard/insights` page threw a raw 500 whenever the AI call failed
  instead of a clean "AI isn't available right now" message. Also raised
  the Ollama request timeout (120s → 240s) and told Ollama to keep the
  model loaded for 30 minutes instead of 5, to cut down on cold-start
  timeouts during active use
- Fixed a real bug hit live: "Clear all transactions" only deleted
  `transactions`, not the new `imported_statements` records — so re-uploading
  a statement after a full wipe was wrongly rejected as a duplicate. The wipe
  now clears both; also cleaned up the stale leftover records this had
  already created on the real account
- Transactions table now shows which account each row belongs to; statement
  import accepts multiple files at once with a live progress meter (file X
  of N, per-file Imported/Duplicate/Failed status); re-uploading the exact
  same statement file to the same account is now detected and skipped
  before it's even parsed (new `imported_statements` table, migration 008);
  the P&L report can now be exported as a formatted PDF (via reportlab) in
  addition to the existing CSV export, generated only when the button is
  clicked
- Added a "Scan & categorise" button on the Transactions page — runs AI
  categorisation on demand over every currently-uncategorised transaction
  across all accounts (`POST /transactions/categorise-pending`), not just
  newly-imported ones. Auto-categorise-on-import already existed and needed
  no change. Live-verified end-to-end against the real local Ollama model.
- Replaced Anthropic Claude with a free, local Ollama model
  (`qwen2.5:7b-instruct`) for all AI features — categorisation, anomaly
  detection, and insights. Removes the Anthropic billing blocker entirely
  (no API key, no cost) and verified live end-to-end for the first time
  (categorisation, anomaly detection, and the trends/insights narrative all
  producing correct real output, not just the graceful-failure path)
- Added per-IP rate limiting on `/auth/login` (10/min) and `/auth/register`
  (5/min), on top of the existing per-account lockout; added a GitHub
  Actions workflow that runs the backend test suite on every push/PR
- Re-verified multi-tenant isolation with a second live test account
  (created, checked, deleted cleanly — cascade delete left no orphaned rows)
- Compacted this changelog from a dense per-change log into short bullets;
  the detailed version now lives only in `RECAP.md`
- Added a project `README.md`; scrubbed a stray personal reference from a
  migration docstring and fixed a stale `docker-compose.yml` comment
- Multi-tenant data isolation — every registered user now gets fully
  private accounts, transactions, budgets, income, assets, liabilities, and
  categories, instead of one shared dataset. Verified live with a real
  second test account.
- Added a Liabilities/debts tracker, folded into a Net Worth section on the
  Dashboard (assets, liabilities, and the combined trend)
- Added Dashboard charts (income vs. expenses, category spend) and a
  login-page/nav-bar logo
- Removed the unused `SECRET_KEY` env var
- Added a Settings page (theme, account security, category management) and
  a custom-date-range P&L statement with CSV export
- Login hardening: lockout after repeated failed attempts, idle session
  timeout, change-password
- Added account balances (from imports or keyed in manually) and a "clear
  all transactions" reset
- Moved the active deployment off EC2 to a local Docker stack (cost); real
  data backed up and restored
- Fixed the Dashboard defaulting to an empty period in certain cases;
  grouped the nav bar's planning links into a dropdown
- Fixed all-time income totals counting not-yet-due future occurrences
- Fixed a timezone bug in "today's date" that misfired east of UTC
- Added all-time income totals to the Income page and Dashboard
- Added real app-level authentication (replacing Caddy Basic Auth):
  users/sessions, bcrypt, session cookies
- Added bulk transaction categorisation and clickable Dashboard drill-downs
- Added an Income tracker (one-off and recurring entries) and an Assets
  tracker (dated value history, net worth)
- Deployed to a real AWS EC2 test server over SSH; fixed two bugs only a
  fresh deploy could surface (an empty `public/` dir git didn't track, and
  Docker Compose's `.env` interpolation corrupting bcrypt hashes)
- Fixed the PDF importer against real bank statements (was 0-for-6);
  rewrote it to be header-aware with a word-position fallback tier
- Locked down Postgres to loopback-only; added HTTP Basic Auth in front of
  the whole stack via Caddy (later replaced by app-level auth above)
- Built the frontend (Next.js): Dashboard, Accounts, Transactions, Budgets
  pages wired to the real API
- Added deploy prep: Dockerfiles for backend/frontend, `docker-compose.yml`
  wiring db + backend + frontend
- Shrank the backend Docker image ~33% by dropping pandas from the CSV
  importer
- Added an `/accounts` CRUD router and a `/categories` endpoint
- Hardened CSV import against partial failures (per-row rollback,
  graceful AI-response handling); added the first pytest suite
- Initialized git, pushed to a private GitHub repo
