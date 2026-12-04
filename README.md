# nocthost

Official Python client for the [NoctHost](https://nocthost.com) API.
Deploy and manage hourly-billed cloud servers on Hetzner, Vultr,
DigitalOcean, Linode and OVHcloud from one account and one prepaid balance.

- Zero dependencies, standard library only (`urllib`)
- Python 3.9 or newer
- Fully typed (`py.typed`)

Full API reference: https://nocthost.com/docs/api

## Install

```sh
pip install nocthost
```

## Quick start

Create a personal API key in the dashboard under Profile, API keys. It starts with `nh_`.
Keep it out of source control; the client also reads it from the `NOCTHOST_API_KEY`
environment variable.

```python
import os
from nocthost import NoctHost

client = NoctHost(os.environ["NOCTHOST_API_KEY"])

billing = client.billing.get()
print("Balance ${balance}, spending ${hourlySpend}/h".format(**billing))

server = client.servers.create(
    label="my-bot",
    plan_id="vc2-1c-1gb",
    region_id="ams",
    provider_id="vultr",
    password=os.environ["ROOT_PASSWORD"],
)

ready = client.wait_for_active(server["id"], timeout=600)
print("ssh root@" + ready["ipv4"])
```

## Configuration

```python
client = NoctHost(
    "nh_...",                                   # default: NOCTHOST_API_KEY
    base_url="https://api.nocthost.com/v1",
    public_base_url="https://nocthost.com/api/public/v1",
    timeout=60.0,                               # seconds, per request
    max_retries=2,                              # see "Retries and idempotency" below
    headers={"X-Trace": "1"},                   # extra headers on every request
)
```

Every request sends `User-Agent: nocthost-python/<version>` and
`X-NoctHost-Client: sdk-python/<version>`.

## Retries and idempotency

`servers.create`, `servers.create_bulk`, `backups.restore` and `load_balancers.create`
send an `Idempotency-Key` header (a fresh UUID per call). The same key is reused on every
retry, so a retried deploy never creates a second server. Pass your own key to make a
call safe to repeat across process restarts:

```python
client.servers.create(label="web-1", plan_id="vc2-1c-1gb", region_id="ams",
                      ssh_key=pubkey, idempotency_key="deploy-web-1-2026-12-04")
```

Within 24 hours the same key and body return the first response; the same key with a
different body raises `NoctHostError` with code `idempotency_mismatch` (422, never retried).

Retry policy (up to `max_retries`, honoring `Retry-After` up to 60 s, otherwise
exponential backoff):

- calls with an idempotency key: network errors, timeouts, 500/502/503/504, 409
  `in_progress`, 429
- GET: 429, 5xx, network errors
- other writes: 429 only

## Methods

Responses are plain `dict`s with the API's own keys (camelCase), described by the
TypedDicts exported from the package (`Server`, `Backup`, `Billing`, ...). Money and
prices are decimal strings in USD (`"9.96"`). Methods unwrap the response envelope:
`servers.list()` returns the list, not `{"servers": [...]}`.

### Account

| Method | HTTP | Returns |
| --- | --- | --- |
| `client.me()` | `GET /auth/me` | `User`: `id`, `email`, `balance` |
| `client.billing.get()` | `GET /billing` | `Billing`: `balance`, `hourlySpend` |

### Servers

| Method | HTTP | Returns |
| --- | --- | --- |
| `client.servers.list(tag=, label=, status=, provider=)` | `GET /servers` | `list[Server]` (all non-destroyed) |
| `client.servers.list(limit=, cursor=, ...)` / `list_page(...)` | `GET /servers` | one page: `{"servers", "nextCursor", "reipEnabled"}` |
| `client.servers.iter(..., page_size=100)` | `GET /servers` | iterator over every server, page by page |
| `client.servers.get(id)` | `GET /servers/{id}` | `Server` |
| `client.servers.create(...)` | `POST /servers` | `Server` with status `PROVISIONING` |
| `client.servers.create_bulk(count=..., ...)` | `POST /servers/bulk` | `list[Server]`, up to 10 |
| `client.servers.quote(plan_id=..., region_id=..., ...)` | `POST /servers/quote` | price and whether the balance `covers` it |
| `client.servers.update(id, label=, tags=, metadata=, traffic_cap_gb=, traffic_cap_action=)` | `PATCH /servers/{id}` | `Server` |
| `client.servers.destroy(id, reason=None, reason_note=None)` | `DELETE /servers/{id}` | `{"ok": True}` |
| `client.servers.providers()` | `GET /servers/providers` | `{"providers": [...], "outages": {...}}` |
| `client.servers.reboot(id)` | `POST /servers/{id}/reboot` | `Server` |
| `client.servers.stop(id)` | `POST /servers/{id}/stop` | `Server` |
| `client.servers.start(id)` | `POST /servers/{id}/start` | `Server` |
| `client.servers.set_root_password(id, password)` | `POST /servers/{id}/root-password` | `{"password", "matchesRequested", "note"}` |
| `client.servers.console_link(id)` | `POST /servers/{id}/console-link` | `{"url", "expiresAt"}` |
| `client.servers.bandwidth(id)` | `GET /servers/{id}/bandwidth` | `{"usedGb", "capGb"}` |
| `client.servers.reip(id, password)` | `POST /servers/{id}/reip` | `Server`, poll until `reipInProgress` is false |
| `client.servers.reinstall(id, confirm=label, password=..., ssh_key=None)` | `POST /servers/{id}/reinstall` | `{"server", "passwordSource"}` |
| `client.servers.nocthost_plans()` | `GET /servers/nocthost/plans` | NoctHost Cloud sizes and prices |
| `client.servers.attach_public_ipv4(id, keep_ports=None)` | `POST /servers/{id}/public-ipv4` | `{"ipv4", "hourlyPrice"}` |
| `client.servers.detach_public_ipv4(id)` | `DELETE /servers/{id}/public-ipv4` | `{"ok", "nat"}` |
| `client.servers.wait_for_active(id, timeout=600, interval=5)` | polls `GET /servers/{id}` | `Server` once `ACTIVE` |

`client.wait_for_active(...)` is the same helper on the client itself.

`create` takes keyword arguments:

| Argument | API field | Notes |
| --- | --- | --- |
| `label` | `label` | Latin letters, digits, dot, dash, underscore |
| `plan_id` | `planId` | |
| `region_id` | `regionId` | |
| `password` | `password` | 12-72 printable ASCII, no spaces; optional for Windows |
| `provider_id` | `providerId` | optional, see `servers.providers()` |
| `os_id` | `osId` | optional, default Ubuntu 22.04; or `app_slug`, not both |
| `app_slug` | `appSlug` | optional one-click app (Vultr) |
| `ssh_key` | `sshKey` | optional public key for root |
| `billing_cycle` | `billingCycle` | optional, `"hourly"` (default) or `"monthly"` |
| `expected_monthly_usd` | `expectedMonthlyUsd` | required with monthly on regular sizes |
| `ssh_password_login` | `sshPasswordLogin` | `False` needs `ssh_key` |
| `auto_backup` | `autoBackup` | optional |
| `tags` | `tags` | up to 10, lowercase `[a-z0-9._:-]` |
| `metadata` | `metadata` | flat string map, up to 32 keys |
| `traffic_cap_gb`, `traffic_cap_action` | `trafficCapGb`, `trafficCapAction` | `"throttle"` or `"stop"` |
| `public_ipv4` | `publicIpv4` | NoctHost Cloud only |
| `idempotency_key` | header `Idempotency-Key` | optional, generated when omitted |

Any other keyword argument is sent as is, so fields added to the API later work without
an upgrade. `create_bulk` takes the same arguments plus `count` (1 to 10). Labels get
`-1..-N` suffixes.

`update` sends only the arguments you pass. `metadata=None` clears the metadata and
`traffic_cap_gb=None` removes the traffic cap.

Deploys are asynchronous. Check `servers.providers()` or `servers.quote(...)` before
picking a provider and region, then poll with `wait_for_active`. It raises
`NoctHostError` with code `server_failed` at once if the server lands in `ERROR`,
`ARCHIVED`, `SUSPENDED` (balance ran out), `STOPPED` or is being destroyed, and
`wait_timeout` after `timeout` seconds. Unknown statuses keep it waiting, and up to
`max_transient_errors=5` network, 5xx or 429 failures in a row are tolerated.

A NoctHost Cloud server without a public IPv4 has `ipv4` set to None and a `nat` object:
connect with `ssh -p <nat["sshPort"]> root@<nat["ipv4"]>`.

Server statuses: `PROVISIONING`, `ACTIVE`, `STOPPED`, `SUSPENDED`, `ARCHIVED`,
`DESTROYING`, `DESTROYED`, `ERROR`. A stopped server is still billed while it exists.

### Backups

Full disk snapshots, kept for 7 days.

| Method | HTTP | Returns |
| --- | --- | --- |
| `client.backups.list(server_id=None)` | `GET /backups` | `list[Backup]` |
| `client.backups.create(server_id)` | `POST /backups` | `Backup` with status `PENDING` |
| `client.backups.restore(id, password=..., plan_id=None)` | `POST /backups/{id}/restore` | new `Server` (new IP) |
| `client.backups.delete(id)` | `DELETE /backups/{id}` | `{"ok": True}` |

### Load balancers

| Method | HTTP | Returns |
| --- | --- | --- |
| `client.load_balancers.list()` | `GET /load-balancers` | `list[LoadBalancer]` |
| `client.load_balancers.get(id)` | `GET /load-balancers/{id}` | `LoadBalancer` |
| `client.load_balancers.create(label=, region_id=, forwarding_rules=, backend_server_ids=, balancing_algorithm=None)` | `POST /load-balancers` | `LoadBalancer` with status `PROVISIONING` |
| `client.load_balancers.set_backends(id, server_ids)` | `POST /load-balancers/{id}/backends` | `LoadBalancer` |
| `client.load_balancers.delete(id)` | `DELETE /load-balancers/{id}` | `{"ok": True}` |

### Webhooks

| Method | HTTP | Returns |
| --- | --- | --- |
| `client.webhooks.list()` / `event_types()` | `GET /webhooks` | endpoints / event names |
| `client.webhooks.create(url, events=None)` | `POST /webhooks` | `{"webhook", "secret"}`, the secret is shown once |
| `client.webhooks.update(id, url=, events=, enabled=)` | `PATCH /webhooks/{id}` | `Webhook` |
| `client.webhooks.rotate_secret(id)` | `POST /webhooks/{id}/rotate-secret` | `{"webhook", "secret"}` |
| `client.webhooks.test(id)` | `POST /webhooks/{id}/test` | `{"ok", "responseCode", "error", "delivery"}` |
| `client.webhooks.deliveries(id)` | `GET /webhooks/{id}/deliveries` | recent deliveries |
| `client.webhooks.delete(id)` | `DELETE /webhooks/{id}` | `{"ok": True}` |

Verify each delivery against the raw body before parsing it:

```python
import nocthost

raw = request.get_data()  # bytes, exactly as received
if not nocthost.verify_signature(raw, request.headers.get("X-NoctHost-Signature"), secret):
    abort(400)
event = nocthost.construct_event(raw, request.headers.get("X-NoctHost-Signature"), secret)
```

`verify_signature` returns False on a bad signature, a malformed header or a timestamp
more than `tolerance=300` seconds away. `construct_event` raises `NoctHostError` with
code `invalid_signature` instead.

### Public catalog (no API key)

| Method | HTTP | Returns |
| --- | --- | --- |
| `client.public.deployable()` | `GET https://nocthost.com/api/public/v1/deployable` | clouds, cities, sizes and prices available now |
| `client.public.gpus(...)` | `GET https://nocthost.com/api/public/v1/gpus` | GPU offers |

`gpus` filters: `gpu_model`, `min_vram_gb`, `continent`, `max_hourly_usd`, `cloud`.

```python
offers = NoctHost().public.gpus(gpu_model="L40S", continent="Europe")["offers"]
```

### Low level

`client.request(method, path, body=None, query=None)` calls any other endpoint from the
[API reference](https://nocthost.com/docs/api) with the same auth, retries and errors.

## Errors

Every failure raises `NoctHostError`:

```python
from nocthost import NoctHost, NoctHostError

try:
    client.servers.get("does-not-exist")
except NoctHostError as err:
    print(err.status)       # HTTP status, 0 if no response
    print(err.code)         # API code ("not_found", "insufficient_balance", ...) or "http",
                            # or "network", "timeout", "wait_timeout", "server_failed", "missing_api_key"
    print(err.message)      # the API's error text when it sent one
    print(err.details)      # validation details, if any
    print(err.request_id)   # x-request-id, quote it when contacting support
    print(err.body)         # parsed error body
    print(err.retry_after)  # seconds, from Retry-After
```

- `401`: missing, expired or revoked key
- `429`: rate limited (300 requests per minute per key). The client retries with backoff
  before raising.

## Development

```sh
python3 -m pytest   # or: python3 -m unittest
```

## Links

- Website: https://nocthost.com
- API docs: https://nocthost.com/docs/api
- OpenAPI spec: https://nocthost.com/openapi.json

## License

MIT, see [LICENSE](./LICENSE).
