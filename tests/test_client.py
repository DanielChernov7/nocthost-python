import io
import json
import os
import socket
import unittest
from email.message import Message
from typing import Any, Dict, List, Optional
from unittest import mock
from urllib.error import HTTPError, URLError

import nocthost
from nocthost import NoctHost, NoctHostError

KEY = "nh_test_not_a_real_key"


class _Resp:
    def __init__(self, body: Any, status: int = 200) -> None:
        self._raw = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *a: Any) -> None:
        return None


def _http_error(url: str, status: int, body: Any, headers: Optional[Dict[str, str]] = None) -> HTTPError:
    msg = Message()
    for k, v in (headers or {}).items():
        msg[k] = v
    raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    return HTTPError(url, status, "err", msg, io.BytesIO(raw))


class FakeUrlopen:
    """Replays queued responses and records every request."""

    def __init__(self, responses: List[Any]) -> None:
        self.responses = list(responses)
        self.calls: List[Dict[str, Any]] = []

    def __call__(self, req: Any, timeout: Optional[float] = None) -> Any:
        body = json.loads(req.data.decode()) if req.data else None
        headers = {k.lower(): v for k, v in req.header_items()}
        self.calls.append({"url": req.full_url, "method": req.get_method(), "headers": headers, "body": body, "timeout": timeout})
        if not self.responses:
            raise AssertionError("unexpected request {} {}".format(req.get_method(), req.full_url))
        nxt = self.responses.pop(0)
        if isinstance(nxt, tuple):
            status, payload, hdrs = (nxt + ({},))[:3]
            if status >= 400:
                raise _http_error(req.full_url, status, payload, hdrs)
            return _Resp(payload, status)
        if isinstance(nxt, BaseException):
            raise nxt
        return _Resp(nxt)


def server(**over: Any) -> Dict[str, Any]:
    s = {
        "id": "srv_1",
        "label": "my-bot",
        "status": "PROVISIONING",
        "region": "ams",
        "plan": "vc2-1c-1gb",
        "ipv4": None,
        "hourlyPrice": "0.012",
        "createdAt": "2026-11-18T10:00:00.000Z",
    }
    s.update(over)
    return s


class Base(unittest.TestCase):
    def fake(self, responses: List[Any]) -> FakeUrlopen:
        f = FakeUrlopen(responses)
        p1 = mock.patch("nocthost._client.urlopen", f)
        p2 = mock.patch("nocthost._client._sleep", lambda s: None)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        return f


class AccountTests(Base):
    def test_me_sends_bearer_and_unwraps(self) -> None:
        f = self.fake([{"user": {"id": "u1", "email": "a@example.com", "balance": "9.96"}}])
        me = NoctHost(KEY).me()
        self.assertEqual(me["balance"], "9.96")
        c = f.calls[0]
        self.assertEqual(c["url"], "https://api.nocthost.com/v1/auth/me")
        self.assertEqual(c["method"], "GET")
        self.assertEqual(c["headers"]["authorization"], "Bearer " + KEY)
        self.assertEqual(c["headers"]["user-agent"], "nocthost-python/" + nocthost.__version__)
        self.assertEqual(c["timeout"], 60.0)

    def test_billing_and_base_url(self) -> None:
        f = self.fake([{"balance": "9.96", "hourlySpend": "0.012"}])
        b = NoctHost(KEY, base_url="http://localhost:4000/").billing.get()
        self.assertEqual(b, {"balance": "9.96", "hourlySpend": "0.012"})
        self.assertEqual(f.calls[0]["url"], "http://localhost:4000/billing")

    def test_env_fallback(self) -> None:
        f = self.fake([{"servers": []}])
        with mock.patch.dict(os.environ, {"NOCTHOST_API_KEY": KEY}):
            NoctHost().servers.list()
        self.assertEqual(f.calls[0]["headers"]["authorization"], "Bearer " + KEY)

    def test_missing_key(self) -> None:
        f = self.fake([])
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(NoctHostError) as cm:
                NoctHost().servers.list()
        self.assertEqual(cm.exception.code, "missing_api_key")
        self.assertEqual(f.calls, [])


class ServerTests(Base):
    def test_list_get_create_bulk_destroy(self) -> None:
        f = self.fake([
            {"servers": [server()]},
            {"server": server(status="ACTIVE")},
            (202, {"server": server()}),
            (202, {"servers": [server(label="fleet-1"), server(label="fleet-2")]}),
            (202, {"ok": True}),
        ])
        c = NoctHost(KEY)
        self.assertEqual(len(c.servers.list()), 1)
        self.assertEqual(c.servers.get("srv/1")["status"], "ACTIVE")
        self.assertEqual(f.calls[1]["url"], "https://api.nocthost.com/v1/servers/srv%2F1")

        created = c.servers.create(
            label="my-bot", plan_id="vc2-1c-1gb", region_id="ams", provider_id="vultr",
            os_id=1743, password="Example-Passw0rd", ssh_key=None,
        )
        self.assertEqual(created["status"], "PROVISIONING")
        self.assertEqual(f.calls[2]["method"], "POST")
        self.assertEqual(f.calls[2]["url"], "https://api.nocthost.com/v1/servers")
        self.assertEqual(f.calls[2]["body"], {
            "label": "my-bot", "planId": "vc2-1c-1gb", "regionId": "ams",
            "providerId": "vultr", "osId": 1743, "password": "Example-Passw0rd",
        })
        self.assertEqual(f.calls[2]["headers"]["content-type"], "application/json")

        fleet = c.servers.create_bulk(count=2, label="fleet", plan_id="p", region_id="r", password="Example-Passw0rd", autoBackup=True)
        self.assertEqual(len(fleet), 2)
        self.assertEqual(f.calls[3]["url"], "https://api.nocthost.com/v1/servers/bulk")
        self.assertEqual(f.calls[3]["body"]["count"], 2)
        self.assertEqual(f.calls[3]["body"]["autoBackup"], True)

        self.assertEqual(c.servers.destroy("srv_1"), {"ok": True})
        self.assertEqual(f.calls[4]["method"], "DELETE")
        self.assertEqual(f.calls[4]["url"], "https://api.nocthost.com/v1/servers/srv_1")

    def test_power_providers_root_password(self) -> None:
        f = self.fake([
            {"server": server(status="ACTIVE")},
            {"server": server(status="STOPPED")},
            {"server": server(status="ACTIVE")},
            {"providers": [{"id": "vultr", "label": "Vultr", "available": True}], "outages": {}},
            {"password": "Example-Passw0rd", "matchesRequested": True, "note": "x"},
        ])
        c = NoctHost(KEY)
        c.servers.reboot("srv_1")
        self.assertEqual(c.servers.stop("srv_1")["status"], "STOPPED")
        c.servers.start("srv_1")
        self.assertEqual(
            [(x["method"], x["url"]) for x in f.calls[:3]],
            [
                ("POST", "https://api.nocthost.com/v1/servers/srv_1/reboot"),
                ("POST", "https://api.nocthost.com/v1/servers/srv_1/stop"),
                ("POST", "https://api.nocthost.com/v1/servers/srv_1/start"),
            ],
        )
        self.assertEqual(c.servers.providers()["providers"][0]["id"], "vultr")
        self.assertEqual(f.calls[3]["url"], "https://api.nocthost.com/v1/servers/providers")
        r = c.servers.set_root_password("srv_1", "Example-Passw0rd")
        self.assertTrue(r["matchesRequested"])
        self.assertEqual(f.calls[4]["body"], {"password": "Example-Passw0rd"})
        self.assertEqual(f.calls[4]["url"], "https://api.nocthost.com/v1/servers/srv_1/root-password")

    def test_wait_for_active(self) -> None:
        f = self.fake([
            {"server": server()},
            {"server": server()},
            {"server": server(status="ACTIVE", ipv4="203.0.113.10")},
        ])
        s = NoctHost(KEY).wait_for_active("srv_1", timeout=60, interval=0.01)
        self.assertEqual(s["ipv4"], "203.0.113.10")
        self.assertEqual(len(f.calls), 3)

    def test_wait_for_active_failed(self) -> None:
        self.fake([{"server": server(status="ERROR")}])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY).servers.wait_for_active("srv_1", interval=0.01)
        self.assertEqual(cm.exception.code, "server_failed")
        self.assertEqual(cm.exception.body["status"], "ERROR")

    def test_wait_for_active_timeout(self) -> None:
        self.fake([{"server": server()}] * 3)
        with mock.patch("nocthost._client.time.monotonic", side_effect=[0.0, 0.0, 100.0]):
            with self.assertRaises(NoctHostError) as cm:
                NoctHost(KEY).servers.wait_for_active("srv_1", timeout=10, interval=1)
        self.assertEqual(cm.exception.code, "wait_timeout")


class BackupTests(Base):
    def test_backups(self) -> None:
        b = {"id": "b1", "label": "my-bot", "status": "PENDING", "region": "ams", "plan": "p", "createdAt": "x", "expiresAt": "y"}
        f = self.fake([
            {"backups": [b]},
            {"backups": []},
            (202, {"backup": b}),
            (202, {"server": server()}),
            (202, {"ok": True}),
        ])
        c = NoctHost(KEY)
        self.assertEqual(c.backups.list()[0]["id"], "b1")
        self.assertEqual(f.calls[0]["url"], "https://api.nocthost.com/v1/backups")
        c.backups.list(server_id="srv_1")
        self.assertEqual(f.calls[1]["url"], "https://api.nocthost.com/v1/backups?serverId=srv_1")
        self.assertEqual(c.backups.create("srv_1")["status"], "PENDING")
        self.assertEqual(f.calls[2]["body"], {"serverId": "srv_1"})
        c.backups.restore("b1", password="Example-Passw0rd", plan_id="vc2-2c-4gb")
        self.assertEqual(f.calls[3]["url"], "https://api.nocthost.com/v1/backups/b1/restore")
        self.assertEqual(f.calls[3]["body"], {"password": "Example-Passw0rd", "planId": "vc2-2c-4gb"})
        self.assertEqual(c.backups.delete("b1"), {"ok": True})
        self.assertEqual((f.calls[4]["method"], f.calls[4]["url"]), ("DELETE", "https://api.nocthost.com/v1/backups/b1"))

    def test_restore_without_plan(self) -> None:
        f = self.fake([(202, {"server": server()})])
        NoctHost(KEY).backups.restore("b1", password="Example-Passw0rd")
        self.assertEqual(f.calls[0]["body"], {"password": "Example-Passw0rd"})


class PublicTests(Base):
    def test_public_no_key(self) -> None:
        f = self.fake([
            {"generated_at": "x", "currency": "USD", "categories": []},
            {"generated_at": "x", "currency": "USD", "offer_count": 0, "offers": []},
        ])
        with mock.patch.dict(os.environ, {}, clear=True):
            c = NoctHost()
            c.public.deployable()
            c.public.gpus(gpu_model="L40S", min_vram_gb=48)
        self.assertEqual(f.calls[0]["url"], "https://nocthost.com/api/public/v1/deployable")
        self.assertNotIn("authorization", f.calls[0]["headers"])
        self.assertEqual(f.calls[1]["url"], "https://nocthost.com/api/public/v1/gpus?gpu_model=L40S&min_vram_gb=48")


class ErrorTests(Base):
    def test_401(self) -> None:
        f = self.fake([(401, {"error": "Unauthorized"})])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY).me()
        e = cm.exception
        self.assertEqual((e.status, e.code, e.message, str(e)), (401, "http", "Unauthorized", "Unauthorized"))
        self.assertEqual(e.body, {"error": "Unauthorized"})
        self.assertEqual(len(f.calls), 1)

    def test_429_retried_then_raised(self) -> None:
        f = self.fake([(429, {"error": "Rate limit exceeded"}, {"Retry-After": "0"}), {"servers": []}])
        self.assertEqual(NoctHost(KEY).servers.list(), [])
        self.assertEqual(len(f.calls), 2)

        self.fake([(429, "slow down", {"Retry-After": "3"})])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY, max_retries=0).servers.list()
        self.assertEqual((cm.exception.status, cm.exception.retry_after, cm.exception.message), (429, 3.0, "slow down"))

    def test_503_retry_only_for_get(self) -> None:
        f = self.fake([(503, {"error": "Busy, retry"}, {"Retry-After": "0"})])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY).backups.create("srv_1")
        self.assertEqual(cm.exception.status, 503)
        self.assertNotIn("idempotency-key", f.calls[0]["headers"])
        self.assertEqual(len(f.calls), 1)

        self.fake([(503, {"error": "Busy, retry"}), {"balance": "1", "hourlySpend": "0"}])
        self.assertEqual(NoctHost(KEY).billing.get()["balance"], "1")

    def test_network_and_timeout(self) -> None:
        self.fake([URLError("connection refused")])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY).backups.create("srv_1")
        self.assertEqual((cm.exception.status, cm.exception.code), (0, "network"))

        self.fake([socket.timeout("timed out")])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY, max_retries=0).servers.list()
        self.assertEqual(cm.exception.code, "timeout")


CREATE = dict(label="a", plan_id="p", region_id="r", password="Example-Passw0rd")


class HeaderTests(Base):
    def test_default_base_and_client_headers(self) -> None:
        f = self.fake([{"servers": []}])
        NoctHost(KEY).servers.list()
        c = f.calls[0]
        self.assertTrue(c["url"].startswith("https://api.nocthost.com/v1/"))
        self.assertEqual(nocthost.DEFAULT_BASE_URL, "https://api.nocthost.com/v1")
        self.assertEqual(c["headers"]["user-agent"], "nocthost-python/0.2.0")
        self.assertEqual(c["headers"]["x-nocthost-client"], "sdk-python/0.2.0")
        self.assertEqual(nocthost.__version__, "0.2.0")


class IdempotencyTests(Base):
    def keys(self, f: FakeUrlopen) -> List[Optional[str]]:
        return [c["headers"].get("idempotency-key") for c in f.calls]

    def test_key_generated_and_reused_after_503(self) -> None:
        f = self.fake([(503, {"error": "Busy", "code": "busy"}, {"Retry-After": "1"}), (202, {"server": server()})])
        slept: List[float] = []
        with mock.patch("nocthost._client._sleep", slept.append):
            NoctHost(KEY).servers.create(**CREATE)
        keys = self.keys(f)
        self.assertEqual(len(keys), 2)
        self.assertTrue(keys[0])
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(slept, [1.0])

    def test_key_reused_after_network_error_and_in_progress(self) -> None:
        f = self.fake([
            URLError("reset"),
            (409, {"error": "Still running", "code": "in_progress"}),
            (202, {"servers": [server()]}),
        ])
        NoctHost(KEY).servers.create_bulk(count=1, **CREATE)
        keys = self.keys(f)
        self.assertEqual(len(set(keys)), 1)
        self.assertIsNotNone(keys[0])

    def test_new_key_per_call(self) -> None:
        f = self.fake([(202, {"server": server()}), (202, {"server": server()})])
        c = NoctHost(KEY)
        c.servers.create(**CREATE)
        c.servers.create(**CREATE)
        k = self.keys(f)
        self.assertNotEqual(k[0], k[1])

    def test_custom_key_on_all_endpoints(self) -> None:
        f = self.fake([
            (202, {"server": server()}),
            (202, {"servers": [server()]}),
            (202, {"server": server()}),
            (201, {"loadBalancer": {"id": "lb1", "status": "PROVISIONING"}}),
        ])
        c = NoctHost(KEY)
        c.servers.create(idempotency_key="k-1", **CREATE)
        c.servers.create_bulk(count=2, idempotency_key="k-2", **CREATE)
        c.backups.restore("b1", "Example-Passw0rd", idempotency_key="k-3")
        lb = c.load_balancers.create(
            label="web-lb", region_id="ams",
            forwarding_rules=[{"frontendProtocol": "HTTP", "frontendPort": 80, "backendProtocol": "HTTP", "backendPort": 8080}],
            backend_server_ids=["srv_1"], idempotency_key="k-4",
        )
        self.assertEqual(lb["id"], "lb1")
        self.assertEqual(self.keys(f), ["k-1", "k-2", "k-3", "k-4"])
        self.assertEqual(f.calls[3]["url"], "https://api.nocthost.com/v1/load-balancers")
        self.assertEqual(f.calls[3]["body"]["backendServerIds"], ["srv_1"])
        self.assertNotIn("balancingAlgorithm", f.calls[3]["body"])

    def test_no_retry_on_422(self) -> None:
        f = self.fake([(422, {"error": "Key reused with another body", "code": "idempotency_mismatch"})])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY).servers.create(idempotency_key="k", **CREATE)
        self.assertEqual((cm.exception.status, cm.exception.code), (422, "idempotency_mismatch"))
        self.assertEqual(len(f.calls), 1)

    def test_409_conflict_without_in_progress_not_retried(self) -> None:
        f = self.fake([(409, {"error": "Already being destroyed"})])
        with self.assertRaises(NoctHostError):
            NoctHost(KEY).servers.create(**CREATE)
        self.assertEqual(len(f.calls), 1)

    def test_retry_after_capped(self) -> None:
        self.fake([(429, {"error": "slow"}, {"Retry-After": "600"}), (202, {"server": server()})])
        slept: List[float] = []
        with mock.patch("nocthost._client._sleep", slept.append):
            NoctHost(KEY).servers.create(**CREATE)
        self.assertEqual(slept, [60.0])

    def test_gives_up_after_max_retries(self) -> None:
        f = self.fake([(502, "bad gateway")] * 3)
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY).servers.create(**CREATE)
        self.assertEqual(cm.exception.status, 502)
        self.assertEqual(len(f.calls), 3)


class ErrorShapeTests(Base):
    def err(self, status: int, body: Any, headers: Optional[Dict[str, str]] = None) -> NoctHostError:
        self.fake([(status, body, headers or {})])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY, max_retries=0).backups.create("srv_1")
        return cm.exception

    def test_code_shape_with_request_id(self) -> None:
        e = self.err(402, {"error": "Balance too low", "code": "insufficient_balance"}, {"x-request-id": "req-abc"})
        self.assertEqual((e.status, e.code, e.message, e.request_id), (402, "insufficient_balance", "Balance too low", "req-abc"))
        self.assertIsNone(e.details)

    def test_zod_flatten_details(self) -> None:
        details = {"formErrors": [], "fieldErrors": {"label": ["Invalid"]}}
        e = self.err(400, {"error": "Invalid input", "details": details})
        self.assertEqual((e.code, e.message, e.details), ("http", "Invalid input", details))

    def test_issue_array_details_with_code(self) -> None:
        details = [{"path": ["label"], "message": "Required"}]
        e = self.err(400, {"error": "Invalid body", "code": "validation_failed", "details": details})
        self.assertEqual((e.code, e.details), ("validation_failed", details))

    def test_fastify_shape(self) -> None:
        e = self.err(404, {"statusCode": 404, "error": "Not Found", "message": "Route GET:/x not found"})
        self.assertEqual((e.code, e.message), ("http", "Route GET:/x not found"))
        self.assertEqual(e.body["statusCode"], 404)

    def test_plain_error_and_message_only(self) -> None:
        self.assertEqual(self.err(403, {"error": "Forbidden"}).message, "Forbidden")
        self.assertEqual(self.err(500, {"message": "boom"}).message, "boom")
        self.assertEqual(self.err(500, "").message, "HTTP 500")


class NewServerMethodTests(Base):
    def test_quote_and_new_create_fields(self) -> None:
        f = self.fake([
            {"covers": True, "hourlyPrice": "0.012"},
            (202, {"server": server()}),
        ])
        c = NoctHost(KEY)
        q = c.servers.quote(plan_id="p", region_id="r", provider_id="nocthost", public_ipv4=True)
        self.assertTrue(q["covers"])
        self.assertEqual(f.calls[0]["url"], "https://api.nocthost.com/v1/servers/quote")
        self.assertEqual(f.calls[0]["body"], {"planId": "p", "regionId": "r", "providerId": "nocthost", "publicIpv4": True})
        self.assertNotIn("idempotency-key", f.calls[0]["headers"])
        c.servers.create(
            label="win", plan_id="p", region_id="r", tags=("web", "prod"), metadata={"team": "a"},
            traffic_cap_gb=100, traffic_cap_action="stop", ssh_password_login=False, ssh_key="ssh-ed25519 AAA",
        )
        b = f.calls[1]["body"]
        self.assertNotIn("password", b)
        self.assertEqual(b["tags"], ["web", "prod"])
        self.assertEqual(b["metadata"], {"team": "a"})
        self.assertEqual((b["trafficCapGb"], b["trafficCapAction"], b["sshPasswordLogin"]), (100, "stop", False))

    def test_update_null_handling(self) -> None:
        f = self.fake([{"server": server()}] * 3)
        c = NoctHost(KEY)
        c.servers.update("srv_1", label="new")
        self.assertEqual(f.calls[0]["method"], "PATCH")
        self.assertEqual(f.calls[0]["url"], "https://api.nocthost.com/v1/servers/srv_1")
        self.assertEqual(f.calls[0]["body"], {"label": "new"})
        c.servers.update("srv_1", metadata=None, traffic_cap_gb=None)
        self.assertEqual(f.calls[1]["body"], {"metadata": None, "trafficCapGb": None})
        c.servers.update("srv_1", tags=["a"], metadata={"k": "v"}, traffic_cap_gb=50, traffic_cap_action="throttle")
        self.assertEqual(f.calls[2]["body"], {"tags": ["a"], "metadata": {"k": "v"}, "trafficCapGb": 50, "trafficCapAction": "throttle"})
        with self.assertRaises(ValueError):
            c.servers.update("srv_1")

    def test_list_filters_and_page(self) -> None:
        f = self.fake([
            {"servers": [server()]},
            {"servers": [server()], "reipEnabled": True, "nextCursor": "c2"},
        ])
        c = NoctHost(KEY)
        self.assertIsInstance(c.servers.list(tag="web", status="ACTIVE"), list)
        self.assertEqual(f.calls[0]["url"], "https://api.nocthost.com/v1/servers?tag=web&status=ACTIVE")
        page = c.servers.list(limit=1)
        self.assertEqual(page["nextCursor"], "c2")
        self.assertEqual(f.calls[1]["url"], "https://api.nocthost.com/v1/servers?limit=1")

    def test_iter_paginates(self) -> None:
        f = self.fake([
            {"servers": [server(id="a"), server(id="b")], "nextCursor": "c2"},
            (200, {"servers": [server(id="c")], "nextCursor": None}),
        ])
        ids = [s["id"] for s in NoctHost(KEY).servers.iter(provider="vultr", page_size=2)]
        self.assertEqual(ids, ["a", "b", "c"])
        self.assertEqual(f.calls[0]["url"], "https://api.nocthost.com/v1/servers?provider=vultr&limit=2")
        self.assertEqual(f.calls[1]["url"], "https://api.nocthost.com/v1/servers?provider=vultr&limit=2&cursor=c2")

    def test_iter_uses_next_cursor_header(self) -> None:
        f = self.fake([{"servers": [server(id="a")]}, {"servers": [server(id="b")]}])
        hdrs = iter([{"X-Next-Cursor": "h2"}, {}])
        orig = FakeUrlopen.__call__

        def with_headers(self_: FakeUrlopen, req: Any, timeout: Optional[float] = None) -> Any:
            resp = orig(self_, req, timeout)
            resp.headers = next(hdrs)
            return resp

        with mock.patch.object(FakeUrlopen, "__call__", with_headers):
            ids = [s["id"] for s in NoctHost(KEY).servers.iter(page_size=1)]
        self.assertEqual(ids, ["a", "b"])
        self.assertTrue(f.calls[1]["url"].endswith("cursor=h2"))

    def test_misc_endpoints(self) -> None:
        f = self.fake([
            (201, {"url": "https://x", "expiresAt": "t"}),
            {"usedGb": 1.5, "capGb": None},
            (202, {"server": server(reipInProgress=True)}),
            (202, {"server": server(), "passwordSource": "provided"}),
            {"ipv4": "203.0.113.5", "hourlyPrice": "0.02"},
            {"ok": True, "nat": {"ipv4": "198.51.100.1", "sshPort": 20022, "portStart": 20000, "portCount": 20}},
            {"label": "NoctHost Cloud", "plans": []},
            {"ok": True},
        ])
        c = NoctHost(KEY)
        s = c.servers
        self.assertEqual(s.console_link("srv_1")["url"], "https://x")
        self.assertEqual(s.bandwidth("srv_1")["usedGb"], 1.5)
        self.assertTrue(s.reip("srv_1", "Example-Passw0rd")["reipInProgress"])
        self.assertEqual(s.reinstall("srv_1", confirm="my-bot", password="Example-Passw0rd")["passwordSource"], "provided")
        self.assertEqual(s.attach_public_ipv4("srv_1", keep_ports=True)["ipv4"], "203.0.113.5")
        self.assertEqual(s.detach_public_ipv4("srv_1")["nat"]["sshPort"], 20022)
        s.nocthost_plans()
        s.destroy("srv_1", reason="done")
        got = [(x["method"], x["url"].replace("https://api.nocthost.com/v1", ""), x["body"]) for x in f.calls]
        self.assertEqual(got, [
            ("POST", "/servers/srv_1/console-link", None),
            ("GET", "/servers/srv_1/bandwidth", None),
            ("POST", "/servers/srv_1/reip", {"password": "Example-Passw0rd"}),
            ("POST", "/servers/srv_1/reinstall", {"confirm": "my-bot", "password": "Example-Passw0rd"}),
            ("POST", "/servers/srv_1/public-ipv4", {"keepPorts": True}),
            ("DELETE", "/servers/srv_1/public-ipv4", None),
            ("GET", "/servers/nocthost/plans", None),
            ("DELETE", "/servers/srv_1", {"reason": "done"}),
        ])


class ResourceTests(Base):
    def test_webhooks(self) -> None:
        wh = {"id": "wh1", "url": "https://example.com/h", "events": ["*"], "enabled": True}
        f = self.fake([
            {"webhooks": [wh], "events": ["server.active"]},
            (201, {"webhook": wh, "secret": "whsec_x"}),
            {"webhook": dict(wh, enabled=False)},
            {"webhook": wh, "secret": "whsec_y"},
            {"ok": True, "responseCode": 200, "error": None, "delivery": {}},
            {"deliveries": [{"id": "d1"}]},
            {"ok": True},
        ])
        w = NoctHost(KEY).webhooks
        self.assertEqual(w.list()[0]["id"], "wh1")
        self.assertEqual(w.create("https://example.com/h", events=["server.active"])["secret"], "whsec_x")
        self.assertFalse(w.update("wh1", enabled=False)["enabled"])
        self.assertEqual(w.rotate_secret("wh1")["secret"], "whsec_y")
        self.assertTrue(w.test("wh1")["ok"])
        self.assertEqual(w.deliveries("wh1")[0]["id"], "d1")
        w.delete("wh1")
        got = [(x["method"], x["url"].replace("https://api.nocthost.com/v1", ""), x["body"]) for x in f.calls]
        self.assertEqual(got, [
            ("GET", "/webhooks", None),
            ("POST", "/webhooks", {"url": "https://example.com/h", "events": ["server.active"]}),
            ("PATCH", "/webhooks/wh1", {"enabled": False}),
            ("POST", "/webhooks/wh1/rotate-secret", None),
            ("POST", "/webhooks/wh1/test", None),
            ("GET", "/webhooks/wh1/deliveries", None),
            ("DELETE", "/webhooks/wh1", None),
        ])

    def test_load_balancers(self) -> None:
        lb = {"id": "lb1", "status": "ACTIVE"}
        f = self.fake([{"loadBalancers": [lb]}, {"loadBalancer": lb}, {"loadBalancer": lb}, {"ok": True}])
        l = NoctHost(KEY).load_balancers
        self.assertEqual(l.list()[0]["id"], "lb1")
        l.get("lb1")
        l.set_backends("lb1", ["a", "b"])
        l.delete("lb1")
        got = [(x["method"], x["url"].replace("https://api.nocthost.com/v1", ""), x["body"]) for x in f.calls]
        self.assertEqual(got, [
            ("GET", "/load-balancers", None),
            ("GET", "/load-balancers/lb1", None),
            ("POST", "/load-balancers/lb1/backends", {"backendServerIds": ["a", "b"]}),
            ("DELETE", "/load-balancers/lb1", None),
        ])


class SignatureTests(unittest.TestCase):
    SECRET = "whsec_test_not_real"
    BODY = b'{"type":"server.active","data":{"id":"srv_1"}}'

    def header(self, ts: int, body: bytes = BODY, secret: str = SECRET) -> str:
        import hashlib
        import hmac
        sig = hmac.new(secret.encode(), str(ts).encode() + b"." + body, hashlib.sha256).hexdigest()
        return "t={},v1={}".format(ts, sig)

    def test_valid(self) -> None:
        h = self.header(1000)
        self.assertTrue(nocthost.verify_signature(self.BODY, h, self.SECRET, now=1100))
        self.assertTrue(nocthost.verify_signature(self.BODY.decode(), h, self.SECRET, now=1100))
        ev = nocthost.construct_event(self.BODY, h, self.SECRET, now=1000)
        self.assertEqual(ev["type"], "server.active")

    def test_tampered(self) -> None:
        h = self.header(1000)
        self.assertFalse(nocthost.verify_signature(self.BODY + b" ", h, self.SECRET, now=1000))
        self.assertFalse(nocthost.verify_signature(self.BODY, h, "other", now=1000))
        with self.assertRaises(NoctHostError) as cm:
            nocthost.construct_event(b"{}", h, self.SECRET, now=1000)
        self.assertEqual(cm.exception.code, "invalid_signature")

    def test_stale(self) -> None:
        h = self.header(1000)
        self.assertFalse(nocthost.verify_signature(self.BODY, h, self.SECRET, now=1301))
        self.assertFalse(nocthost.verify_signature(self.BODY, h, self.SECRET, now=699))
        self.assertTrue(nocthost.verify_signature(self.BODY, h, self.SECRET, tolerance=600, now=1301))

    def test_malformed(self) -> None:
        good = self.header(1000)
        for h in ["", "garbage", "t=abc,v1=00", "v1=" + good.split("v1=")[1], "t=1000", None]:
            self.assertFalse(nocthost.verify_signature(self.BODY, h, self.SECRET, now=1000), h)


class WaitForActiveTests(Base):
    def test_suspended_and_stopped_fail_fast(self) -> None:
        for st in ("SUSPENDED", "STOPPED", "ARCHIVED", "DESTROYING"):
            f = self.fake([{"server": server(status=st)}])
            with self.assertRaises(NoctHostError) as cm:
                NoctHost(KEY).servers.wait_for_active("srv_1", interval=0.01)
            self.assertEqual(cm.exception.code, "server_failed")
            self.assertIn(st, cm.exception.message)
            self.assertEqual(len(f.calls), 1)

    def test_unknown_status_keeps_waiting(self) -> None:
        f = self.fake([{"server": server(status="MIGRATING")}, {"server": server(status="ACTIVE")}])
        self.assertEqual(NoctHost(KEY).wait_for_active("srv_1", interval=0.01)["status"], "ACTIVE")
        self.assertEqual(len(f.calls), 2)

    def test_transient_errors_tolerated_and_reset(self) -> None:
        f = self.fake([
            URLError("down"), (502, "bad"), {"server": server()},
            (503, "busy"), (500, "x"), (429, "slow"), URLError("down"), socket.timeout("t"),
            {"server": server(status="ACTIVE")},
        ])
        s = NoctHost(KEY, max_retries=0).wait_for_active("srv_1", interval=0.01)
        self.assertEqual(s["status"], "ACTIVE")
        self.assertEqual(len(f.calls), 9)

    def test_gives_up_after_n_transient(self) -> None:
        f = self.fake([URLError("down")] * 6)
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY, max_retries=0).wait_for_active("srv_1", interval=0.01)
        self.assertEqual(cm.exception.code, "network")
        self.assertEqual(len(f.calls), 6)

    def test_404_fails_at_once(self) -> None:
        f = self.fake([(404, {"error": "Server not found", "code": "not_found"})])
        with self.assertRaises(NoctHostError) as cm:
            NoctHost(KEY).wait_for_active("srv_1", interval=0.01)
        self.assertEqual((cm.exception.status, cm.exception.code), (404, "not_found"))
        self.assertEqual(len(f.calls), 1)


if __name__ == "__main__":
    unittest.main()
