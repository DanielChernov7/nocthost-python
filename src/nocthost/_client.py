import json
import os
import socket
import time
import uuid
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from ._errors import NoctHostError
from ._types import (
    Backup,
    Bandwidth,
    Billing,
    ConsoleLink,
    DetachIpv4Result,
    LoadBalancer,
    NoctHostPlans,
    OkResponse,
    ProvidersResponse,
    PublicIpv4Result,
    Quote,
    ReinstallResult,
    RootPasswordResult,
    Server,
    ServerPage,
    User,
    Webhook,
    WebhookTestResult,
    WebhookWithSecret,
)
from ._version import __version__

DEFAULT_BASE_URL = "https://api.nocthost.com/v1"
DEFAULT_PUBLIC_BASE_URL = "https://nocthost.com/api/public/v1"
CLIENT_TAG = "sdk-python/{}".format(__version__)

# Fail at once: these never become ACTIVE.
_FAILED_STATUSES = frozenset(["ERROR", "DESTROYING", "DESTROYED", "ARCHIVED"])
_STUCK_MESSAGES = {
    "SUSPENDED": "Server {} is SUSPENDED: the balance ran out. Top up to bring it back.",
    "STOPPED": "Server {} is STOPPED and will not start on its own. Start it with servers.start().",
}
_RETRY_5XX = frozenset([500, 502, 503, 504])
_MAX_RETRY_AFTER = 60.0


class _Unset:
    def __repr__(self) -> str:
        return "UNSET"

    def __bool__(self) -> bool:
        return False


#: Sentinel for "argument not passed", so ``None`` can mean "clear this field".
UNSET: Any = _Unset()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _seg(value: str) -> str:
    if not value:
        raise ValueError("id is required")
    return quote(str(value), safe="")


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        n = float(value)
        return n if n >= 0 else None
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError, IndexError):
        return None


def _error_message(status: int, body: Any) -> str:
    if isinstance(body, dict):
        error = body.get("error")
        message = body.get("message")
        if isinstance(body.get("code"), str) and isinstance(error, str):
            return error
        # Fastify default shape: {statusCode, error: "Not Found", message: "..."}
        if "statusCode" in body and isinstance(message, str) and message:
            return message
        if isinstance(error, str):
            return error
        if isinstance(message, str):
            return message
    if isinstance(body, str) and body.strip():
        return body.strip()[:500]
    if status == 401:
        return "Unauthorized: missing, expired or revoked API key"
    if status == 429:
        return "Rate limited"
    return "HTTP {}".format(status)


def _error_code(body: Any) -> str:
    if isinstance(body, dict) and isinstance(body.get("code"), str) and body["code"]:
        return cast(str, body["code"])
    return "http"


def _parse_body(raw: bytes) -> Any:
    if not raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except ValueError:
        return text


def _drop_none(d: Mapping[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None and v is not UNSET}


def _header(headers: Any, name: str) -> Optional[str]:
    if not headers:
        return None
    try:
        value = headers.get(name)
    except Exception:  # pragma: no cover
        return None
    return value or None


def _create_fields(
    label: Optional[str],
    plan_id: Optional[str],
    region_id: Optional[str],
    password: Optional[str],
    provider_id: Optional[str],
    os_id: Optional[int],
    app_slug: Optional[str],
    ssh_key: Optional[str],
    billing_cycle: Optional[str],
    expected_monthly_usd: Optional[float],
    extra: Mapping[str, Any],
    **more: Any,
) -> Dict[str, Any]:
    body = _drop_none(
        {
            "label": label,
            "planId": plan_id,
            "regionId": region_id,
            "password": password,
            "providerId": provider_id,
            "osId": os_id,
            "appSlug": app_slug,
            "sshKey": ssh_key,
            "billingCycle": billing_cycle,
            "expectedMonthlyUsd": expected_monthly_usd,
            "app": more.get("app"),
            "sshPasswordLogin": more.get("ssh_password_login"),
            "autoBackup": more.get("auto_backup"),
            "expectedSetupUsd": more.get("expected_setup_usd"),
            "publicIpv4": more.get("public_ipv4"),
            "trafficCapGb": more.get("traffic_cap_gb"),
            "trafficCapAction": more.get("traffic_cap_action"),
            "tags": list(more["tags"]) if more.get("tags") is not None else None,
            "metadata": dict(more["metadata"]) if more.get("metadata") is not None else None,
        }
    )
    body.update(_drop_none(extra))
    return body


class Servers:
    """Servers: deploy, inspect, power and destroy."""

    def __init__(self, client: "NoctHost") -> None:
        self._client = client

    # ── listing ──────────────────────────────────────────────────────────

    def list(
        self,
        *,
        tag: Optional[str] = None,
        label: Optional[str] = None,
        status: Optional[str] = None,
        provider: Optional[str] = None,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
    ) -> Union[List[Server], ServerPage]:
        """GET /servers.

        Without ``limit`` and ``cursor`` returns the list of all matching
        non-destroyed servers (as in 0.1.0). With ``limit`` or ``cursor`` returns
        one page: ``{"servers": [...], "nextCursor": str | None, "reipEnabled": bool}``.
        Use :meth:`iter` to walk every page.
        """
        if limit is None and cursor is None:
            query = {"tag": tag, "label": label, "status": status, "provider": provider}
            return self._client.request("GET", "/servers", query=query)["servers"]
        return self.list_page(
            tag=tag, label=label, status=status, provider=provider, limit=limit, cursor=cursor
        )

    def list_page(
        self,
        *,
        tag: Optional[str] = None,
        label: Optional[str] = None,
        status: Optional[str] = None,
        provider: Optional[str] = None,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
    ) -> ServerPage:
        """GET /servers, one page. ``nextCursor`` is None on the last page."""
        query = {
            "tag": tag, "label": label, "status": status, "provider": provider,
            "limit": limit, "cursor": cursor,
        }
        body, headers = self._client._request_full("GET", "/servers", query=query)
        page = dict(body) if isinstance(body, dict) else {"servers": []}
        if page.get("nextCursor") is None:
            page["nextCursor"] = _header(headers, "X-Next-Cursor")
        page.setdefault("servers", [])
        return cast(ServerPage, page)

    def iter(
        self,
        *,
        tag: Optional[str] = None,
        label: Optional[str] = None,
        status: Optional[str] = None,
        provider: Optional[str] = None,
        page_size: int = 100,
    ) -> Iterator[Server]:
        """Yield every matching server, fetching pages of ``page_size`` as needed."""
        cursor: Optional[str] = None
        while True:
            page = self.list_page(
                tag=tag, label=label, status=status, provider=provider,
                limit=page_size, cursor=cursor,
            )
            for s in page.get("servers") or []:
                yield s
            nxt = page.get("nextCursor")
            if not nxt or nxt == cursor:
                return
            cursor = nxt

    def get(self, server_id: str) -> Server:
        """GET /servers/{id}"""
        return self._client.request("GET", "/servers/" + _seg(server_id))["server"]

    # ── deploy ───────────────────────────────────────────────────────────

    def create(
        self,
        *,
        label: str,
        plan_id: str,
        region_id: str,
        password: Optional[str] = None,
        provider_id: Optional[str] = None,
        os_id: Optional[int] = None,
        app_slug: Optional[str] = None,
        ssh_key: Optional[str] = None,
        billing_cycle: Optional[str] = None,
        expected_monthly_usd: Optional[float] = None,
        app: Optional[Mapping[str, Any]] = None,
        ssh_password_login: Optional[bool] = None,
        auto_backup: Optional[bool] = None,
        expected_setup_usd: Optional[float] = None,
        public_ipv4: Optional[bool] = None,
        traffic_cap_gb: Optional[int] = None,
        traffic_cap_action: Optional[str] = None,
        tags: Optional[Sequence[str]] = None,
        metadata: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        **extra: Any,
    ) -> Server:
        """POST /servers: deploy one server. Returns at once with status PROVISIONING.

        An ``Idempotency-Key`` is generated for the call (or pass your own as
        ``idempotency_key``) and reused on every retry, so a retried request
        never deploys twice. ``extra`` keyword arguments are sent as is
        (camelCase), for fields added to the API after this release.
        """
        body = _create_fields(
            label, plan_id, region_id, password, provider_id, os_id, app_slug,
            ssh_key, billing_cycle, expected_monthly_usd, extra,
            app=app, ssh_password_login=ssh_password_login, auto_backup=auto_backup,
            expected_setup_usd=expected_setup_usd, public_ipv4=public_ipv4,
            traffic_cap_gb=traffic_cap_gb, traffic_cap_action=traffic_cap_action,
            tags=tags, metadata=metadata,
        )
        return self._client.request(
            "POST", "/servers", body=body,
            idempotency_key=idempotency_key or _new_idempotency_key(),
        )["server"]

    def create_bulk(
        self,
        *,
        count: int,
        label: str,
        plan_id: str,
        region_id: str,
        password: Optional[str] = None,
        provider_id: Optional[str] = None,
        os_id: Optional[int] = None,
        app_slug: Optional[str] = None,
        ssh_key: Optional[str] = None,
        billing_cycle: Optional[str] = None,
        expected_monthly_usd: Optional[float] = None,
        app: Optional[Mapping[str, Any]] = None,
        ssh_password_login: Optional[bool] = None,
        auto_backup: Optional[bool] = None,
        expected_setup_usd: Optional[float] = None,
        public_ipv4: Optional[bool] = None,
        traffic_cap_gb: Optional[int] = None,
        traffic_cap_action: Optional[str] = None,
        tags: Optional[Sequence[str]] = None,
        metadata: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        **extra: Any,
    ) -> List[Server]:
        """POST /servers/bulk: deploy 1 to 10 identical servers. Labels get -1..-N suffixes."""
        body = _create_fields(
            label, plan_id, region_id, password, provider_id, os_id, app_slug,
            ssh_key, billing_cycle, expected_monthly_usd, extra,
            app=app, ssh_password_login=ssh_password_login, auto_backup=auto_backup,
            expected_setup_usd=expected_setup_usd, public_ipv4=public_ipv4,
            traffic_cap_gb=traffic_cap_gb, traffic_cap_action=traffic_cap_action,
            tags=tags, metadata=metadata,
        )
        body["count"] = count
        return self._client.request(
            "POST", "/servers/bulk", body=body,
            idempotency_key=idempotency_key or _new_idempotency_key(),
        )["servers"]

    def quote(
        self,
        *,
        plan_id: str,
        region_id: str,
        label: Optional[str] = None,
        password: Optional[str] = None,
        provider_id: Optional[str] = None,
        os_id: Optional[int] = None,
        app_slug: Optional[str] = None,
        billing_cycle: Optional[str] = None,
        expected_monthly_usd: Optional[float] = None,
        auto_backup: Optional[bool] = None,
        public_ipv4: Optional[bool] = None,
        **extra: Any,
    ) -> Quote:
        """POST /servers/quote: exact price and whether the balance covers it. Nothing is deployed."""
        body = _create_fields(
            label, plan_id, region_id, password, provider_id, os_id, app_slug,
            None, billing_cycle, expected_monthly_usd, extra,
            auto_backup=auto_backup, public_ipv4=public_ipv4,
        )
        return self._client.request("POST", "/servers/quote", body=body)

    # ── changes ──────────────────────────────────────────────────────────

    def update(
        self,
        server_id: str,
        *,
        label: Any = UNSET,
        tags: Any = UNSET,
        metadata: Any = UNSET,
        traffic_cap_gb: Any = UNSET,
        traffic_cap_action: Any = UNSET,
    ) -> Server:
        """PATCH /servers/{id}. Only the arguments you pass are sent.

        ``metadata=None`` clears the metadata and ``traffic_cap_gb=None``
        removes the traffic cap; leaving them out keeps them as they are.
        """
        body: Dict[str, Any] = {}
        if label is not UNSET and label is not None:
            body["label"] = label
        if tags is not UNSET and tags is not None:
            body["tags"] = list(tags)
        if metadata is not UNSET:
            body["metadata"] = None if metadata is None else dict(metadata)
        if traffic_cap_gb is not UNSET:
            body["trafficCapGb"] = traffic_cap_gb
        if traffic_cap_action is not UNSET and traffic_cap_action is not None:
            body["trafficCapAction"] = traffic_cap_action
        if not body:
            raise ValueError("Nothing to update: pass label, tags, metadata, traffic_cap_gb or traffic_cap_action")
        return self._client.request("PATCH", "/servers/" + _seg(server_id), body=body)["server"]

    def destroy(
        self, server_id: str, reason: Optional[str] = None, reason_note: Optional[str] = None
    ) -> OkResponse:
        """DELETE /servers/{id}: destroy a server. Billing stops the same hour."""
        body = _drop_none({"reason": reason, "reasonNote": reason_note}) or None
        return self._client.request("DELETE", "/servers/" + _seg(server_id), body=body)

    def providers(self) -> ProvidersResponse:
        """GET /servers/providers: which backends take deploys now and which regions are out of capacity."""
        return self._client.request("GET", "/servers/providers")

    def nocthost_plans(self) -> NoctHostPlans:
        """GET /servers/nocthost/plans: NoctHost Cloud sizes and prices (404 when not open to the account)."""
        return self._client.request("GET", "/servers/nocthost/plans")

    def reboot(self, server_id: str) -> Server:
        """POST /servers/{id}/reboot"""
        return self._power(server_id, "reboot")

    def stop(self, server_id: str) -> Server:
        """POST /servers/{id}/stop. A stopped server is still billed while it exists."""
        return self._power(server_id, "stop")

    def start(self, server_id: str) -> Server:
        """POST /servers/{id}/start"""
        return self._power(server_id, "start")

    def set_root_password(self, server_id: str, password: str) -> RootPasswordResult:
        """POST /servers/{id}/root-password: set a new root password without erasing the disk."""
        return self._client.request(
            "POST", "/servers/{}/root-password".format(_seg(server_id)), body={"password": password}
        )

    def console_link(self, server_id: str) -> ConsoleLink:
        """POST /servers/{id}/console-link: short lived browser console URL."""
        return self._client.request("POST", "/servers/{}/console-link".format(_seg(server_id)))

    def bandwidth(self, server_id: str) -> Bandwidth:
        """GET /servers/{id}/bandwidth: ``{"usedGb", "capGb"}``."""
        return self._client.request("GET", "/servers/{}/bandwidth".format(_seg(server_id)))

    def reip(self, server_id: str, password: str) -> Server:
        """POST /servers/{id}/reip: move to a new IP. Poll until ``reipInProgress`` is false."""
        return self._client.request(
            "POST", "/servers/{}/reip".format(_seg(server_id)), body={"password": password}
        )["server"]

    def reinstall(
        self, server_id: str, *, confirm: str, password: str, ssh_key: Optional[str] = None
    ) -> ReinstallResult:
        """POST /servers/{id}/reinstall: erase the disk. ``confirm`` must be the server's label."""
        body = _drop_none({"confirm": confirm, "password": password, "sshKey": ssh_key})
        return self._client.request("POST", "/servers/{}/reinstall".format(_seg(server_id)), body=body)

    def attach_public_ipv4(self, server_id: str, keep_ports: Optional[bool] = None) -> PublicIpv4Result:
        """POST /servers/{id}/public-ipv4 (NoctHost Cloud only). 402 if the balance is short."""
        body = _drop_none({"keepPorts": keep_ports})
        return self._client.request("POST", "/servers/{}/public-ipv4".format(_seg(server_id)), body=body)

    def detach_public_ipv4(self, server_id: str) -> DetachIpv4Result:
        """DELETE /servers/{id}/public-ipv4: back to NAT, returns the new ``nat`` ports."""
        return self._client.request("DELETE", "/servers/{}/public-ipv4".format(_seg(server_id)))

    # ── waiting ──────────────────────────────────────────────────────────

    def wait_for_active(
        self,
        server_id: str,
        timeout: float = 600.0,
        interval: float = 5.0,
        max_transient_errors: int = 5,
    ) -> Server:
        """Poll GET /servers/{id} until the server is ACTIVE and return it.

        Raises NoctHostError with code "server_failed" at once if the server is
        ERROR, ARCHIVED, being destroyed, SUSPENDED (balance ran out) or STOPPED;
        "wait_timeout" after ``timeout`` seconds. Up to ``max_transient_errors``
        consecutive network, timeout, 5xx or 429 failures are tolerated.
        """
        deadline = time.monotonic() + timeout
        transient = 0
        server: Any = None
        status: Any = None
        while True:
            try:
                server = self.get(server_id)
            except NoctHostError as err:
                if not _is_transient(err):
                    raise
                transient += 1
                if transient > max_transient_errors:
                    raise
            else:
                transient = 0
                status = server.get("status")
                if status == "ACTIVE":
                    return server
                if status in _FAILED_STATUSES:
                    raise NoctHostError(
                        "Server {} is {}".format(server_id, status),
                        status=0, code="server_failed", body=server,
                    )
                if status in _STUCK_MESSAGES:
                    raise NoctHostError(
                        _STUCK_MESSAGES[status].format(server_id),
                        status=0, code="server_failed", body=server,
                    )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NoctHostError(
                    "Server {} not ACTIVE after {}s (last status {})".format(server_id, timeout, status),
                    status=0, code="wait_timeout", body=server,
                )
            _sleep(min(interval, remaining))

    def _power(self, server_id: str, action: str) -> Server:
        return self._client.request("POST", "/servers/{}/{}".format(_seg(server_id), action))["server"]


def _is_transient(err: NoctHostError) -> bool:
    if err.status == 0:
        return err.code in ("network", "timeout")
    return err.status == 429 or err.status >= 500


class Backups:
    """Backups: full disk snapshots kept for 7 days."""

    def __init__(self, client: "NoctHost") -> None:
        self._client = client

    def list(self, server_id: Optional[str] = None) -> List[Backup]:
        """GET /backups. Pass server_id to list the backups of one server."""
        return self._client.request("GET", "/backups", query={"serverId": server_id})["backups"]

    def create(self, server_id: str) -> Backup:
        """POST /backups: back up a server. Status goes PENDING, then AVAILABLE."""
        return self._client.request("POST", "/backups", body={"serverId": server_id})["backup"]

    def restore(
        self,
        backup_id: str,
        password: str,
        plan_id: Optional[str] = None,
        *,
        idempotency_key: Optional[str] = None,
    ) -> Server:
        """POST /backups/{id}/restore: restore onto a new server (new IP). Sent with an Idempotency-Key."""
        body = _drop_none({"password": password, "planId": plan_id})
        return self._client.request(
            "POST", "/backups/{}/restore".format(_seg(backup_id)), body=body,
            idempotency_key=idempotency_key or _new_idempotency_key(),
        )["server"]

    def delete(self, backup_id: str) -> OkResponse:
        """DELETE /backups/{id}"""
        return self._client.request("DELETE", "/backups/" + _seg(backup_id))


class LoadBalancers:
    """Managed load balancers, billed hourly."""

    def __init__(self, client: "NoctHost") -> None:
        self._client = client

    def list(self) -> List[LoadBalancer]:
        """GET /load-balancers"""
        return self._client.request("GET", "/load-balancers")["loadBalancers"]

    def get(self, lb_id: str) -> LoadBalancer:
        """GET /load-balancers/{id}"""
        return self._client.request("GET", "/load-balancers/" + _seg(lb_id))["loadBalancer"]

    def create(
        self,
        *,
        label: str,
        region_id: str,
        forwarding_rules: Sequence[Mapping[str, Any]],
        backend_server_ids: Sequence[str],
        balancing_algorithm: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        **extra: Any,
    ) -> LoadBalancer:
        """POST /load-balancers. Backends: your ACTIVE servers in one region on Vultr or Hetzner.

        ``forwarding_rules`` items use API keys: ``frontendProtocol``,
        ``frontendPort``, ``backendProtocol``, ``backendPort``.
        """
        body = _drop_none(
            {
                "label": label,
                "regionId": region_id,
                "forwardingRules": [dict(r) for r in forwarding_rules],
                "backendServerIds": list(backend_server_ids),
                "balancingAlgorithm": balancing_algorithm,
            }
        )
        body.update(_drop_none(extra))
        return self._client.request(
            "POST", "/load-balancers", body=body,
            idempotency_key=idempotency_key or _new_idempotency_key(),
        )["loadBalancer"]

    def set_backends(self, lb_id: str, backend_server_ids: Sequence[str]) -> LoadBalancer:
        """POST /load-balancers/{id}/backends: replace the full set of backends."""
        return self._client.request(
            "POST", "/load-balancers/{}/backends".format(_seg(lb_id)),
            body={"backendServerIds": list(backend_server_ids)},
        )["loadBalancer"]

    def delete(self, lb_id: str) -> OkResponse:
        """DELETE /load-balancers/{id}. Backend servers keep running."""
        return self._client.request("DELETE", "/load-balancers/" + _seg(lb_id))


class Webhooks:
    """Outgoing webhooks. Verify deliveries with ``nocthost.verify_signature``."""

    def __init__(self, client: "NoctHost") -> None:
        self._client = client

    def list(self) -> List[Webhook]:
        """GET /webhooks: your endpoints."""
        return self._client.request("GET", "/webhooks")["webhooks"]

    def event_types(self) -> List[str]:
        """GET /webhooks: the event names you can subscribe to."""
        return self._client.request("GET", "/webhooks")["events"]

    def create(self, url: str, events: Optional[Sequence[str]] = None) -> WebhookWithSecret:
        """POST /webhooks: returns ``{"webhook", "secret"}``. The secret is shown only here."""
        body = _drop_none({"url": url, "events": list(events) if events is not None else None})
        return self._client.request("POST", "/webhooks", body=body)

    def update(
        self,
        webhook_id: str,
        *,
        url: Optional[str] = None,
        events: Optional[Sequence[str]] = None,
        enabled: Optional[bool] = None,
    ) -> Webhook:
        """PATCH /webhooks/{id}"""
        body = _drop_none(
            {"url": url, "events": list(events) if events is not None else None, "enabled": enabled}
        )
        if not body:
            raise ValueError("Nothing to update: pass url, events or enabled")
        return self._client.request("PATCH", "/webhooks/" + _seg(webhook_id), body=body)["webhook"]

    def rotate_secret(self, webhook_id: str) -> WebhookWithSecret:
        """POST /webhooks/{id}/rotate-secret: returns ``{"webhook", "secret"}``."""
        return self._client.request("POST", "/webhooks/{}/rotate-secret".format(_seg(webhook_id)))

    def test(self, webhook_id: str) -> WebhookTestResult:
        """POST /webhooks/{id}/test: send a test event now."""
        return self._client.request("POST", "/webhooks/{}/test".format(_seg(webhook_id)))

    def deliveries(self, webhook_id: str) -> List[Dict[str, Any]]:
        """GET /webhooks/{id}/deliveries: recent delivery attempts."""
        return self._client.request("GET", "/webhooks/{}/deliveries".format(_seg(webhook_id)))["deliveries"]

    def delete(self, webhook_id: str) -> OkResponse:
        """DELETE /webhooks/{id}"""
        return self._client.request("DELETE", "/webhooks/" + _seg(webhook_id))


class BillingResource:
    def __init__(self, client: "NoctHost") -> None:
        self._client = client

    def get(self) -> Billing:
        """GET /billing: balance and total hourly spend."""
        return self._client.request("GET", "/billing")


class Public:
    """Public catalog endpoints. No API key needed."""

    def __init__(self, client: "NoctHost") -> None:
        self._client = client

    def deployable(self) -> Dict[str, Any]:
        """GET /api/public/v1/deployable: live summary of clouds, cities, sizes and prices."""
        return self._client.request("GET", "/deployable", auth=False, public_api=True)

    def gpus(
        self,
        gpu_model: Optional[str] = None,
        min_vram_gb: Optional[float] = None,
        continent: Optional[str] = None,
        max_hourly_usd: Optional[float] = None,
        cloud: Optional[str] = None,
    ) -> Dict[str, Any]:
        """GET /api/public/v1/gpus with optional filters."""
        query = {
            "gpu_model": gpu_model,
            "min_vram_gb": min_vram_gb,
            "continent": continent,
            "max_hourly_usd": max_hourly_usd,
            "cloud": cloud,
        }
        return self._client.request("GET", "/gpus", query=query, auth=False, public_api=True)


class NoctHost:
    """Client for the NoctHost REST API.

    Args:
        api_key: personal API key (nh_...). Falls back to the NOCTHOST_API_KEY
            environment variable. Not needed for ``client.public``.
        base_url: default https://api.nocthost.com/v1
        public_base_url: default https://nocthost.com/api/public/v1
        timeout: per request timeout in seconds, default 60.
        max_retries: automatic retries. GET: 429, 5xx and network errors.
            Calls sent with an Idempotency-Key (server create, bulk create,
            backup restore, load balancer create): also network errors, 5xx,
            409 ``in_progress`` and 429. Other writes: 429 only. Default 2.
        headers: extra headers sent with every request.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        public_base_url: str = DEFAULT_PUBLIC_BASE_URL,
        timeout: float = 60.0,
        max_retries: int = 2,
        headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        self._api_key = api_key or os.environ.get("NOCTHOST_API_KEY") or None
        self._base_url = base_url.rstrip("/")
        self._public_base_url = public_base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max(0, max_retries)
        self._headers = dict(headers or {})

        self.servers = Servers(self)
        self.backups = Backups(self)
        self.load_balancers = LoadBalancers(self)
        self.webhooks = Webhooks(self)
        self.billing = BillingResource(self)
        self.public = Public(self)

    def __repr__(self) -> str:
        return "NoctHost(base_url={!r})".format(self._base_url)

    def me(self) -> User:
        """GET /auth/me: id, email and balance of the key's owner."""
        return self.request("GET", "/auth/me")["user"]

    def wait_for_active(
        self, server_id: str, timeout: float = 600.0, interval: float = 5.0, max_transient_errors: int = 5
    ) -> Server:
        """Shortcut for ``client.servers.wait_for_active``."""
        return self.servers.wait_for_active(
            server_id, timeout=timeout, interval=interval, max_transient_errors=max_transient_errors
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        query: Optional[Mapping[str, Any]] = None,
        auth: bool = True,
        public_api: bool = False,
        idempotency_key: Optional[str] = None,
    ) -> Any:
        """Low level call. ``path`` is relative to base_url (or public_base_url).

        Pass ``idempotency_key`` to send an ``Idempotency-Key`` header; the same
        key is reused on every retry and the call becomes safe to retry.
        """
        return self._request_full(
            method, path, body=body, query=query, auth=auth, public_api=public_api,
            idempotency_key=idempotency_key,
        )[0]

    def _request_full(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        query: Optional[Mapping[str, Any]] = None,
        auth: bool = True,
        public_api: bool = False,
        idempotency_key: Optional[str] = None,
    ) -> Tuple[Any, Any]:
        method = method.upper()
        if auth and not self._api_key:
            raise NoctHostError(
                "No API key. Pass one to NoctHost(...) or set NOCTHOST_API_KEY.",
                status=0, code="missing_api_key",
            )

        url = (self._public_base_url if public_api else self._base_url) + path
        if query:
            params = [(k, _query_value(v)) for k, v in query.items() if v is not None and v != ""]
            if params:
                url += "?" + urlencode(params)

        headers = {
            "Accept": "application/json",
            "User-Agent": "nocthost-python/{}".format(__version__),
            "X-NoctHost-Client": CLIENT_TAG,
        }
        headers.update(self._headers)
        if auth:
            headers["Authorization"] = "Bearer {}".format(self._api_key)
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        data: Optional[bytes] = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")

        is_get = method in ("GET", "HEAD")
        safe = is_get or bool(idempotency_key)
        attempt = 0
        while True:
            req = Request(url, data=data, headers=headers, method=method)
            try:
                with urlopen(req, timeout=self._timeout) as resp:
                    return _parse_body(resp.read()), getattr(resp, "headers", None)
            except HTTPError as err:
                status = err.code
                try:
                    parsed = _parse_body(err.read())
                except Exception:  # pragma: no cover
                    parsed = None
                retry_after = _parse_retry_after(_header(err.headers, "Retry-After"))
                code = _error_code(parsed)
                if status == 429:
                    retryable = True
                elif status == 422:
                    retryable = False
                elif status in _RETRY_5XX:
                    retryable = safe
                elif status == 409:
                    retryable = bool(idempotency_key) and code == "in_progress"
                else:
                    retryable = False
                if retryable and attempt < self._max_retries:
                    _sleep(min(retry_after, _MAX_RETRY_AFTER) if retry_after is not None else self._backoff(attempt))
                    attempt += 1
                    continue
                details = parsed.get("details") if isinstance(parsed, dict) else None
                raise NoctHostError(
                    _error_message(status, parsed),
                    status=status, code=code, body=parsed, retry_after=retry_after,
                    details=details, request_id=_header(err.headers, "x-request-id"),
                ) from None
            except (URLError, socket.timeout, TimeoutError, ConnectionError) as err:
                reason = getattr(err, "reason", err)
                timed_out = isinstance(err, (socket.timeout, TimeoutError)) or isinstance(
                    reason, (socket.timeout, TimeoutError)
                )
                if safe and attempt < self._max_retries:
                    _sleep(self._backoff(attempt))
                    attempt += 1
                    continue
                if timed_out:
                    raise NoctHostError(
                        "Request timed out after {}s".format(self._timeout), status=0, code="timeout"
                    ) from err
                raise NoctHostError("Network error: {}".format(reason), status=0, code="network") from err

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(0.5 * (2 ** attempt), 8.0)


def _query_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)
