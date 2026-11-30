# Yron Backend

The REST API for the [Yron](https://github.com/StipT/Yron) gym app. It is built with **FastAPI**, **PostgreSQL** (SQLAlchemy 2.1 async + Alembic) and **S3-compatible storage** (MinIO locally, AWS S3 or Cloudflare R2 in production).

Features:

- Email/password auth with JWT access tokens and rotating, revocable refresh tokens. A separate `auth_identities` table leaves room for Google/Apple sign-in.
- User profiles with avatars, units (kg/lb), timezone, locale and a weekly goal.
- A localized exercise library (en/de/hr). It has 60 seeded bodybuilding exercises with descriptions, steps, muscles and equipment, plus user-created custom exercises. It also supports per-step and thumbnail images through presigned uploads.
- Workout programs: a weekly split built from days, exercises and target sets/reps, with an active program and the current week.
- Completed workouts with logged sets (weight, reps, RPE, warmups, durations).
- Stats: a summary, volume over time, strength trends (max weight, e1RM, volume, reps), personal bests, a GitHub-style contributions calendar with streaks, and a combined dashboard.
- Offline-first delta sync: client UUIDs, tombstones, server versions, last-write-wins, and batch push/pull.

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

Settings are read from environment variables or `.env`. See [`app/core/config.py`](app/core/config.py) and [`.env.example`](.env.example).

| Variable | Default | Notes |
| --- | --- | --- |
| `ENVIRONMENT` | `local` | If not `local`, `test` or `ci`, a strong `JWT_SECRET` is required |
| `DATABASE_URL` | `postgresql+asyncpg://…/yron` | asyncpg URL |
| `JWT_SECRET` | dev value | 32+ random characters in production |
| `ACCESS_TOKEN_TTL_MINUTES` / `REFRESH_TOKEN_TTL_DAYS` | 15 / 30 | |
| `CORS_ORIGINS` | `[]` | JSON list |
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
| Auth | `POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `/auth/logout-all`, `/auth/change-password`, `/auth/oauth/{provider}` (501, reserved) |
| Profile | `GET/PATCH/DELETE /me`; avatar: `POST /me/avatar/upload-url`, then `POST /me/avatar` to confirm; `DELETE /me/avatar` |
| Exercises | `GET /exercises` (`q`, `muscle`, `equipment`, `difficulty`, `scope=all\|global\|custom`, paging), `GET /exercises/taxonomy`, `GET /exercises/{id or slug}`, `POST /exercises`, `PUT/DELETE /exercises/{id}` (custom only) |
| Exercise media | `POST /exercises/{id}/media/upload-url`, `POST /exercises/{id}/media/{media_id}/complete`, `DELETE /exercises/{id}/media/{media_id}` (owner, or admin for global exercises) |
| Admin | `GET/POST /admin/exercises`, `GET/PUT/DELETE /admin/exercises/{id}`: global exercises with all translations |
| Programs | `GET/POST /programs`, `GET /programs/active`, `GET/PUT/PATCH/DELETE /programs/{id}`, `POST /programs/{id}/activate`, `POST /programs/{id}/deactivate` |
| Workouts | `GET/POST /workouts` (`from`, `to`, `program_id`, paging), `GET/PUT/PATCH/DELETE /workouts/{id}` |
| Stats | `GET /stats/summary`, `/stats/volume?bucket=day\|week\|month`, `/stats/exercises/{id}/trend?metric=max_weight\|e1rm\|volume\|max_reps`, `/stats/personal-bests`, `/stats/contributions`, `/stats/dashboard` |
| Sync | `GET /sync/pull?cursor=&limit=`, `POST /sync/push` |

The interactive docs at `/docs` show the full schemas.

### Errors

Every error uses the same envelope, aligned with the app's `ApiException`:

```json
{ "error": { "code": "not_found", "message": "Program not found", "details": null } }
```

Common codes: `validation_error` (422, `details` lists the field errors), `unauthorized`, `invalid_credentials`, `token_expired`, `invalid_refresh_token`, `refresh_token_reused`, `upload_missing`, `unknown_exercise`, `slug_taken`, `forbidden`, `not_found`, `conflict`, `email_taken`, `not_implemented`.

### Auth flow

1. `register` or `login` returns `{access_token, refresh_token, expires_in, user}`.
2. Access tokens are short-lived JWTs (HS256).
3. Refresh tokens are opaque and only their hash is stored. Each `refresh` **rotates** the token. Presenting an already-rotated token is treated as theft: the whole token family is revoked and the call returns `401 refresh_token_reused`.
4. `logout` revokes the current family. `logout-all` and `change-password` revoke every session.
5. Social login will add rows to `auth_identities` (`provider`, `subject`). `users.password_hash` is nullable for that reason.

### Media upload flow

1. `POST …/upload-url` with `{content_type, size_bytes, …}` returns `{object_key, upload_url, method: "PUT", headers, expires_in}`. For exercise media it also returns a pending `media_id`.
2. The client `PUT`s the bytes directly to storage with the given headers.
3. The client confirms with `POST …/complete` (or `POST /me/avatar` with `{object_key}`). The API checks that the object exists and that its size is within limits.
4. Responses include ready-to-use `url`s (presigned GETs, or CDN URLs when `S3_PUBLIC_BASE_URL` is set). An exercise's media can be `image`, `thumbnail` or `animation` and can be tied to a step via `step_index`. Exercise images can be added later without schema changes.

### Offline-first sync

- **IDs**: clients generate UUIDs for programs, days, exercises, sets, workouts and custom exercises. `PUT /programs/{id}` and `PUT /workouts/{id}` are idempotent upserts. `POST` also accepts an optional `id`.
- **Versions**: every syncable row (user profile, program, workout, custom exercise) gets a `version` from a global Postgres sequence (`sync_version_seq`) on each write, plus `updated_at`.
- **Tombstones**: deletes are soft (`deleted_at` set, version bumped), so other devices learn about them.
- **Pull**: `GET /sync/pull?cursor=N` returns everything with `version > N` (including tombstones and global library changes), along with the new `cursor` and `has_more`. Repeat until `has_more` is false and store the `cursor`.
- **Push**: `POST /sync/push` with `{changes: [{entity, op: upsert|delete, id, data}]}`, up to 500 changes, where `entity` is `exercise | program | workout | profile` and `data` has the same shape as the REST bodies. Changes are applied in dependency order (exercises, then programs, then workouts, then profile), each in its own savepoint. Per-change results (`applied` with the new `version`, or `error`) come back in request order.
- **Conflicts**: last write wins per record, ordered by server arrival. The server-assigned version is authoritative. Clients should pull after pushing and overwrite their local copies.

### Stats semantics

- Volume = Σ weight × reps over completed, non-warmup sets, converted to the requested unit (defaults to the profile's).
- e1RM uses the Epley formula `w × (1 + reps/30)`.
- Dates are local dates in the user's timezone.
- **Contributions** returns one entry per day in the range, with `count`, `volume`, `duration` and a `level` from 0 to 4. The level is the percentile rank of that day's count among active days (GitHub style). It also returns totals, the current and longest day streaks, and weekly streaks measured against the weekly goal. Defaults to the last 365 days.
- `dashboard` combines the summary, weekly volume, trends for the chosen exercises and personal bests in one call. It matches the app's progress dashboard.

## Project layout

```
app/
  api/v1/        routers (auth, users, exercises, admin, programs, workouts, stats, sync, health)
  core/          config, errors, security (JWT/argon2), i18n
  db/            engine/session, declarative base
  models/        SQLAlchemy models
  schemas/       Pydantic request/response models
  services/      business logic (one module per domain), storage abstraction
  seed/          exercise library seed (data/exercises.json) — `python -m app.seed`
  cli.py         admin CLI
alembic/         migrations
tests/           pytest suite (httpx ASGI client against Postgres, fake storage)
```

## Known limitations / TODO

- No password reset or email verification yet (`email_verified` is stored). The social sign-in endpoint is a 501 stub.
- No rate limiting. Add it at the gateway or with middleware before going public.
- Sync conflict resolution is last-write-wins by arrival. `client_updated_at` is stored but not compared.
- A pull cursor can in rare cases skip a row whose transaction commits after a higher version has already been pulled (a global sequence plus concurrent writers). Clients doing a periodic full resync, or a future `xmin`-based watermark, would close this gap.
- Streaks are computed only within the requested date range.
- Upload sizes are validated after the upload (HEAD on confirm), not enforced by the presigned PUT.
- Images for the seeded exercises aren't added yet. Upload them through the admin media endpoints.
