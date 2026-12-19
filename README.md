# GODS PLAN ESPORTS  -  PLAY. COMPETE. CONQUER.

A BGMI tournament platform: Flask + PostgreSQL (Neon), Brevo email OTP, Razorpay payments, automated scoring and leaderboards, team management, prize workflow and a role-based admin panel.

Tests: `pytest` (91 tests, all passing at hand-off). See "What is implemented" and "What needs your credentials or decisions" below. Nothing here pretends to be more than it is.

---------------------------------------------------------------------------------------------------

## 1. Local development (SQLite, no external services needed)

```bash
python -m venv .venv && source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # edit SECRET_KEY at least
export FLASK_APP=run.py                                  # Windows: set FLASK_APP=run.py
flask db upgrade                                         # creates all tables (uses sqlite:///dev.db by default)
flask init-data                                          # achievements + default season
flask seed                                               # OPTIONAL demo data (dev only, refuses in production)
flask run                                                # http://localhost:5000
```

Seed logins (dev only): `admin@seed.example` and `player01@seed.example` ... `player24@seed.example`, password `DevPass#123` (override with `SEED_PASSWORD`).
Without a Brevo key, OTP emails are not delivered; in development the 6-digit code is printed to the server log (`[DEV ONLY]`) and every attempt is recorded in `email_logs` with status `not_configured`.

Create a real super admin: `flask create-admin you@example.com --name "Your Name"`.
Run scheduled work manually: `flask run-jobs`.

## 2. Tests

```bash
pytest -q            # whole suite, uses in-memory SQLite and a fake Razorpay client
pytest tests/test_payments.py -q
```
Covers: registration, OTP, login/lockout, password reset, teams and invitations, tournament creation and registration, duplicate/overbooking/roster-conflict prevention, slot allocation, Razorpay signature and webhook idempotency, late/expired payments, refunds, result submission, points, tie-breakers, audit log, leaderboards, brackets, group generation, stage progression, room-credential privacy, prize claim workflow, certificates, RBAC for every admin page, upload validation, CSRF and security headers, and a crawl of ~150 pages against seeded data.

## 3. Neon PostgreSQL

1. Create a Neon project and copy the **pooled** connection string.
2. Put it in `DATABASE_URL` (keep `?sslmode=require`).
3. `flask db upgrade` creates the schema (migration is in `migrations/versions`). Schema changes later: `flask db migrate -m "..."` then `flask db upgrade`.

## 4. Brevo (email)
Create an API key, verify your sender address/domain, set `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`. OTP and password-reset emails are sent synchronously (critical). Confirmations, reminders and announcements are sent in a background thread. Every send is logged in `email_logs`.

## 5. Razorpay
1. Dashboard > API Keys: set `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` (`rzp_test_...` = test mode, `rzp_live_...` = live; the mode is derived from the key prefix).
2. Dashboard > Webhooks: URL `https://YOUR-DOMAIN/payments/webhook`, secret = `RAZORPAY_WEBHOOK_SECRET`, events: `payment.captured`, `payment.failed`, `order.paid`, `refund.processed`, `refund.failed`.
3. Flow: slot is *reserved* (default 10 min) > server creates the Razorpay order > checkout > server verifies HMAC signature **and** re-fetches the payment from Razorpay (status `captured`, matching order, amount, currency) > registration confirmed. The webhook is an independent second path; both converge on one idempotent function guarded by a row lock and unique constraints (`razorpay_order_id`, `razorpay_payment_id`, webhook `event_id`).
4. Expired reservations are released by `flask run-jobs`. A payment that lands after the hold expired re-takes a free slot or is refunded automatically.
Card/UPI data never touches this server.

## 6. Deploy on Render
1. Push this folder to GitHub. In Render: **New > Blueprint**, pick the repo (`render.yaml` creates the web service **and** a per-minute cron job for reminders, room-credential delivery and slot expiry).
2. Fill the `sync: false` variables: `DATABASE_URL`, `APP_BASE_URL` (your https URL), Brevo and Razorpay keys.
3. `SECRET_KEY` is generated for you. Start command runs `flask db upgrade && flask init-data` then Gunicorn. Health check: `/health`.
4. **Uploads:** Render's filesystem is ephemeral. `render.yaml` mounts a persistent disk at `/var/data` (needs a paid instance) and points `UPLOAD_PUBLIC_DIR` / `UPLOAD_PRIVATE_DIR` there. If you use the free tier, uploaded logos, banners, screenshots and ID documents are lost on every deploy; switch to S3/Cloudinary storage in `app/utils/uploads.py`.
5. Run `flask create-admin you@example.com` from the Render shell.
6. Several Gunicorn workers: set `RATELIMIT_STORAGE_URI` to a Redis URL so rate limits are shared.

## 7. Legal and compliance (read before taking money)
India's Promotion and Regulation of Online Gaming Act, 2025 and its rules took effect on 1 May 2026. As summarised by several law-firm and government sources: **online money games are banned, but esports may charge participation fees and award performance-based prizes, provided there are no bets/wagers/stakes, and esports registration with the regulator is mandatory.** The exact registration requirements, state-level rules, TDS/GST on fees and prizes, age limits and KYC duties are for your lawyer and CA, not this code.
So: **paid entries are OFF by default in production** (`PAID_ENTRIES_ENABLED=0`). Free tournaments work immediately. Turn paid entries on in *Admin > Settings* only once you have confirmed your legal position. Prize money should preferably be sponsor-funded rather than pooled from entry fees. Replace the placeholder policy pages (Terms, Privacy, Refund) with lawyer-reviewed text. This project is independent of KRAFTON / Battlegrounds Mobile India.

---------------------------------------------------------------------------------------------------

## 8. What is implemented

**Public:** home (live stats from DB, countdown to next lobby, live leaderboard, live activity feed, recent winners), tournaments (filters/search/pagination), tournament details, leaderboards, teams, players, player and team profiles, hall of fame (champions, MVP of the month), season rankings + saved historical snapshots, rules, about, contact, support/FAQ, privacy, terms, refund policy, clans, announcements, player/team comparison, certificate verification, tournament poster PNG (Pillow), PWA (manifest, service worker, offline page, install button), dark/light theme, toasts, confirmation modals, skeleton loaders, GSAP hero + counters.
**Auth:** registration with Brevo email OTP (hashed codes, 10-min expiry, 5 attempts, resend cooldown, hourly cap), login with remember-me, per-account lockout, IP rate limits, forgot/reset password (hashed single-use tokens), CSRF everywhere, strong session protection, open-redirect protection.
**Player dashboard:** overview, profile (BGMI ID/name, photo, identity document upload), team, tournaments, match history, statistics with Chart.js, achievements, notifications (unread count, mark read/all), payments with PDF receipts, certificates (PDF with QR), referral rewards, prize claims, support tickets, settings.
**Teams:** create, invite by Player ID/email, accept/reject, join by code, leave, remove, transfer captain, disband, 4 main + 2 substitutes, one team per player, roster lock while on an active tournament roster, clans.
**Tournaments:** solo/duo/squad/TDM/scrims; free/paid/daily/weekly/monthly/special/custom; full lifecycle statuses with automatic transitions; banner, maps, rules, organizer; stages (qualifiers/semis/finals/custom); random group generator; single and double elimination brackets with automatic advancement; automatic qualification of top-N into the next stage; per-tournament scoring rules; tournament cancellation with automatic refunds.
**Registration safety:** duplicate prevention (DB partial unique indexes + checks), overbooking prevented under a row lock, automatic slot allocation, roster-conflict and overlapping-tournament checks, eligibility checks (verified email, BGMI ID, active account, optional identity verification), slot reservation that expires.
**Matches and rooms:** schedule, maps, participants, room ID/password with open time, visibility modes; credentials shown only to confirmed, payment-verified participants (and admins with the rooms permission), delivered by email only to them, never stored in notifications; reminders and room-open emails via the scheduler.
**Results and scoring:** default 10/6/5/4/3/2/1/0 + 1 per kill, customizable per tournament; players submit screenshot *claims* that never affect standings until an admin approves; admin entry with optional per-player kills; unique-placement validation; tie-breakers (total, placement pts, kills, latest-match placement); every change audit-logged (`score_audits`) and snapshotted; stats, rankings, XP and achievements recomputed from verified data only; disputes and anti-cheat reports with evidence; duplicate-account signals (shared phone/IP).
**Payments:** described in section 5, plus admin payment dashboard (gross/refunded/net, per-tournament revenue, CSV), re-check against Razorpay, refunds (full/partial) with finance permission, refund policy by cutoff hours.
**Prizes:** configurable distribution (cannot exceed pool), winners published on completion, UPI claim, identity verification gate, strict status flow (pending > claim requested > under verification > approved > processing > paid / rejected), transaction reference required for "paid". **No automatic transfers.**
**Admin (RBAC: Super Admin, Tournament Manager, Finance Manager, Moderator, Support Manager):** overview + charts, users (search, edit, suspend/ban/restore), teams (edit, verify, disqualify, remove players), tournaments, matches, registrations, results, payments, refunds, prizes, identity verification, disputes, announcements (optional bulk notify + Discord), notifications, support tickets, certificates, seasons, analytics, CSV reports, admin management, activity logs, website settings. Sensitive actions write to `admin_logs`.
**Security:** hashed passwords (scrypt), CSRF, CSP and other security headers, parameterised ORM queries, Jinja autoescape, upload validation (extension + real image decode + re-encode, size cap, private files served only through permission checks), CSV formula-injection guard, role checks on every admin route.

## 9. What needs your credentials or decisions (not faked)
| Item | Status |
|---|---|
| Brevo emails | Implemented; needs `BREVO_API_KEY` + verified sender. Without them emails are logged as `not_configured`, not sent. |
| Razorpay | Implemented against the REST API and tested with a fake client. **Not exercised against Razorpay's live servers**: run a test-mode payment end to end before launch. |
| Discord announcements | Implemented via webhook URL (`DISCORD_WEBHOOK_URL`). |
| WhatsApp notifications | **Not implemented** (marked optional; needs WhatsApp Business API approval). |
| Celery / Redis | Not required. Scheduled work runs through `flask run-jobs` (Render cron). Redis is only recommended for shared rate limits. |
| BGMI telemetry / auto kill feed | **Not implemented, by design.** All results are organizer-verified; "kill feed" is derived from approved results. |
| Image storage | Local disk (persistent disk on Render). Swap for S3/Cloudinary if you need CDN or free-tier hosting. |
| Legal pages and registrations | Placeholder text. See section 7. |
| Browser visual QA | Layouts were built to be responsive and every page renders without errors in tests, but I could not view them in a real browser in this environment. Open the site on phone and desktop and expect to tweak spacing. |

## 10. Known limitations
* Double elimination needs 4/8/16/32 teams and has no bracket reset after the grand final.
* Per-player statistics for team results are attributed only when per-player kills are entered; otherwise team totals count for the team but not individually (solo mode always attributes).
* Room passwords are stored in plain text in the database (they are short-lived game-room codes); encrypt at rest if your threat model requires it.
* Season rankings are computed on demand; "historical rankings" are manual snapshots (Admin > Analytics).
* Email threads for background sends are in-process; for high volume move them to Celery/RQ.

## 11. Project layout
`app/` blueprints: `main`, `auth`, `users` (dashboard), `teams`, `tournaments`, `matches`, `leaderboard`, `payments`, `api`, `admin` (core / tournaments / finance); `models/`; `services/` (email, notifications, payments, scoring, results, stats, tournaments, brackets, prizes, completion, rooms, jobs, pdfs, posters, discord); `templates/`, `static/`. `scripts/seed.py`, `migrations/`, `tests/`, `render.yaml`, `Procfile`, `gunicorn.conf.py`.

---

## Deploying (Render + Neon) - fixed setup

1. Push this folder to GitHub, then Render -> New -> Blueprint (uses `render.yaml`), or create a Web Service manually:
   - Build: `pip install -r requirements.txt`
   - Start: `flask --app wsgi db upgrade && flask --app wsgi init-data && gunicorn -c gunicorn.conf.py wsgi:app`
2. Set these **environment variables**:

| Variable | Required | Notes |
|---|---|---|
| `DATABASE_URL` | yes | Neon pooled URL, keep `?sslmode=require` (`postgres://` or `postgresql://` both work) |
| `SECRET_KEY` | yes | auto-generated by `render.yaml` |
| `FLASK_ENV` | yes | `production` |
| `APP_BASE_URL` | yes | your public URL |
| **`ADMIN_EMAIL`** | yes | super admin login email |
| **`ADMIN_PASSWORD`** | yes | super admin password, min 8 chars |
| `ADMIN_NAME`, `ADMIN_PHONE` | no | display details |
| `INTERNAL_JOBS` | no | `1` runs reminders / room-credential jobs inside the web process (no paid cron needed) |
| `BREVO_*`, `RAZORPAY_*`, `DISCORD_WEBHOOK_URL` | no | integrations |

3. On every deploy `flask init-data` creates/syncs the super admin from `ADMIN_EMAIL` / `ADMIN_PASSWORD`
   (account is auto-verified, no OTP needed). Change the password by changing the env var and redeploying.
   Log in at `/auth/login`, then open `/admin/`.

Notes: the free plan has no persistent disk, so uploaded images reset on redeploy; add a disk and set
`UPLOAD_PUBLIC_DIR` / `UPLOAD_PRIVATE_DIR` to keep them. Local run:
`cp .env.example .env && flask --app wsgi db upgrade && flask --app wsgi init-data && python run.py`.
