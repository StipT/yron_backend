# Yron Backend

The REST API for the [Yron](https://github.com/StipT/Yron) gym app. It is built with **FastAPI**, **PostgreSQL** (SQLAlchemy 2.1 async + Alembic) and **S3-compatible storage** (MinIO locally, AWS S3 or Cloudflare R2 in production).

Features:

- Email/password auth with JWT access tokens and rotating, revocable refresh tokens. Google and Apple sign-in verify ID tokens against the provider's JWKS. Also covers password reset, email verification (console or SMTP email) and rate limiting on auth endpoints.
- User profiles with avatars, units (kg/lb), timezone, locale and a weekly goal.
- A localized exercise library (en/de/hr). It has 60 seeded bodybuilding exercises with descriptions, steps, muscles and equipment, plus user-created custom exercises. It also supports per-step and thumbnail images through presigned uploads.
- Workout programs: a weekly split built from days, exercises and target sets/reps, with an active program and the current week.
- Completed workouts with logged sets (weight, reps, RPE, warmups, durations).
- Stats: a summary, volume over time, strength trends (max weight, e1RM, volume, reps), personal bests, a GitHub-style contributions calendar with streaks, and a combined dashboard.
- Offline-first delta sync: client UUIDs, tombstones, server versions, last-write-wins, and batch push/pull with a gap-free cursor.
- Per-flavor configuration (`dev`, `staging`, `prod`) that matches the app's flavors.

## Quick start (Docker)

```bash
docker compose up --build
```

| Service | URL |
| --- | --- |
| API | http://localhost:8000 (docs at `/docs`, OpenAPI at `/openapi.json`) |
| Postgres | `localhost:5432` (user `yron`, password `yron`) |
| MinIO API / console | http://localhost:9000 / http://localhost:9001 (user `yron`, password `yron-minio-secret`) |

On startup the API container runs the migrations and seeds the exercise library (`RUN_MIGRATIONS=1`, `RUN_SEED=1`). Seeding is idempotent. The `minio-init` job creates the `yron-media` bucket.

To create an admin who can manage the global exercise library:

```bash
docker compose exec api python -m app.cli create-admin admin@example.com 'S3cure-passw0rd' --name Admin
docker compose exec api python -m app.cli promote someone@example.com
```

## Local development (without Docker for the API)

Requires Python 3.12+ and a running Postgres. You can use `docker compose up db minio minio-init`.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload
```

### Tests and lint

The tests need a Postgres database (the schema is created and dropped per session, and tables are truncated per test). Never point `DATABASE_URL` at a database you care about.

```bash
createdb yron_test
DATABASE_URL=postgresql+asyncpg://yron:yron@localhost:5432/yron_test pytest -q
ruff check . && ruff format --check .
```

CI (`.github/workflows/ci.yml`) runs the lint checks, migration upgrade/check/downgrade, the seed, the tests against Postgres 16, and a Docker build.

### Migrations

```bash
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```

## Configuration

Settings come from environment variables or `.env` (see [`app/core/config.py`](app/core/config.py)). There is one template per app flavor:

| App flavor | `ENVIRONMENT` | Template | App/bundle ID | Email links | Docs |
| --- | --- | --- | --- | --- | --- |
| `dev` | `dev` | [`.env.example`](.env.example) | `com.invoketech.yron.yron.dev` | `yron-dev://auth/…` | on |
| `staging` | `staging` | [`.env.staging.example`](.env.staging.example) | `com.invoketech.yron.yron.staging` | `yron-staging://auth/…` | on |
| `prod` | `prod` | [`.env.prod.example`](.env.prod.example) | `com.invoketech.yron.yron` | `https://yron.app/auth/…` | off |

`test` and `ci` are also valid environments. `staging` and `prod` refuse to start unless these are set: a random `JWT_SECRET` (32+ characters), `EMAIL_BACKEND=smtp` with `SMTP_HOST`, and `RATE_LIMIT_BACKEND=database`. The email link schemes and domains in the table are suggestions. Set them to whatever deep links or universal links the app registers.

| Variable | Default | Notes |
| --- | --- | --- |
| `ENVIRONMENT` | `dev` | `dev`, `staging`, `prod`, `test` or `ci` |
| `DOCS_ENABLED` | on, except in `prod` | `/docs`, `/redoc`, `/openapi.json` |
| `LOG_LEVEL` | `INFO` | |
| `DATABASE_URL` | `postgresql+asyncpg://…/yron` | asyncpg URL |
| `JWT_SECRET` | dev value | 32+ random characters outside dev/test |
| `ACCESS_TOKEN_TTL_MINUTES` / `REFRESH_TOKEN_TTL_DAYS` | 15 / 30 | |
| `CORS_ORIGINS` | `[]` | JSON list |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Read by uvicorn. Set it to the load balancer range (or `*`) so rate limits see real client IPs |
| `EMAIL_BACKEND` | `console` | `console` logs emails; `smtp` sends them |
| `EMAIL_FROM` | `Yron <no-reply@yron.app>` | |
| `EMAIL_LINK_BASE_URL` | `yron-dev://auth` | Emails link to `{base}/reset-password?token=…` and `{base}/verify-email?token=…` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, `SMTP_SSL`, `SMTP_TIMEOUT_SECONDS` | –, 587, –, –, true, false, 10 | |
| `PASSWORD_RESET_TTL_MINUTES` / `EMAIL_VERIFICATION_TTL_HOURS` | 60 / 48 | |
| `GOOGLE_CLIENT_IDS` | `[]` | JSON list of accepted `aud` values: the iOS, Android and web client IDs. Empty disables Google sign-in (503) |
| `APPLE_CLIENT_IDS` | `[]` | JSON list of accepted `aud` values: the bundle ID for native sign-in, or the Services ID for web. Empty disables Apple sign-in |
| `GOOGLE_JWKS_URL`, `APPLE_JWKS_URL`, `JWKS_CACHE_SECONDS` | provider defaults, 3600 | |
| `RATE_LIMIT_ENABLED` | `true` | |
| `RATE_LIMIT_BACKEND` | `memory` | `memory` (per process, dev/test only) or `database` (shared, via the `rate_limit_buckets` table) |
| `RATE_LIMIT_LOGIN`, `_LOGIN_IP`, `_REGISTER`, `_REFRESH`, `_OAUTH`, `_EMAIL`, `_EMAIL_IP` | `10/minute`, `30/minute`, `10/hour`, `60/minute`, `30/minute`, `5/hour`, `20/hour` | Format `N/second\|minute\|hour\|day` |
| `S3_BUCKET`, `S3_REGION` | `yron-media`, `us-east-1` | |
| `S3_ENDPOINT_URL` | – | Endpoint the API uses (empty for AWS; R2: `https://<account>.r2.cloudflarestorage.com`) |
| `S3_PUBLIC_ENDPOINT_URL` | = endpoint | Host used in presigned URLs given to clients |
| `S3_PUBLIC_BASE_URL` | – | CDN/public bucket base. If set, read URLs are `{base}/{key}` instead of presigned GETs |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | – | |
| `MEDIA_MAX_UPLOAD_BYTES` | 10 MiB | |

## API overview

All endpoints live under `/api/v1` except health. Authenticated endpoints need `Authorization: Bearer <access_token>`. Localized responses follow `?locale=` or `Accept-Language` (en/de/hr), falling back to English.

| Area | Endpoints |
| --- | --- |
| Health | `GET /health`, `GET /health/ready` (checks the DB) |
| Auth | `POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `/auth/logout-all`, `/auth/change-password`, `/auth/oauth/{google\|apple}`, `/auth/password-reset/request`, `/auth/password-reset/confirm`, `/auth/verify-email/request`, `/auth/verify-email/confirm` |
| Profile | `GET/PATCH/DELETE /me`; avatar: `POST /me/avatar/upload-url`, then `POST /me/avatar` to confirm; `DELETE /me/avatar` |
| Exercises | `GET /exercises` (`q`, `muscle`, `equipment`, `difficulty`, `scope=all\|global\|custom`, paging), `GET /exercises/taxonomy`, `GET /exercises/{id or slug}`, `POST /exercises`, `PUT/DELETE /exercises/{id}` (custom only) |
| Exercise media | `POST /exercises/{id}/media/upload-url`, `POST /exercises/{id}/media/{media_id}/complete`, `DELETE /exercises/{id}/media/{media_id}` (owner, or admin for global exercises) |
| Admin | `GET/POST /admin/exercises`, `GET/PUT/DELETE /admin/exercises/{id}`: global exercises with all translations |
| Programs | `GET/POST /programs`, `GET /programs/active`, `GET/PUT/PATCH/DELETE /programs/{id}`, `POST /programs/{id}/activate`, `POST /programs/{id}/deactivate` |
| Workouts | `GET/POST /workouts` (`from`, `to`, `program_id`, paging), `GET/PUT/PATCH/DELETE /workouts/{id}` |
| Stats | `GET /stats/summary`, `/stats/volume?bucket=day\|week\|month`, `/stats/exercises/{id}/trend?metric=max_weight\|e1rm\|volume\|max_reps`, `/stats/personal-bests`, `/stats/contributions`, `/stats/dashboard?weeks=&volume_bucket=` |
| Sync | `GET /sync/pull?cursor=&limit=`, `POST /sync/push` |

The interactive docs at `/docs` show the full schemas.

### Errors

Every error uses the same envelope, aligned with the app's `ApiException`:

```json
{ "error": { "code": "not_found", "message": "Program not found", "details": null } }
```

Common codes:

- 422 `validation_error`: `details` lists the field errors.
- Auth: `unauthorized`, `invalid_credentials`, `token_expired`, `invalid_refresh_token`, `refresh_token_reused`, `invalid_or_expired_token`.
- Social sign-in: `invalid_id_token`, `id_token_expired`, `provider_not_configured` (503), `email_required`.
- 429 `rate_limited`: comes with a `Retry-After` header and `details.retry_after` in seconds.
- Sync: `invalid_cursor`.
- Other: `upload_missing`, `unknown_exercise`, `slug_taken`, `forbidden`, `not_found`, `conflict`, `email_taken`.

### Auth flow

1. `register`, `login` and `oauth/{provider}` return `{access_token, refresh_token, token_type, expires_in, user, is_new_user}`.
2. Access tokens are short-lived JWTs (HS256).
3. Refresh tokens are opaque and only their hash is stored. Each `refresh` **rotates** the token. Presenting an already-rotated token is treated as theft: the whole token family is revoked and the call returns `401 refresh_token_reused`.
4. `logout` revokes the current family. `logout-all`, `change-password` and a password reset revoke every session.

**Email verification.** `register` sends a verification email in the background. `POST /auth/verify-email/request {email}` re-sends it and always returns `202 {message}`. The app opens `{EMAIL_LINK_BASE_URL}/verify-email?token=…` and calls `POST /auth/verify-email/confirm {token}`, which returns the updated user. Logging in does not require a verified email; `user.email_verified` tells the app whether to show a reminder.

**Password reset.** `POST /auth/password-reset/request {email}` always returns `202 {message}`, whether or not the account exists. The app opens `{EMAIL_LINK_BASE_URL}/reset-password?token=…` and calls `POST /auth/password-reset/confirm {token, new_password}`, which returns 204. The user then logs in again. Tokens are random, single-use and expire. Only their SHA-256 hash is stored, and issuing a new token invalidates older ones. Invalid, used or expired tokens return `400 invalid_or_expired_token`. A reset also works for accounts that only used social sign-in, adding a password to them.

**Google / Apple sign-in.** The app runs the native SDK and sends the ID token: `POST /auth/oauth/google|apple {id_token, nonce?, display_name?, locale?, weight_unit?, timezone?}`.
- Verification: the token signature is checked against the provider's JWKS (cached, refreshed when the key ID is unknown), along with the issuer, the audience (`GOOGLE_CLIENT_IDS` / `APPLE_CLIENT_IDS`), the expiry, and the nonce when one is sent. The nonce can be the raw value or its SHA-256, as Apple expects.
- Account matching:
  1. The user who owns the `auth_identities (provider, subject)` row.
  2. Otherwise, the user with the same email, if the provider says the email is verified. If that account never verified its email, its password is removed and its sessions are revoked, so a squatted registration can't keep access.
  3. Otherwise, a new user with `email_verified` taken from the provider. `display_name`, `locale`, `weight_unit` and `timezone` are used only for new users; Apple sends the name only on the first sign-in.
- If the provider email is unverified and already belongs to an account, the call returns `409 email_taken`.
- Apple private-relay emails are accepted as-is.

**Rate limits.** Fixed windows:

- Login: per IP and per IP + email.
- Register, refresh and social sign-in: per IP.
- Reset and verify-email requests: per email and per IP.

Emails are stored only as hashes in limiter keys. Exceeding a limit returns `429 rate_limited` with `Retry-After`.

### Media upload flow

1. `POST …/upload-url` with `{content_type, size_bytes, …}` returns `{object_key, upload_url, method: "PUT", headers, expires_in}`. For exercise media it also returns a pending `media_id`.
2. The client `PUT`s the bytes directly to storage with the given headers.
3. The client confirms with `POST …/complete` (or `POST /me/avatar` with `{object_key}`). The API checks that the object exists and that its size is within limits.
4. Responses include ready-to-use `url`s (presigned GETs, or CDN URLs when `S3_PUBLIC_BASE_URL` is set). An exercise's media can be `image`, `thumbnail` or `animation` and can be tied to a step via `step_index`.

### Exercise images (curated library)

The seeded exercises have no images yet. Every response already includes a `media` list (empty for now), so the app can render images as soon as they exist. There are two ways to add them.

**Bulk import from a folder.** Use this for the curated library. Create one folder per exercise slug (the slugs are in [`app/seed/data/exercises.json`](app/seed/data/exercises.json)):

```
images/
  bench-press/
    thumbnail.webp     -> kind=thumbnail (list/grid image)
    step-1.jpg         -> kind=image, step_index=0 (first step)
    step-2.jpg         -> kind=image, step_index=1
    step-2-1.jpg       -> second image for step 2 (position=1)
    image-1.png        -> gallery image, no step (position=1)
    animation.gif      -> kind=animation
  barbell-squat/
    ...
```

```bash
python -m app.seed images ./images --dry-run   # show what would happen
python -m app.seed images ./images             # upload + attach
python -m app.seed images ./images --prune     # also remove seeded images no longer in the folder
# Docker: docker compose run --rm -v "$PWD/images:/images" api python -m app.seed images /images
```

- Allowed types: jpg/jpeg, png, webp and gif, up to `MEDIA_MAX_UPLOAD_BYTES`.
- Files are uploaded to `exercises/<exercise-id>/seed/<name>-<hash>.<ext>` and marked ready. Each touched exercise gets a new sync version, so the app picks the images up on its next pull.
- Re-running the import skips unchanged files and replaces changed ones. Unknown slugs and file names are reported and skipped.
- Re-seeding the library (`python -m app.seed`) keeps the images.
- Use immutable cache headers. With a CDN, set `S3_PUBLIC_BASE_URL` so the URLs are stable.

**One at a time through the API (admin).** `POST /exercises/{id}/media/upload-url {kind, content_type, size_bytes, step_index?, position?}`, then `PUT` to the returned URL, then `POST /exercises/{id}/media/{media_id}/complete`. Users can attach images to their own custom exercises the same way.

### Offline-first sync

- **IDs**: clients generate UUIDs for programs, days, exercises, sets, workouts and custom exercises. `PUT /programs/{id}` and `PUT /workouts/{id}` are idempotent upserts. `POST` also accepts an optional `id`.
- **Versions**: every syncable row (user profile, program, workout, custom exercise) gets a `version` from a global Postgres sequence (`sync_version_seq`) on each write, plus `updated_at`. The version is the per-record conflict version.
- **Tombstones**: deletes are soft (`deleted_at` set, version bumped), so other devices learn about them.
- **Pull**: `GET /sync/pull?cursor=<opaque>` returns changes after the cursor (including tombstones and global library changes), along with the new `cursor` (an opaque string) and `has_more`.
  - Repeat until `has_more` is false, then store the `cursor`.
  - Omit the cursor or send `0` for a full sync. A cursor from older API versions (a plain number) also triggers a full sync. A malformed cursor returns `400 invalid_cursor`.
  - Why it doesn't skip rows: versions are allocated before commit, so a transaction that commits late could otherwise hide behind a cursor that has already passed it. Each row therefore also records its writing transaction ID (`txid`). A pull only returns rows from transactions older than the oldest transaction still running (`pg_snapshot_xmin`), ordered by `(txid, entity, id)`. Rows from in-flight transactions are delayed until they commit, never skipped. A long-running transaction anywhere in the database delays (but doesn't lose) sync delivery, so keep transactions short and avoid sessions that sit idle in a transaction.
- **Push**: `POST /sync/push` with `{changes: [{entity, op: upsert|delete, id, data}]}`, up to 500 changes, where `entity` is `exercise | program | workout | profile` and `data` has the same shape as the REST bodies. Changes are applied in dependency order (exercises, then programs, then workouts, then profile), each in its own savepoint. Per-change results (`applied` with the new `version`, or `error`) come back in request order.
- **Conflicts**: last write wins per record, ordered by server arrival. The server-assigned version is authoritative. Clients should pull after pushing and overwrite their local copies.

### Stats semantics

- Volume = Σ weight × reps over completed, non-warmup sets, converted to the requested unit (defaults to the profile's).
- e1RM uses the Epley formula `w × (1 + reps/30)`.
- Dates are local dates in the user's timezone.
- **Contributions** returns one entry per day in the range, with `count`, `volume`, `duration` and a `level` from 0 to 4. The level is the percentile rank of that day's count among active days (GitHub style). It also returns totals, the current and longest day streaks, and weekly streaks measured against the weekly goal. Defaults to the last 365 days.
- `dashboard` combines the summary, trends for the chosen exercises, personal bests and a **`volume` time series** (`{bucket, unit, exercise_id: null, points: [{period_start, volume, sets, workouts}]}`, zero-filled). The series covers the same `weeks` window as the trends and is bucketed by `volume_bucket=day|week|month` (default `week`). It matches the app's progress dashboard.

## Project layout

```
app/
  api/v1/        routers (auth, users, exercises, admin, programs, workouts, stats, sync, health)
  core/          config, errors, security (JWT/argon2), i18n, rate limiting
  db/            engine/session, declarative base
  models/        SQLAlchemy models
  schemas/       Pydantic request/response models
  services/      business logic (one module per domain), storage, email, OAuth ID-token verification
  seed/          exercise library seed (data/exercises.json) and image import: `python -m app.seed [images DIR]`
  cli.py         admin CLI
alembic/         migrations
tests/           pytest suite (httpx ASGI client against Postgres, fake storage/email/JWKS)
```

## Known limitations / TODO

- Sync conflict resolution is last-write-wins by arrival. `client_updated_at` is stored but not compared.
- Streaks are computed only within the requested date range.
- Upload sizes are validated after the upload (HEAD on confirm), not enforced by the presigned PUT.
- There's no endpoint yet to list or unlink a user's social identities.
- Rate limits are fixed windows (a short burst is possible at a window boundary). For heavy abuse protection, add a WAF or gateway limits as well.
