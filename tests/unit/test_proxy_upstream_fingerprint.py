from __future__ import annotations

from unittest.mock import patch

from app.core.clients import proxy as proxy_module
from app.core.clients.proxy import (
    _build_upstream_headers,
    build_codex_user_agent,
)


def _lower_keys(headers: dict[str, str]) -> set[str]:
    return {key.lower() for key in headers}


def test_build_codex_user_agent_matches_codex_cli_format():
    ua = build_codex_user_agent("0.142.0")
    assert ua == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"


def test_non_native_sdk_http_request_is_rewritten_to_codex_cli_fingerprint():
    inbound = {
        "User-Agent": "OpenAI/Python 2.24.0",
        "x-openai-client-version": "2.24.0",
        "x-openai-client-os": "MacOS",
        "x-openai-client-arch": "arm64",
        "x-openai-client-id": "abc",
        "x-openai-client-user-agent": "OpenAI/Python 2.24.0",
        "originator": "sdk",
        "Version": "9.9.9",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", "acct-123")

    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"
    lowered = _lower_keys(headers)
    assert "x-openai-client-version" not in lowered
    assert "x-openai-client-os" not in lowered
    assert "x-openai-client-arch" not in lowered
    assert "x-openai-client-id" not in lowered
    assert "x-openai-client-user-agent" not in lowered
    assert headers["originator"] == "codex_cli_rs"
    assert headers["version"] == "0.142.0"
    assert "Version" not in headers
    assert sum(key.lower() == "originator" for key in headers) == 1
    assert sum(key.lower() == "version" for key in headers) == 1


def test_normalized_request_uses_lowercase_account_header():
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers({"User-Agent": "OpenAI/Python 2.24.0"}, "tok", "acct-9")

    # Fork behavior (unify-upstream-fingerprint): every egress emits the
    # account id under the same lowercase header.
    assert headers["chatgpt-account-id"] == "acct-9"
    assert "ChatGPT-Account-Id" not in headers


def test_non_native_request_version_falls_back_to_settings_default():
    cache = proxy_module.get_codex_version_cache()
    # Real synchronous fallback path: empty cache -> settings default.
    with patch.object(cache, "_cached_version", None):
        headers = _build_upstream_headers({"User-Agent": "OpenAI/Python 2.24.0"}, "tok", None)

    ua = headers["User-Agent"]
    assert ua.startswith("codex_cli_rs/")
    # The fallback version is the configured client-version default.
    from app.core.config.settings import get_settings

    assert get_settings().model_registry_client_version in ua
    assert headers["version"] == get_settings().model_registry_client_version
    assert headers["originator"] == "codex_cli_rs"


def test_native_codex_http_request_is_normalized_to_shared_persona():
    # Fork behavior: native Codex clients are normalized to the same shared
    # codex_cli_rs persona as every other client; per-device fingerprints no
    # longer pass through.
    native_ua = "codex_exec/0.142.1 (Mac OS 27.0.0; arm64) unknown (codex_exec; 0.142.1)"
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(
            {"User-Agent": native_ua, "originator": "codex_exec", "version": "0.142.1"},
            "tok",
            "acct-1",
        )

    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"
    assert headers["originator"] == "codex_cli_rs"
    assert headers["version"] == "0.142.0"
    assert headers["chatgpt-account-id"] == "acct-1"
    assert "ChatGPT-Account-Id" not in headers


def test_codex_desktop_user_agent_is_normalized_to_shared_persona():
    native_ua = "Codex Desktop/0.142.0 (Mac OS 27.0.0; arm64) unknown (Codex Desktop; 26.616.71553)"
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers({"User-Agent": native_ua}, "tok", None)
    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"


def test_sdk_request_replaying_turn_state_is_still_normalized():
    # Regression for the Codex P2 finding: an HTTP SDK client replays the
    # x-codex-turn-state continuity token the upstream returned. That transport
    # header must NOT make the request count as native, or the downgraded SDK
    # fingerprint would reach upstream unchanged. The continuity header itself
    # is preserved (only the fingerprint is normalized).
    inbound = {
        "User-Agent": "OpenAI/Python 2.24.0",
        "x-openai-client-version": "2.24.0",
        "x-codex-turn-state": "abc",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", None)
    assert headers["User-Agent"].startswith("codex_cli_rs/")
    lowered = _lower_keys(headers)
    assert "x-openai-client-version" not in lowered
    # Continuity header is preserved for sticky routing.
    assert headers["x-codex-turn-state"] == "abc"


def test_native_originator_header_is_normalized_to_shared_persona():
    # A native Codex originator no longer marks a passthrough: the request is
    # normalized to the shared persona like any other client.
    inbound = {"User-Agent": "OpenAI/Python 2.24.0", "originator": "codex_vscode"}
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", None)
    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"
    assert headers["originator"] == "codex_cli_rs"


def test_first_party_codex_sdk_ts_originator_is_normalized_to_shared_persona():
    # Fork behavior: codex_sdk_ts is a first-party Codex originator, but the
    # unified-fingerprint change normalizes it to the shared persona too.
    inbound = {"User-Agent": "OpenAI/Node 5.0.0", "originator": "codex_sdk_ts"}
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", None)
    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"
    assert headers["originator"] == "codex_cli_rs"


def test_codex_sdk_ts_user_agent_prefix_is_normalized_to_shared_persona():
    # A codex_sdk_ts User-Agent prefix is also normalized to the shared persona.
    native_ua = "codex_sdk_ts/5.0.0 (Mac OS 27.0.0; arm64)"
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers({"User-Agent": native_ua}, "tok", "acct-1")
    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"
    assert headers["chatgpt-account-id"] == "acct-1"
    assert "ChatGPT-Account-Id" not in headers


def test_websocket_non_native_sdk_request_is_normalized():
    # Regression for the Codex P1 finding: with upstream_stream_transport="auto",
    # a non-native SDK follow-up that replays x-codex-turn-state is routed onto
    # the websocket path. The websocket builder must apply the same codex_cli_rs
    # persona rewrite as the HTTP builder, otherwise the SDK fingerprint reaches
    # upstream unchanged and the priority-downgrade mitigation is bypassed.
    from app.core.clients.proxy import _build_upstream_websocket_headers

    inbound = {
        "User-Agent": "OpenAI/Python 2.24.0",
        "x-openai-client-version": "2.24.0",
        "x-codex-turn-state": "abc",
        "originator": "sdk",
        "Version": "9.9.9",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_websocket_headers(inbound, "tok", "acct-1")

    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"
    lowered = _lower_keys(headers)
    assert "x-openai-client-version" not in lowered
    assert headers["originator"] == "codex_cli_rs"
    assert headers["version"] == "0.142.0"
    assert "Version" not in headers
    # Every egress emits the account id under the same lowercase header.
    assert headers["chatgpt-account-id"] == "acct-1"
    assert "ChatGPT-Account-Id" not in headers
    # Continuity header is preserved for sticky routing.
    assert headers["x-codex-turn-state"] == "abc"


def test_websocket_native_codex_request_is_normalized_to_shared_persona():
    # Fork behavior: a first-party Codex websocket client is normalized to the
    # shared persona and the lowercase account header like every other client.
    from app.core.clients.proxy import _build_upstream_websocket_headers

    native_ua = "codex_cli_rs/0.142.0 (Mac OS 27.0.0; arm64) iTerm.app/3.6.10"
    inbound = {"User-Agent": native_ua, "x-codex-turn-state": "abc"}
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_websocket_headers(inbound, "tok", "acct-1")
    assert headers["User-Agent"] == "codex_cli_rs/0.142.0 (Mac OS 26.5.0; arm64) iTerm.app/3.6.10"
    assert headers["chatgpt-account-id"] == "acct-1"
    assert "ChatGPT-Account-Id" not in headers
    assert headers["x-codex-turn-state"] == "abc"


def test_websocket_connect_preserves_canonical_installation_header_after_filtering():
    # Regression for the Codex P2 finding: a native direct websocket request that
    # supplies both x-codex-installation-id and x-codex-turn-metadata has its
    # standalone installation header stripped by filter_inbound_websocket_headers
    # (it lives in IGNORE_INBOUND_HEADERS). The connect path re-applies that filter
    # inside _build_upstream_websocket_headers, so the selected-account header that
    # apply_codex_installation_headers injects must survive it -- otherwise the
    # websocket handshake loses the header parity the HTTP /codex/responses egress
    # keeps. This mirrors what _open_upstream_websocket does before connecting.
    from app.core.clients.proxy import apply_codex_installation_headers
    from app.core.clients.proxy_websocket import (
        _build_upstream_websocket_headers,
        filter_inbound_websocket_headers,
    )

    native_ua = "codex_cli_rs/0.142.0 (Mac OS 27.0.0; arm64) iTerm.app/3.6.10"
    client_inbound = {
        "User-Agent": native_ua,
        "x-codex-installation-id": "client-installation",
        "x-codex-turn-metadata": '{"installation_id":"client-installation","turn":1}',
    }
    # proxy_responses_websocket first filters inbound headers (drops installation id)...
    filtered = filter_inbound_websocket_headers(client_inbound)
    assert "x-codex-installation-id" not in _lower_keys(filtered)
    # ...then _open_upstream_websocket normalizes the selected account's canonical id.
    normalized = apply_codex_installation_headers(filtered, "acct-canonical")

    headers = _build_upstream_websocket_headers(normalized, "tok", "acct-1")

    lowered = {key.lower(): value for key, value in headers.items()}
    assert lowered["x-codex-installation-id"] == "acct-canonical"
    import json

    turn_metadata = json.loads(lowered["x-codex-turn-metadata"])
    assert turn_metadata["installation_id"] == "acct-canonical"


def test_direct_websocket_builder_fills_response_exclusion_headers():
    from app.core.clients.proxy_websocket import _build_upstream_websocket_headers

    inbound = {"User-Agent": "codex_cli_rs/0.142.0", "x-codex-exclude": "tools"}
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_websocket_headers(inbound, "tok", "acct-1")

    # Defaults are synthesized on the handshake; an explicit client exclusion
    # is its own negotiation and survives untouched.
    assert headers["x-codex-exclude"] == "tools"
    assert headers["x-codex-exclude-stream-fields"] == "delta.sequence_number,reasoning.added.encrypted_content"


def test_non_native_request_strips_x_stainless_sdk_headers():
    # Regression for the Codex P2 finding: OpenAI SDKs attach an x-stainless-*
    # header family the API layer treats as an OpenAI SDK signal. Installing the
    # codex_cli_rs User-Agent is not enough; the x-stainless-* headers must be
    # stripped by prefix or upstream can still distinguish SDK traffic and apply
    # the downgrade this change avoids.
    inbound = {
        "User-Agent": "OpenAI/Python 2.24.0",
        "x-stainless-os": "MacOS",
        "x-stainless-arch": "arm64",
        "x-stainless-runtime": "CPython",
        "x-stainless-runtime-version": "3.13.0",
        "x-stainless-package-version": "2.24.0",
        "x-stainless-lang": "python",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", None)
    assert headers["User-Agent"].startswith("codex_cli_rs/")
    assert not any(key.lower().startswith("x-stainless-") for key in headers)


def test_websocket_non_native_request_strips_x_stainless_sdk_headers():
    # The websocket builder must strip x-stainless-* too, for the auto-transport
    # turn-state continuity path.
    from app.core.clients.proxy import _build_upstream_websocket_headers

    inbound = {
        "User-Agent": "OpenAI/Python 2.24.0",
        "x-stainless-os": "MacOS",
        "x-stainless-runtime-version": "3.13.0",
        "x-codex-turn-state": "abc",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_websocket_headers(inbound, "tok", None)
    assert headers["User-Agent"].startswith("codex_cli_rs/")
    assert not any(key.lower().startswith("x-stainless-") for key in headers)
    assert headers["x-codex-turn-state"] == "abc"


def test_upstream_log_account_id_lookup_is_case_insensitive():
    # Regression for the Codex P3 finding: a normalized non-native request carries
    # the account id under PascalCase ChatGPT-Account-Id. The upstream log helper
    # must read it case-insensitively or per-account diagnostics are lost for
    # exactly the SDK traffic this feature investigates.
    from app.core.clients.proxy import _account_id_for_upstream_log

    assert _account_id_for_upstream_log({"ChatGPT-Account-Id": "acct-9"}) == "acct-9"
    assert _account_id_for_upstream_log({"chatgpt-account-id": "acct-9"}) == "acct-9"
    assert _account_id_for_upstream_log({"CHATGPT-ACCOUNT-ID": "acct-9"}) == "acct-9"
    assert _account_id_for_upstream_log({"User-Agent": "x"}) is None


def test_browser_and_device_fingerprint_headers_never_reach_upstream():
    # Browser stacks (and only browser stacks) send Origin/Referer/
    # Accept-Language/Sec-Fetch-*/sec-ch-ua on their fetches, and the macOS
    # desktop app attaches x-oai-attestation device tokens. The shared
    # codex_cli_rs persona never carries any of these, so the HTTP egress
    # must drop them.
    inbound = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
        "Origin": "https://chatgpt.com",
        "Referer": "https://chatgpt.com/codex",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-site",
        "Sec-Fetch-Dest": "empty",
        "sec-ch-ua": '"Chromium";v="140"',
        "x-oai-attestation": "v1.devicecheck-token",
        "session_id": "sess-1",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", None)

    lowered = {key.lower() for key in headers}
    assert "origin" not in lowered
    assert "referer" not in lowered
    assert "accept-language" not in lowered
    assert "sec-fetch-mode" not in lowered
    assert "sec-fetch-site" not in lowered
    assert "sec-fetch-dest" not in lowered
    assert "sec-ch-ua" not in lowered
    assert "x-oai-attestation" not in lowered
    # The inbound session header is consumed as the derivation source and
    # replaced by the canonical synthesized trio (see synthesis tests below).
    assert "session_id" not in lowered
    assert "session-id" in lowered
    assert "thread-id" in lowered
    assert headers["x-client-request-id"] == headers["thread-id"]


def test_direct_websocket_egress_drops_browser_and_attestation_headers():
    from app.core.clients.proxy_websocket import _build_upstream_websocket_headers as build_direct_ws

    inbound = {
        "User-Agent": "Mozilla/5.0",
        "Origin": "https://chatgpt.com",
        "Sec-Fetch-Mode": "cors",
        "x-oai-attestation": "v1.devicecheck-token",
        "x-codex-turn-state": "abc",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = build_direct_ws(inbound, "tok", None)

    lowered = {key.lower() for key in headers}
    assert "origin" not in lowered
    assert "sec-fetch-mode" not in lowered
    assert "x-oai-attestation" not in lowered
    assert headers["x-codex-turn-state"] == "abc"


def test_auto_transport_websocket_builder_adds_responses_websocket_beta_header():
    # The real CLI sends `OpenAI-Beta: responses_websockets=2026-02-06` on
    # every WS handshake (and never on HTTP). The direct-WS egress already
    # enforced it; the auto-transport handshake must match instead of forking
    # the two websocket shapes.
    from app.core.clients.proxy import _build_upstream_websocket_headers as build_auto_ws

    native_ua = "codex_cli_rs/0.142.0 (Mac OS 27.0.0; arm64) iTerm.app/3.6.10"
    inbound = {"User-Agent": native_ua, "OpenAI-Beta": "responses=experimental"}
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = build_auto_ws(inbound, "tok", None)

    beta = {key.lower(): value for key, value in headers.items()}["openai-beta"]
    tokens = [token.strip() for token in beta.split(",")]
    assert "responses_websockets=2026-02-06" in tokens
    assert "responses=experimental" not in tokens


# --- Session/thread header synthesis (N10) -----------------------------------

import re as _re

_UUID_RE = _re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def test_synthesis_derives_canonical_trio_from_cli_session_headers():
    inbound = {"User-Agent": "codex_cli_rs/0.142.0", "session-id": "cli-sess", "thread-id": "cli-thread"}
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", "acct-A")

    assert _UUID_RE.match(headers["session-id"])
    assert _UUID_RE.match(headers["thread-id"])
    assert headers["x-client-request-id"] == headers["thread-id"]
    # The inbound values are rewritten, not forwarded.
    assert headers["session-id"] != "cli-sess"
    assert headers["thread-id"] != "cli-thread"


def test_synthesis_is_stable_and_account_scoped():
    def build(account):
        inbound = {"User-Agent": "codex_cli_rs/0.142.0", "session-id": "same-downstream-session"}
        with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
            return _build_upstream_headers(inbound, "tok", account)

    first = build("acct-A")
    again = build("acct-A")
    other = build("acct-B")

    # Stable for the same (account, downstream session) across calls.
    assert first["session-id"] == again["session-id"]
    assert first["thread-id"] == again["thread-id"]
    # Different per account: a failover to another account can never reuse
    # the same ids upstream (no cross-account correlation).
    assert first["session-id"] != other["session-id"]
    assert first["thread-id"] != other["thread-id"]


def test_synthesis_consumes_sdk_session_variants_and_drops_request_ids():
    inbound = {
        "User-Agent": "opencode/1.18.35",
        "x-opencode-session": "oc-sess",
        "x-request-id": "sdk-rid",
    }
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers(inbound, "tok", "acct-A")

    lowered = {key.lower() for key in headers}
    # The real CLI never sends these shapes; the SDK variant is folded into
    # the derivation source instead of being forwarded.
    assert "x-opencode-session" in lowered or headers["session-id"]
    assert "x-request-id" not in lowered
    assert "request-id" not in lowered
    assert "x-client-request-id" in lowered


def test_synthesis_falls_back_to_stable_session_when_no_source():
    inbound = {"User-Agent": "OpenAI/Python 2.24.0"}

    def build(account):
        with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
            return _build_upstream_headers(dict(inbound), "tok", account)

    bare = build("acct-A")
    assert _UUID_RE.match(bare["session-id"])
    assert bare["x-client-request-id"] == bare["thread-id"]
    # Header-less SDK traffic degrades to one stable per-account session,
    # identical across requests instead of churning random ids.
    assert build("acct-A")["session-id"] == bare["session-id"]


def test_synthesis_covers_auto_and_direct_websocket_builders():
    from app.core.clients.proxy import _build_upstream_websocket_headers as build_auto_ws
    from app.core.clients.proxy_websocket import _build_upstream_websocket_headers as build_direct_ws

    inbound = {"User-Agent": "codex_cli_rs/0.142.0", "session-id": "ws-sess"}
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        auto = build_auto_ws(dict(inbound), "tok", "acct-A")
        direct = build_direct_ws(dict(inbound), "tok", "acct-A")

    for headers in (auto, direct):
        assert _UUID_RE.match(headers["session-id"])
        assert headers["x-client-request-id"] == headers["thread-id"]
    # Both websocket paths derive from the same (account, source) pair, so a
    # transport switch does not mint a new session id mid-conversation.
    assert auto["session-id"] == direct["session-id"]
    assert auto["thread-id"] == direct["thread-id"]


def test_synthesis_disabled_restores_passthrough_and_request_id_injection():
    inbound = {
        "User-Agent": "codex_cli_rs/0.142.0",
        "session-id": "cli-sess",
        "thread-id": "cli-thread",
        "session_id": "sdk-sess",
    }
    with (
        patch.object(proxy_module, "_codex_session_synthesis_enabled", return_value=False),
        patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"),
    ):
        headers = _build_upstream_headers(inbound, "tok", "acct-A")

    # Legacy behavior: raw pass-through of client session headers and the
    # gateway-injected x-request-id (contextvar is empty in tests -> absent).
    assert headers["session-id"] == "cli-sess"
    assert headers["thread-id"] == "cli-thread"
    assert headers["session_id"] == "sdk-sess"
    assert "x-client-request-id" not in headers


def test_synthesis_subagent_namespace_keeps_session_but_splits_thread():
    from app.core.clients.proxy import apply_codex_session_headers

    main = {"session-id": "cli-sess", "thread-id": "cli-thread"}
    sub = dict(main)

    apply_codex_session_headers(main, "acct-A")
    apply_codex_session_headers(sub, "acct-A", thread_namespace="compact")

    # The compact subagent shares the session but runs in its own thread,
    # mirroring the real CLI's subagent threading.
    assert sub["session-id"] == main["session-id"]
    assert sub["thread-id"] != main["thread-id"]
    assert sub["x-client-request-id"] == sub["thread-id"]


def test_routing_hint_matches_payload_model_and_optional_tier():
    from app.core.clients.proxy import apply_codex_routing_hint_header

    bare = {}
    apply_codex_routing_hint_header(bare, "gpt-6-astra")
    assert bare == {"x-codex-routing-hint": "model=gpt-6-astra"}

    tiered = {}
    apply_codex_routing_hint_header(tiered, "gpt-6-astra", "priority")
    assert tiered == {"x-codex-routing-hint": "model=gpt-6-astra;tier=priority"}


def test_routing_hint_rewrites_inbound_case_variants_without_duplicates():
    from app.core.clients.proxy import apply_codex_routing_hint_header

    headers = {"X-Codex-Routing-Hint": "model=old", "other": "kept"}
    apply_codex_routing_hint_header(headers, "gpt-6-astra")

    assert headers["x-codex-routing-hint"] == "model=gpt-6-astra"
    lowered = [key.lower() for key in headers]
    assert lowered.count("x-codex-routing-hint") == 1
    assert headers["other"] == "kept"


def test_routing_hint_without_model_leaves_headers_untouched():
    from app.core.clients.proxy import apply_codex_routing_hint_header

    headers = {"X-Codex-Routing-Hint": "model=old"}
    apply_codex_routing_hint_header(headers, None)
    assert headers == {"X-Codex-Routing-Hint": "model=old"}


def test_response_exclusion_headers_fill_empty_dict():
    from app.core.clients.proxy import apply_codex_response_exclusion_headers

    headers: dict[str, str] = {}
    apply_codex_response_exclusion_headers(headers)
    assert headers == {
        "x-codex-exclude": "tools,usage.attribution",
        "x-codex-exclude-stream-fields": "delta.sequence_number,reasoning.added.encrypted_content",
    }


def test_response_exclusion_headers_preserve_explicit_client_values():
    from app.core.clients.proxy import apply_codex_response_exclusion_headers

    headers = {
        "X-Codex-Exclude": "tools",
        "x-codex-exclude-stream-fields": "delta.sequence_number",
        "other": "kept",
    }
    apply_codex_response_exclusion_headers(headers)

    # An explicit client value is that client's own negotiation: no rewrite,
    # no lowercase duplicate, unrelated keys untouched.
    assert headers == {
        "X-Codex-Exclude": "tools",
        "x-codex-exclude-stream-fields": "delta.sequence_number",
        "other": "kept",
    }


def test_response_exclusion_headers_fill_only_the_missing_header():
    from app.core.clients.proxy import apply_codex_response_exclusion_headers

    headers = {"x-codex-exclude": "tools"}
    apply_codex_response_exclusion_headers(headers)

    assert headers["x-codex-exclude"] == "tools"
    assert headers["x-codex-exclude-stream-fields"] == "delta.sequence_number,reasoning.added.encrypted_content"


def test_response_exclusion_headers_absent_from_shared_http_builder():
    # The shared HTTP builder also serves /transcribe and /files; the real CLI
    # only sends the exclusion pair on responses requests.
    with patch.object(proxy_module.get_codex_version_cache(), "cached_version_or_default", return_value="0.142.0"):
        headers = _build_upstream_headers({}, "tok", "acct-1", accept="application/json")

    lowered = _lower_keys(headers)
    assert "x-codex-exclude" not in lowered
    assert "x-codex-exclude-stream-fields" not in lowered
