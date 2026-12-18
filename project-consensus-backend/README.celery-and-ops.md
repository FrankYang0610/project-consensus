# Backend operations

Read [the initialization and upgrade guide](README.md) before changing a
catalog. Schema deployment and reviewed teacher synchronization are separate
operations. Neither belongs in the web or worker startup command.

## Local services

Run `NO_RUN=1 bash scripts/dev-restart.sh` from the backend directory. It
installs the hashed runtime, creates a private `.env` only on first use and
waits up to 90 seconds for PostgreSQL 17 and Redis 8.2 to be healthy.
Use `bash scripts/dev-restart.sh` without `NO_RUN` to start the loopback web
server. The restart script preserves the volumes and skips migrations.
`dev-reset.sh` requires a local Docker socket. Before deleting both volumes
and migrating it checks that Django targets the Compose database on localhost
or 127.0.0.1, using the configured database name and published port. An
exported `DATABASE_URL` overrides the local `.env` file.

Compose publishes ports on 127.0.0.1. To isolate a second stack, give it a
distinct `COMPOSE_PROJECT_NAME`, `LOCAL_POSTGRES_CONTAINER` and
`LOCAL_REDIS_CONTAINER`. Set `LOCAL_POSTGRES_PORT` and `LOCAL_REDIS_PORT`
and update the corresponding URLs in that checkout. Verify the bindings with
`docker compose ps`. Editing the Compose file alone leaves running containers
unchanged. The sample credentials in [env.example](env.example) are local only.

Compose and CI pin the same PostgreSQL and Redis images. For a patch update,
review both projects' release notes and update the tags and multi-platform
image digests together. On an existing stack, verify the project name,
mounts and a restore of each backup before changing images. Test the new
versions on the restored copies, including collation and index checks for
PostgreSQL. Run `docker compose up -d --wait db redis` to keep the existing
named volumes. Verify both ports and application access after the restart.

## Web and worker configuration

Use service variables based on [.env.example](.env.example). Keep a stable
secret key, `DEBUG=False`, an explicit `ALLOWED_HOSTS` list and an HTTPS
`FRONTEND_BASE_URL`. Set both allowed origins lists to the exact web origins.
See [browser sessions](../documentations/CSRF.md) before changing cookie scope.

The proxy must replace forwarding headers and prevent direct origin access.
Railway detection uses `RAILWAY_ENVIRONMENT_ID`. It enables
`TRUST_PROXY_HTTPS` for the terminating proxy and `TRUST_REAL_IP` for
`X-Real-IP`. Verify both at the actual ingress. For other environments,
enable each only after confirming that header is reliable. Leave
`USE_X_FORWARDED_HOST` off. Choose either the real-IP header or a known
`TRUSTED_PROXY_COUNT` for DRF. The default count is zero.

The health probe uses `/api/health/`. Other routes redirect to HTTPS by
default outside debug. HSTS starts at 300 seconds. Increase it only after
checking TLS on the deployed domains. Include subdomains or request preload
only after reviewing those commitments. CI exercises the opt-in configuration.

Run `python manage.py check --deploy` with the deployment settings. Investigate
warnings before release. Build static assets with
`python manage.py collectstatic --noinput`. Confirm the migration plan on
the actual target before applying it once. Keep `SEED_DEMO_DATA=false`.

## Redis and mail

Use private Redis with access controls and encrypted transport when appropriate.
The local examples use separate database numbers for each workload.
Database numbers separate keys but still share memory and eviction policy.

| Setting | Purpose |
| --- | --- |
| `CACHE_URL` | Shared verification digests, attempt budgets, reset sessions and throttles across all web processes |
| `CELERY_BROKER_URL` | Queue for workers using the same broker and mail configuration as the web service |
| `NOTIFICATIONS_REDIS_URL` | Ordered events, sequence counters and replay lists for live notifications |

An in-process cache splits rate limits and one-time state between workers.
Do not clear the shared cache during a catalog update. For notifications use a
Redis service that supports multi-key Lua scripts, lists and Pub/Sub. The
current keys assume a single shard. Enable `NOTIFICATIONS_SSE_ENABLED` only
with ASGI, a streaming proxy and a working notification Redis. Verify
`/api/notifications/sse_status/` and a signed-in stream. Ordinary inbox
requests remain available without streaming.

For email enable `EMAIL_ENABLED`, set `RESEND_API_KEY` and verify the sender
domain, From and Reply-To addresses. To send asynchronously, set
`EMAIL_USE_CELERY=true` and run `bash scripts/start-celery.sh` as a separate
worker. Set `CELERY_WORKER_CONCURRENCY` to fit the available memory.
Check a fresh worker with `celery -A config inspect ping`.

Celery retries startup connections. Mail tasks ignore results and retry
delivery errors up to three times with exponential backoff and jitter.
A broker connection failure while dispatching triggers synchronous delivery.
Late acknowledgement permits redelivery after worker failure. Task argument
representations are redacted, but the broker message contains delivery data.
Restrict queue, logs and monitoring access. Test with a controlled mailbox.
A generic public success response cannot confirm mail delivery.

## Client rollout

Deploy browser and native clients with the CSRF bootstrap first. Keep the
existing cookie domains during that step. Release the updated API and mail
worker together and verify both old and new reset links. Verification codes and
reset session state issued by older code may need to be requested again.
Check host-only cookies on the real domains before retiring domain cookies.
Validate uploads against a dedicated media host and set matching frontend and
backend image allowlists. See [core](core/README.md) and
[accounts](accounts/README.md) for the API contracts.
