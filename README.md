# LedgerFlow

[![Backend tests](https://github.com/odungaJr/ledgerflow/actions/workflows/backend-tests.yml/badge.svg)](https://github.com/odungaJr/ledgerflow/actions/workflows/backend-tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A personal finance tracker with AI-assisted categorisation, budgets, income
tracking, assets and liabilities, and a dashboard that ties it all together.
Multi-tenant — each registered user gets fully private data.

## Features

- **Bank statement import** — CSV and PDF, with automatic deduplication
- **AI-powered categorisation** — a local Ollama model suggests a category
  for each imported transaction; anomaly detection and a narrative monthly
  insights report
- **Budgets** — monthly or weekly caps per category, with warning/breach
  alerts
- **Income tracking** — one-off or recurring entries, expected vs. received,
  pending/overdue status
- **Assets & liabilities** — anything owned or owed, with dated value
  history and a combined net-worth trend
- **Dashboard** — spending summaries, income-vs-expenses and category-spend
  charts, budget alerts, net worth, AI insights
- **P&L statement** — income/expense breakdown by category for any custom
  date range, with CSV export
- **Settings** — light/dark/system theme, category management, account
  security (login lockout, idle session timeout, password change that signs
  out other devices)
- **Multi-tenant** — every account's data (accounts, transactions, budgets,
  income, assets, liabilities, categories) is fully private to that user;
  sign-up is closed after the first account unless you choose invite-only or
  open (see below)

## Screenshots

<img src="docs/screenshots/01-dashboard.png" alt="LedgerFlow dashboard: monthly income, expenses and net, with six months of income against expenses">

<table>
  <tr>
    <td><img src="docs/screenshots/03-transactions.png" alt="Transactions imported from a bank statement, each with its category"></td>
    <td><img src="docs/screenshots/04-budgets.png" alt="Monthly budgets per category with on-track and near-limit status"></td>
  </tr>
  <tr>
    <td align="center">Imported transactions</td>
    <td align="center">Budgets</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/06-assets.png" alt="Assets with current values and change since first entry"></td>
    <td><img src="docs/screenshots/08-dashboard-dark.png" alt="Dashboard in dark mode"></td>
  </tr>
  <tr>
    <td align="center">Assets and net worth</td>
    <td align="center">Dark mode</td>
  </tr>
</table>

<table>
  <tr>
    <td><img src="docs/screenshots/10-phone-dashboard.png" width="230" alt="Dashboard on a phone"></td>
    <td><img src="docs/screenshots/12-phone-income.png" width="230" alt="Income tracker on a phone, showing December partially received"></td>
    <td><img src="docs/screenshots/14-phone-sign-in.png" width="230" alt="Sign-in screen with sign-up closed after the first account"></td>
  </tr>
  <tr>
    <td align="center">Dashboard on a phone</td>
    <td align="center">Income tracker</td>
    <td align="center">Sign-in, with sign-up closed</td>
  </tr>
</table>

All screenshots use a made-up demo account and a made-up bank statement, not real data.

## Tech stack

- **Backend:** FastAPI, SQLAlchemy, PostgreSQL, Alembic (Python 3.11)
- **Frontend:** Next.js 16, React 19, TypeScript, plain CSS — client-rendered,
  calls the backend API directly
- **AI:** Local Ollama model (`qwen2.5:7b-instruct` by default) — free,
  runs on-device, no API key or billing — for categorisation, anomaly
  detection, and narrative insights
- **Deploy:** Docker Compose (Postgres + FastAPI + Next.js + Caddy reverse
  proxy with automatic HTTPS)

## Getting started

Requires Docker.

```bash
cd "Personal finance/ledgerflow"
cp .env.example .env
# edit .env: set POSTGRES_PASSWORD (e.g. `openssl rand -base64 24`)
docker compose up -d --build
```

AI features (categorisation, anomaly detection, insights) need
[Ollama](https://ollama.com) running natively on the host — `brew install
ollama && brew services start ollama && ollama pull qwen2.5:7b-instruct`.
Without it, those features just fail soft; everything else works fine.

The app is then available at `https://localhost`. Caddy issues the local
certificate from its own certificate authority, so the browser warns until
you trust it. First visit shows a "create your account" screen — set a
username and password to get started.

### Going online

Set `LEDGERFLOW_SITE_ADDRESS` in `.env` to your domain (DNS pointing at the
server, ports 80 and 443 open) and Caddy fetches and renews a public
certificate automatically. Keep `SESSION_COOKIE_SECURE=true`.

### Who can sign up

`REGISTRATION_MODE` in `.env` controls this:

| Mode | Behaviour |
|---|---|
| `first_user` (default) | Only the first account can be created; sign-up then closes |
| `invite` | Later sign-ups need `REGISTRATION_INVITE_CODE` (12+ characters, share it privately) |
| `open` | Anyone who can reach the site can sign up |

## Security

- HTTPS through Caddy, with HSTS and basic security headers; session cookie
  is `Secure`, `HttpOnly` and `SameSite=Lax`
- Only a SHA-256 hash of each session token is stored; sessions expire after
  30 days or 30 minutes idle, and a password change signs out other devices
- Failed logins lock a username **from that IP** for 15 minutes (so a
  stranger can't lock you out), and every failed login gets the same answer
  whether or not the username exists
- Passwords are bcrypt-hashed and must be 8 to 72 bytes
- Statement uploads are capped (10 MB, 50 PDF pages by default) and parsed
  off the event loop
- Database schema comes from Alembic migrations only; database credentials
  live in `.env`, never in the compose file

## Project structure

```
Personal finance/ledgerflow/
├── docker-compose.yml   db + backend + frontend + Caddy
├── Caddyfile             reverse proxy config
├── backend/
│   ├── app/               FastAPI app — routers, models, services, auth
│   ├── alembic/            DB migrations
│   └── tests/              pytest suite
└── frontend/
    ├── app/                Next.js pages
    ├── components/         shared UI components
    └── lib/                API client + shared types
```

## Status

Actively developed, personal project. Holds real financial data for its
users — never commit `.env` files or database backups (see `.gitignore`).

This started as a personal idea and is open for anyone to fork, adapt, and
improve — contributions and forks are welcome.

## License

MIT — see [LICENSE](LICENSE).
