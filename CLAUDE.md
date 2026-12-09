# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview
Secret Santa 2026 gift-exchange website (V1.3), with Traditional Chinese UI. It is a single-file FastAPI app (`app.py`) using SQLite, Jinja2 templates and no JS framework, and it runs on a Windows host behind a Cloudflare Tunnel. User docs: `V1.3-操作說明.md` (current) and `README.md` (older V1.0–V1.2 notes, still accurate for the flow and env vars).

## Commands
- Install: `install-windows.bat` (creates `.venv`), or `python -m venv .venv` + `pip install -r requirements.txt`
- Tests: `python -m pip install pytest httpx`, then `python -m pytest -q`. Single test: `python -m pytest -q tests/test_flow.py::test_full_flow`
- Run the test profile (port 8000, `data-test/`): `start-windows.bat` → `python supervisor.py test`
- Run production locally (port 8001, `data-production/`, no tunnel): `start-production-local.bat`
- Run production with Cloudflare tunnel: `start-production.bat` → `python supervisor.py production --tunnel`
- Raw dev server: `python -m uvicorn app:app --host 127.0.0.1 --port 8000 --no-access-log`
- Gmail test send (fake data only, doesn't touch the DB): `python test_email.py`

## Architecture
- **Profiles and data dirs**: `GIFT_PROFILE` (`legacy`/`test`/`production`) picks the data dir (`data/`, `data-test/`, `data-production/`). `GIFT_DATA_DIR` overrides it. Each dir holds `gift.sqlite3`, `local-secrets.json` (auto-generated admin password and session secret), `smtp-secrets.json`, `tunnel-token.txt`, `backups/` and `service.log`. All of these are private: never commit or share them.
- **Config sources**: env vars (`ADMIN_PASSWORD`, `SESSION_SECRET`, `MAIL_MODE`, `SMTP_*`, `COOKIE_SECURE`) override the local JSON secrets. Once SMTP env vars are set, the admin UI refuses to change mail settings. The test profile rejects live (`smtp`) mail mode, and production refuses to run the draw in test mail mode.
- **Event state machine** (the `settings` table, key `phase`): registration → drawn. Once drawn, edits, deletes, redraws, mail-mode changes and roster changes are all blocked server-side. The draw is one cycle built with `secrets`, so nobody gets themselves.
- **Two-phase mail via the `outbox` table**: phase 1 (gift phonetic + clue only) is queued at the draw. Phase 2 (recipient name, 7-ELEVEN store, phone) is queued by `release()` only when `ready=1`, `now >= release_at` (Asia/Taipei) and phase 1 has fully finished. The background `worker()` (started from the FastAPI lifespan) runs `tick()` every 10 s and makes a backup about once an hour (`backup_db.snapshot`, keeps 336). Rows stuck in `sending` for more than 10 minutes become `uncertain` and are deliberately **not** retried automatically, to avoid duplicate mail. Keep that invariant.
- **Access control**: an HTTP middleware gates every non-admin page behind the shared event passcode (`event_code`, `/access`). It also sets strict security headers (CSP without inline styles or scripts). Forms use session CSRF tokens. The registration confirm → save step uses an itsdangerous signature (`sig`). Edit codes are stored as SHA-256 hashes, and each edit issues a new one.
- **supervisor.py**: holds a per-profile lock file, polls `/healthz` every 5 s and restarts uvicorn and the optional `cloudflared` when they fail. It strips secret env vars before spawning children, and in tunnel mode it forces Secure cookies. The `*.bat` files are thin wrappers around it. The autostart Task Scheduler PowerShell script isn't in the repo.
- **Tests** (`tests/test_flow.py`) set `GIFT_DATA_DIR` to a temp dir and `MAIL_MODE=test` *before* importing `app` (it reads its config at import time), and drive the app through `TestClient` using the CSRF field scraped from the HTML. SMTP is monkeypatched, so no real mail is sent.
- The Dockerfile runs a single instance with a single worker. Running multiple workers would duplicate the mail worker.
