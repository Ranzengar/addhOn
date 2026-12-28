# SPDX-License-Identifier: AGPL-3.0-or-later
"""Security regressions against real transport modules with synthetic responses.

No HA, internet, cloud account, device or actual credential is needed.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import pathlib
import sys
import types
import unittest
from unittest.mock import AsyncMock

import aiohttp

ROOT = pathlib.Path(__file__).resolve().parents[2] / "custom_components" / "addhon"
# Import production modules under a private namespace; no HA __init__ side effects.
for name, path in (
    ("security_probe_addhon", ROOT),
    ("security_probe_addhon.client", ROOT / "client"),
    ("security_probe_addhon.client.transport", ROOT / "client" / "transport"),
):
    mod = types.ModuleType(name)
    mod.__path__ = [str(path)]
    sys.modules[name] = mod

from security_probe_addhon.client.transport import (
    api, auth, ciam_http, connection, oauth, security, tokens, translations,
)
from security_probe_addhon import debug_utils
from security_probe_addhon.client.transport.values import API_URL, AUTH_API


class Response:
    content_type = "application/json"

    def __init__(self, status=200, body=None, location=None, text=""):
        self.status = status
        self.body = {} if body is None else body
        self.headers = {"Location": location} if location is not None else {}
        self.page = text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def json(self, **_):
        return self.body

    async def text(self, **_):
        return self.page


class Session:
    def __init__(self, *responses):
        self.queue = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, str(url), kwargs))
        assert kwargs["allow_redirects"] is False
        return self.queue.pop(0)

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)


def conn_for(session):
    c = connection.HonConnection("synthetic@example.invalid", "synthetic", session=session)
    c._auth = types.SimpleNamespace(cognito_token="SYNTHETIC_COG", id_token="SYNTHETIC_ID",
                                    token_is_expired=False, token_expires_soon=False)
    c._check_headers = AsyncMock(return_value={"cognito-token": "SYNTHETIC_COG", "id-token": "SYNTHETIC_ID"})
    c.refresh_after_rejection = AsyncMock()
    return c


def appliance(guard, kind="WD", model="HWD100BD1499U1NI"):
    return types.SimpleNamespace(appliance_type=kind, model_name=model, mac_address="synthetic",
                                 options=[], casa_wd_start_permitted=guard)


class Origins(unittest.TestCase):
    def test_api_origin_exact(self):
        for url in (API_URL + "/x", API_URL + ":443/x"):
            self.assertEqual(security.require_origin(url, API_URL), url)
        for url in ("http://api-iot.he.services/x", API_URL + ":8443/x", API_URL + ".invalid/x",
                    "https://api-iot.he.services@other.invalid/x", "https://user@api-iot.he.services/x",
                    "https://127.0.0.1/x", "https://[::1]/x", API_URL + "\\evil.invalid",
                    " " + API_URL, "https://api-iot.he.services%2einvalid/x"):
            with self.subTest(url=url), self.assertRaises(security.TransportPolicyError):
                security.require_origin(url, API_URL)

    def test_login_links_block_not_rewrite(self):
        self.assertEqual(oauth.absolutize("/apex/ProgressiveLogin"), AUTH_API + "/apex/ProgressiveLogin")
        self.assertEqual(oauth.absolutize(AUTH_API + "/s/login"), AUTH_API + "/s/login")
        for value in ("http://account2.hon-smarthome.com/x", "//other.invalid/x",
                      "https:///unsafe", "https:unsafe", "///unsafe", "hon://mobilesdk/detect/oauth/done",
                      "/\t/unsafe", "https://[bad", "https://user@account2.hon-smarthome.com"):
            with self.subTest(value=value), self.assertRaises(security.TransportPolicyError):
                oauth.absolutize(value)

    def test_mfa_action_pin(self):
        page = '''ProgressiveLoginController <input name="emailcode"> {"name":"verifyEmailOTP","csrf":"synthetic","authorization":"synthetic"} "vid":"synthetic" <form name="ProgressiveLogin:j_id8" action="/ProgressiveLogin">'''
        ctx = oauth.detect_progressive_otp(page, AUTH_API + "/apex/ProgressiveLogin")
        self.assertIsNotNone(ctx)
        self.assertEqual(ctx.host, AUTH_API)
        self.assertEqual(ctx.vf_action, AUTH_API + "/ProgressiveLogin")
        for action in ("https://other.invalid/finish", "http://account2.hon-smarthome.com/finish"):
            with self.assertRaises(security.TransportPolicyError):
                oauth.detect_progressive_otp(page.replace('action="/ProgressiveLogin"', f'action="{action}"'),
                                            AUTH_API + "/apex/ProgressiveLogin")
        with self.assertRaises(security.TransportPolicyError):
            oauth.detect_progressive_otp(page, "https://other.invalid/ProgressiveLogin")

    def test_catalog_origin_pin(self):
        def config(url):
            return {"payload": {"language": {"jsonPath": url}}}
        url = security.CATALOG_ORIGIN + "/languages/language-it-1.json"
        self.assertEqual(translations.catalog_url(config(url)), url)
        for bad in ("http://assets.he-cdn.services/languages/x", "https://127.0.0.1/x",
                    "https://assets.he-cdn.services.other.invalid/x"):
            with self.assertRaises(security.TransportPolicyError):
                translations.catalog_url(config(bad))


class Redirects(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_redirect_never_sends_second_request(self):
        for status in (301, 302, 303, 307, 308):
            for target in ("https://other.invalid/receive", API_URL + "/other"):
                session = Session(Response(status, location=target))
                c = conn_for(session)
                with self.assertRaises(security.TransportPolicyError):
                    async with c.get(API_URL + "/read"):
                        self.fail("unexpected usable redirect")
                self.assertEqual(len(session.calls), 1)
                self.assertTrue(session.calls[0][2]["headers"]["id-token"])

    async def test_origin_checked_before_auth(self):
        c = conn_for(Session())
        with self.assertRaises(security.TransportPolicyError):
            async with c.get("http://api-iot.he.services/read"):
                pass
        c._check_headers.assert_not_awaited()

    async def test_get_same_origin_redirect_allowed_in_oauth(self):
        session = Session(Response(302, location="/next"), Response(200, text="OK"))
        async with security.guarded_request(session, "GET", AUTH_API + "/start",
                                            origin=AUTH_API, follow_get=True) as resp:
            self.assertEqual(await resp.text(), "OK")
        self.assertEqual([x[1] for x in session.calls], [AUTH_API + "/start", AUTH_API + "/next"])

    async def test_oauth_redirect_wrong_origin_not_followed(self):
        for target in ("https://other.invalid/next", "http://account2.hon-smarthome.com/x",
                       "https://account2.hon-smarthome.com:8443/x", "https://[bad"):
            session = Session(Response(302, location=target))
            with self.assertRaises(security.TransportPolicyError):
                async with security.guarded_request(session, "GET", AUTH_API + "/start",
                                                    origin=AUTH_API, follow_get=True):
                    pass
            self.assertEqual(len(session.calls), 1)

    async def test_exact_oauth_callback_is_parsed_locally_not_fetched(self):
        callback = "hon://mobilesdk/detect/oauth/done#access_token=synthetic&refresh_token=synthetic&id_token=synthetic"
        session = Session(Response(302, location=callback))
        a = auth.HonAuth(session, "synthetic@example.invalid", "synthetic", types.SimpleNamespace())
        with self.assertRaises(auth._NoAuthNeeded):
            await a._introduce()
        self.assertEqual(a.id_token, "synthetic")
        self.assertEqual(len(session.calls), 1)
        self.assertFalse(security.is_oauth_callback("hon://other.invalid/detect/oauth/done#id_token=x"))

    async def test_post_redirect_rejected_and_body_never_replayed(self):
        for status in (301, 302, 303, 307, 308):
            session = Session(Response(status, location=AUTH_API + "/next"))
            with self.assertRaises(security.TransportPolicyError):
                async with security.guarded_request(session, "POST", AUTH_API + "/login",
                                                    origin=AUTH_API, json={"password": "synthetic"}):
                    pass
            self.assertEqual(len(session.calls), 1)

    async def test_mfa_post_to_get_drops_secrets(self):
        session = Session(Response(303, location="/finish"), Response(200))
        async with security.guarded_request(
            session, "POST", AUTH_API + "/finish-it", origin=AUTH_API, follow_post_get=True,
            data={"viewstate": "synthetic"}, params={"code": "synthetic"},
            headers={"User-Agent": "synthetic-agent", "Authorization": "synthetic"},
        ):
            pass
        self.assertEqual(session.calls[1][0], "GET")
        self.assertEqual(session.calls[1][2], {"headers": {"User-Agent": "synthetic-agent"},
                                              "allow_redirects": False})

    async def test_redirect_hop_limit(self):
        session = Session(*[Response(302, location="/loop") for _ in range(8)])
        with self.assertRaises(security.TransportPolicyError):
            async with security.guarded_request(session, "GET", AUTH_API + "/loop",
                                                origin=AUTH_API, follow_get=True):
                pass
        self.assertEqual(len(session.calls), 6)

    async def test_auth_login_cannot_redirect_password(self):
        session = Session(Response(307, location="https://other.invalid/login"))
        a = auth.HonAuth(session, "synthetic@example.invalid", "synthetic", types.SimpleNamespace())
        a._fw_uid = "synthetic"
        a._loaded = {}
        with self.assertRaises(security.TransportPolicyError):
            await a._login()
        self.assertEqual(len(session.calls), 1)

    async def test_ciam_no_redirect(self):
        session = Session(Response(302, location="https://other.invalid/next"))
        a = types.SimpleNamespace(_session=session, _password="synthetic", _phase_tracker=None)
        with self.assertRaises(security.TransportPolicyError):
            await ciam_http.exchange(a, "authorize", {"password": "synthetic"})
        self.assertEqual(len(session.calls), 1)

    async def test_anonymous_catalog_fetch_validates_direct_call(self):
        session = Session()
        with self.assertRaises(security.TransportPolicyError):
            await translations.async_fetch_catalog(session, "https://other.invalid/catalog")
        self.assertEqual(session.calls, [])

    async def test_catalog_redirect_cannot_leave_origin(self):
        session = Session(Response(302, location="https://other.invalid/catalog"))
        with self.assertRaises(security.TransportPolicyError):
            await translations.async_fetch_catalog(session, security.CATALOG_ORIGIN + "/languages/x.json")
        self.assertEqual(len(session.calls), 1)
        self.assertNotIn("cognito-token", session.calls[0][2]["headers"])


class Commands(unittest.IsolatedAsyncioTestCase):
    async def test_start_guard_after_auth_wait(self):
        session = Session(Response(200, {"payload": {"resultCode": "0"}}))
        c = conn_for(session)
        valid = True

        async def headers(_):
            nonlocal valid
            await asyncio.sleep(0)
            valid = False
            return {}
        c._check_headers = headers
        a = appliance(lambda: valid)
        self.assertFalse(await api.HonApi(c).send_command(a, "startProgram", {}, {}))
        self.assertEqual(session.calls, [])

    async def test_start_refusal_refreshes_but_never_replays_even_when_still_valid(self):
        for status in (401, 403):
            session = Session(Response(status), Response(200, {"payload": {"resultCode": "0"}}))
            c = conn_for(session)
            self.assertFalse(await api.HonApi(c).send_command(appliance(lambda: True), "startProgram", {}, {}))
            self.assertEqual(len(session.calls), 1)
            c.refresh_after_rejection.assert_awaited_once()

    async def test_alias_guard_and_stop_pause(self):
        for name in ("stopProgram", "pauseProgram"):
            session = Session(Response(200, {"payload": {"resultCode": "0"}}))
            c = conn_for(session)
            self.assertTrue(await api.HonApi(c).send_command(appliance(lambda: False), name, {}, {}))
            self.assertEqual(len(session.calls), 1)
        session = Session()
        c = conn_for(session)
        self.assertFalse(await api.HonApi(c).send_command(appliance(lambda: False), "alias", {}, {},
                                                        wire_command="startProgram"))
        self.assertEqual(session.calls, [])

    async def test_successful_start_sends_once(self):
        session = Session(Response(200, {"payload": {"resultCode": "0"}}))
        c = conn_for(session)
        self.assertTrue(await api.HonApi(c).send_command(appliance(lambda: True), "startProgram", {}, {}))
        self.assertEqual(len(session.calls), 1)

    async def test_read_retry_unchanged(self):
        session = Session(Response(401), Response(200, {"payload": {"read": True}}))
        c = conn_for(session)
        async with c.get(API_URL + "/commands/v1/retrieve") as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(len(session.calls), 2)
        c.refresh_after_rejection.assert_awaited_once()

    async def test_known_read_only_post_can_retry(self):
        session = Session(Response(401), Response(200))
        c = conn_for(session)
        async with c.post(API_URL + "/unified-api/v1/view/appliance-list", json={}):
            pass
        self.assertEqual(len(session.calls), 2)

    async def test_diagnostics_cannot_send_command(self):
        c = conn_for(Session())
        with self.assertRaises(security.TransportPolicyError):
            async with c.send_once("post", API_URL + "/commands/v1/send", json={}):
                pass


class LimitsAndPrivacy(unittest.IsolatedAsyncioTestCase):
    async def test_dns_filters_actual_answers(self):
        class Resolver:
            def __init__(self, entries):
                self.entries = entries
            async def resolve(self, *_):
                return [{"host": host} for host in self.entries]
            async def close(self):
                pass
        resolver = security.PublicResolver()
        await resolver.close()
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.1.1", "::1", "::ffff:192.168.1.1", "224.0.0.1"):
            resolver._resolver = Resolver(["8.8.8.8", ip])
            with self.assertRaises(OSError):
                await resolver.resolve("synthetic.invalid")
        resolver._resolver = Resolver(["8.8.8.8", "2606:4700:4700::1111"])
        self.assertEqual(len(await resolver.resolve("synthetic.invalid")), 2)

    async def test_body_stream_limit_even_without_length(self):
        class Stream:
            async def iter_chunked(self, _):
                yield b"12345"
                yield b"67890"
        raw = types.SimpleNamespace(content=Stream(), content_length=None, charset="utf-8")
        with self.assertRaises(security.TransportPolicyError):
            await security.BoundedResponse(raw, 8).read()
        raw.content_length = 99
        with self.assertRaises(security.TransportPolicyError):
            await security.BoundedResponse(raw, 8).read()

    async def test_json_is_bounded_and_cached(self):
        class Stream:
            calls = 0
            async def iter_chunked(self, _):
                self.calls += 1
                yield b'{"value":42}'
        stream = Stream()
        raw = types.SimpleNamespace(content=stream, content_length=None, charset="utf-8")
        response = security.BoundedResponse(raw, 100)
        self.assertEqual(await response.json(), {"value": 42})
        self.assertEqual(await response.json(), {"value": 42})
        self.assertEqual(stream.calls, 1)
        with self.assertRaises(security.TransportPolicyError):
            security.bounded_json_text("[" * 65 + "0" + "]" * 65)
        self.assertEqual(security.bounded_json_text(json.dumps({"text": "[" * 100})), {"text": "[" * 100})

    async def test_redaction_recursive_and_text(self):
        data = {"attributes": {"cognitoTokenNew": "PRIVATE_COG", "message": "PRIVATE_TEXT",
                               "temperature": 42, "plain": "email synthetic@example.invalid",
                               "synthetic@example.invalid": "PRIVATE_KEY",
                               "token-PRIVATE": "PRIVATE_SECRET"},
                "sequence": [{"refreshToken": "PRIVATE_REFRESH"}]}
        safe = debug_utils.redact_identity(data)
        serialized = json.dumps(safe)
        for secret in ("PRIVATE_COG", "PRIVATE_TEXT", "synthetic@example.invalid", "PRIVATE_KEY",
                       "PRIVATE_SECRET", "PRIVATE_REFRESH"):
            self.assertNotIn(secret, serialized)
        self.assertEqual(safe["attributes"]["temperature"], 42)
        self.assertEqual(data["attributes"]["cognitoTokenNew"], "PRIVATE_COG")

    async def test_oauth_token_repr(self):
        value = tokens.OAuthTokens(access_token="PRIVATE_ACCESS", refresh_token="PRIVATE_RT",
                                   id_token="PRIVATE_ID", complete=True)
        self.assertNotIn("PRIVATE", repr(value))
        self.assertTrue(value.complete)


if __name__ == "__main__":
    unittest.main()
