# Changelog

## 0.2.0 (2026-12-04, not released yet)

- Default `base_url` is now `https://api.nocthost.com/v1`. Pass the old URL to keep calling unversioned paths.
- Every request sends `X-NoctHost-Client: sdk-python/0.2.0` next to `User-Agent: nocthost-python/0.2.0`.
- `Idempotency-Key` (UUID v4) sent automatically by `servers.create`, `servers.create_bulk`, `backups.restore`
  and `load_balancers.create`; pass `idempotency_key=` to use your own. The same key is reused on every retry.
- Calls with a key retry on network errors, timeouts, 500/502/503/504, 409 `in_progress` and 429.
  GET retries on 429, 5xx and network errors (500 added). Other writes retry on 429 only. 422 is never retried.
  `Retry-After` (seconds or HTTP date) is honored, capped at 60 s.
- `NoctHostError`: `code` is the API's error code when the body has one (`not_found`, `insufficient_balance`,
  `idempotency_mismatch`, ...); new `details` and `request_id` (from `x-request-id`). All API error body shapes
  are parsed, including the Fastify default `{statusCode, error, message}`.
- Servers: `quote`, `update` (PATCH; `metadata=None` / `traffic_cap_gb=None` clear), `list(tag=, label=, status=,
  provider=, limit=, cursor=)`, `list_page`, `iter` (auto pagination), `console_link`, `bandwidth`, `reip`,
  `reinstall`, `attach_public_ipv4(keep_ports=)`, `detach_public_ipv4`, `nocthost_plans`; `destroy(reason=, reason_note=)`.
- `create`: `password` is optional (Windows, or SSH key only); new arguments `tags`, `metadata`, `traffic_cap_gb`,
  `traffic_cap_action`, `ssh_password_login`, `auto_backup`, `public_ipv4`, `app`, `expected_setup_usd`.
- New `client.load_balancers` (list, get, create, set_backends, delete) and `client.webhooks` (list, event_types,
  create, update, rotate_secret, test, deliveries, delete).
- `nocthost.verify_signature(raw_body, header, secret, tolerance=300, now=None)` and `nocthost.construct_event(...)`
  for webhook deliveries.
- `wait_for_active` fails at once on `SUSPENDED`, `STOPPED` and `ARCHIVED` (as well as `ERROR` and destroy states),
  keeps waiting on unknown statuses and tolerates up to 5 consecutive transient errors (`max_transient_errors=`).
- Types: `Server` gains `nat`, `tags`, `metadata`, `trafficCap`, `app`, `autoRenew`, `reipInProgress`, ...;
  `BackupStatus` includes `ERROR`; new `Quote`, `ServerPage`, `LoadBalancer`, `Webhook` and others.
- CI runs the tests on every push and pull request.

## 0.1.0 (2026-11-18)

First release.

- `NoctHost` client with API key auth (`nh_...` or `NOCTHOST_API_KEY`)
- Account: `me()`, `billing.get()`
- Servers: `list`, `get`, `create`, `create_bulk`, `destroy`, `providers`, `reboot`, `stop`, `start`, `set_root_password`
- `wait_for_active(id, timeout, interval)` polling helper
- Backups: `list`, `create`, `restore`, `delete`
- Public catalog without a key: `public.deployable()`, `public.gpus(...)`
- `NoctHostError` with `status`, `code`, `body`, `retry_after`
- Automatic retries on 429 (all methods) and on 502/503/504 or network errors (GET only)
- Standard library only, typed (`py.typed`), Python 3.9+
