## project-consensus-backend

### Getting Started

Use Python 3.13 and Docker Compose v2. From the repository root, prepare
the local virtual environment and start PostgreSQL and Redis.

```bash
cd project-consensus-backend
NO_RUN=1 bash scripts/dev-restart.sh
source .venv/bin/activate
python manage.py check
```

On first use the script generates a private `.env` with a random key from
[env.example](env.example). It preserves any existing file and data. Review
the target in `DATABASE_URL` before migrating. For a separate Compose project
override the container names, ports and URLs together as described in the
[operations guide](README.celery-and-ops.md).

For deployment, provide configuration through the service. See
[.env.example](.env.example), the [Vercel and Railway release workflow](../documentations/production-plan.md#2-从公开仓到部署仓)
and the [teacher release guide](teachers/INCREMENTAL_SYNC.md).

#### Choose the catalog initialization path

For an existing database, verify the migration history and the approved forward
plan first. When both historical catalog imports are already applied, ordinary
`migrate` skips them. Apply the reviewed JSON separately using
[`sync_teacher_release`](../documentations/production-plan.md#单独执行教师更新).
Direct `migrate` also stops before a pending legacy import if the
target table is already populated. Investigate the migration records on an
isolated restore before proceeding. A checkout without the private data can
also run schema-only CI.

```bash
python manage.py showmigrations teachers courses core
python manage.py migrate --plan
python manage.py migrate
```

For a **new local database that must reproduce existing course links**, use
`scripts/restore_catalog_bootstrap.py` with the approved private baseline asset,
its independently recorded manifest SHA256 and a new, empty Docker database.
Run `--validate-only`, then `--apply` with a new receipt directory. Point Django
at that target, verify the restored history, and run the approved forward
migrations. The baseline preserves teacher UUIDs and teacher-course links.

To **test the original JSON initialization** separately, start in a clean backend
checkout with a local copy of the data Git repository containing commit
`ac0408d` and its materialized LFS object. With the backend venv activated,
set `SEED_REPOSITORY` to that repository, `INIT_RELEASE` to a new private path
outside the checkout, and configure the environment for a new local database.

```bash
python scripts/prepare_catalog_initialization.py --seed-repository "$SEED_REPOSITORY" --output "$INIT_RELEASE"
cd "$INIT_RELEASE"
python manage.py migrate --noinput
```

The packager takes code paths from the Git index and reads the working tree.
Use a clean checkout. Local environment files and the data checkout are excluded.
For a frozen copy without Git, supply `--code-manifest /private/code.json`
with `{"version": 1, "files": {"manage.py": "<sha256>", ...}}` outside the source.
Only the verified historical JSON is installed under `database/`; the required
LFS object must already exist locally. Save the generated
`catalog-initialization-manifest.json` beside the test report.

The legacy matching algorithm can assign different teacher links on a fresh
run. Keep `teacher-source-manifest.json` and the reviewed rosters in the private
local build environment. Only the exported JSON and its independently approved
SHA-256 are needed for the target command. Seeding from modern rosters would
truncate URLs and discard repeated email entries. Django checks for that
mistake before applying the seed, including when only roster files are deployed.

#### Start the development server
```bash
python manage.py runserver
```

The API will be available at [http://127.0.0.1:8000](http://127.0.0.1:8000). Verify by visiting [http://127.0.0.1:8000/api/health/](http://127.0.0.1:8000/api/health/) which should return `{"status":"ok"}`.

---

### Application layout

[config/urls.py](config/urls.py) mounts each app. The API views validate requests
and call domain services. The catalog commands live in
[core](core/management/commands/) and [teachers](teachers/management/commands/).
See the module guides below for data contracts, serializer fields and examples.

### API Endpoints Overview

#### Core Endpoints
- `GET /api/health/` - Health check endpoint
- `GET /api/search/` - Global search across courses, teachers, forum posts, wiki, and users
- `POST /api/upload/image/` - Image upload to Cloudflare R2 storage

#### [Accounts](accounts/README.md)

- `GET /api/accounts/csrf/` returns a masked token for session writes
- `POST /api/accounts/login/`, `register/`, `send_verification_code/`, `logout/`
- `GET /api/accounts/me/` and `PATCH /api/accounts/profile/`
- `POST /api/accounts/password-reset/request/`, `password-reset/confirm/`, `password-change/`

#### Courses and reviews

- `GET /api/courses/`, `/api/courses/{courseId}/`, `/api/courses/departments/`
- `POST /api/courses/{courseId}/reviews/` and `/api/courses/{courseId}/vote/`
- `GET /api/reviews/?courseId={courseId}` and `GET /api/replies/?review={reviewId}`
- `POST /api/reviews/{id}/toggle_like/` and `/api/replies/{id}/toggle_like/`

#### Teachers

- `GET /api/teachers/`, `/api/teachers/{id}/`, `/api/teachers/{id}/courses/`
- [Directory search](teachers/SEARCH.md) uses `GET /api/teachers/search-splink/?q=...`

#### Forum Endpoints (`/api/forum/`)
- `GET /api/forum/posts/` - List forum posts
- `POST /api/forum/posts/` - Create forum post
- `GET /api/forum/posts/{id}/` - Get forum post detail
- `PUT /api/forum/posts/{id}/` - Update forum post
- `DELETE /api/forum/posts/{id}/` - Delete forum post
- `GET /api/forum/comments/` - List forum comments
- `POST /api/forum/comments/` - Create forum comment
- `GET /api/forum/comments/position/` - Get comment position in feed

#### Wiki and notifications

- `GET /api/wiki/categories/`, `/api/wiki/pages/`, `/api/wiki/pages/{slug}/?language=en`
- Wiki writes require staff status and the corresponding model permission.
- `GET /api/notifications/` and `/api/notifications/unread_count/`
- `POST /api/notifications/mark_read/`, `mark_all_read/`, `delete_read/`
- `GET /api/notifications/stream/` requires an authenticated session and SSE over ASGI.

See the [operations guide](README.celery-and-ops.md) for HTTPS, Redis, email and uploads.

### Common Commands

#### Docker / Database
```bash
docker compose up -d                 # Start database
docker compose stop                  # Stop database
docker compose logs -f db            # Follow database logs
docker exec -it dj_db17 psql -U postgres -d appdb   # Enter psql shell
```

#### Django
```bash
python manage.py makemigrations      # Generate migration files
python manage.py migrate             # Apply migrations
python manage.py check               # Check configuration
python manage.py showmigrations      # Show migration status
python manage.py runserver           # Start development server
python manage.py createsuperuser     # Create admin user
```

#### Development Scripts
```bash
# Reset development environment (recreates DB, runs migrations, starts server)
# Also see section: `dev-reset` Script
bash scripts/dev-reset.sh

# Reset without starting server
NO_RUN=1 bash scripts/dev-reset.sh

# Restart development server
bash scripts/dev-restart.sh

# Start Celery worker (for async tasks)
bash scripts/start-celery.sh
```

#### `dev-reset` Script

**⚠️ Warning: Only use this script in your local environment!**

The reset checks seed compatibility, prepares the virtual environment and
removes **both** local Compose volumes. It waits for both services to pass
their health checks before migrating. For an occupied web port set
`RUNSERVER_PORT`. Use `dev-restart.sh` to keep the current data.

### Troubleshooting

**Database not healthy:**
- Ensure Docker Desktop is running
- Check logs: `docker compose logs db`
- For a busy port, adjust `LOCAL_POSTGRES_PORT` or `LOCAL_REDIS_PORT` and the matching URLs in `.env`

**Migration fails:**
- Ensure database is healthy: `docker compose ps`
- Verify `DATABASE_URL` in `.env` matches Docker Compose configuration
- Preview migrations: `python manage.py migrate --plan`

**CORS / CSRF errors:**
- Add frontend origin to `CORS_ALLOWED_ORIGINS` in `.env`
- Add frontend origin to `CSRF_TRUSTED_ORIGINS` in `.env` (for cookie-based auth)

**Import errors:**
- Ensure virtual environment is activated: `source .venv/bin/activate`
- Run `python -m pip install --require-hashes --only-binary :all: -r requirements.txt`

---

### Tests and dependencies

[CI](../.github/workflows/ci.yml) uses PostgreSQL 17 and Redis 8.2, checks
the HTTPS settings, static assets and Celery transport, migrates an empty public
checkout, then runs the Django and offline suites. The frontend job is separate.

```bash
python manage.py makemigrations --check --dry-run
python manage.py test --settings=config.catalog_test_settings --noinput
python -m unittest discover -s scripts/tests -v
```

The test runner skips only the historical catalog data imports and creates a
disposable database. Do not name it after an existing database. Automatic
vacuuming is off on the three disposable teacher tables to make lock tests
deterministic. Tests take the real conflicting locks on separate connections.
Full initialization and upgrade rehearsals require separate, fixed inputs.

Edit `requirements.in` and regenerate `requirements.txt` with
`FORCE_COMPILE=1 NO_RUN=1 bash scripts/dev-restart.sh`. Review both files,
install the lock in a clean environment and run `python -m pip check`.

### Architecture Notes

- **Framework**: Django 5 + Django REST Framework (DRF)
- **Database**: PostgreSQL 17 (via Docker)
- **Task Queue**: Celery with Redis broker
- **Storage**: Cloudflare R2 (S3-compatible) for images
- **Email**: Resend API for transactional emails
- **API Format**: camelCase JSON responses (aligned with frontend TypeScript types)
- **Authentication**: Session-based authentication with CSRF protection
- **Permissions**: Role-based access control (anonymous, authenticated, staff)

For detailed architecture documentation, see `README.celery-and-ops.md`.

---

### Additional Resources

- **Accounts App**: See `accounts/README.md` for authentication and profile management
- **Courses App**: See `courses/README.md` for course and review system details
- **Forum App**: See `forum/README.md` for forum posts and comments
- **Teachers App**: See `teachers/README.md` for teacher information management
- **Wiki App**: See `wiki/README.md` for wiki knowledge base
- **Core App**: See `core/README.md` for health check and image upload
- **Search App**: See `search/README.md` for global search implementation
- **Celery & Operations**: See `README.celery-and-ops.md` for async tasks and infrastructure
