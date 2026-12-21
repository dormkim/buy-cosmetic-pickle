"""계약 시험: 이 판이 부르는 도구 · 인자가 바이코스메틱 MCP 의 도구 목록과 맞는지.

- 평소: 12/22 에 받아 둔 도구 목록(tests/fixtures)과 맞대어 본다(네트워크 없음).
- MINIAPP_LIVE=1: 운영 buy-cosmetic.com 의 tools/list 를 지금 받아 맞대어 본다(읽기만, 주문 없음).
  몰이 도구를 바꾸면 이 시험이 깨져서, 공개 레포 CI 가 그날 바로 알려 준다.
"""
import importlib.util
import json
import os
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / "mini-app" / "app.py"
SNAPSHOT = ROOT / "tests" / "fixtures" / "mcp_tools_20261222.json"
GOOD = {"name": "김바이", "phone": "010-1234-5678", "email": "buyer@example.com",
        "postal_code": "04524", "address1": "서울시 어딘가 1", "address2": "101호"}


@pytest.fixture()
def mod(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("bc_app_contract", APP)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "PROFILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr(m, "PICKS", str(tmp_path / "picks.json"))
    m.TOKENS.clear()
    m._compat.update(at=0.0, value=None)
    return m


def snapshot():
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_contract_matches_snapshot(mod):
    assert mod.check_contract(snapshot()) == []


def test_contract_covers_exactly_the_allowed_tools(mod):
    assert set(mod.CONTRACT) == set(mod.ALLOWED_TOOLS)


def test_real_flow_sends_only_contract_arguments(mod, monkeypatch):
    sent = []

    def fake(name, args):
        sent.append((name, set(args)))
        if name == "search_offers":
            return {"offers": []}
        if name == "request_email_verification":
            return {"status": "sent"}
        if name == "confirm_email_verification":
            return {"buyer_token": "tok"}
        if name == "create_order":
            return {"order_no": "BC-1", "status": "created",
                    "payment_url": "https://buy-cosmetic.com/pay/x?t=a"}
        return {}

    monkeypatch.setattr(mod, "call_tool", fake)
    c = mod.app.test_client()
    c.get("/api/search?q=선크림")
    c.post("/api/verify/start", json=GOOD)
    c.post("/api/order", json={"offer_id": "A0001-001", "query": "토리든", "profile": GOOD,
                               "code": "12345678", "idempotency_key": "k-12345678"})
    names = [n for n, _ in sent]
    assert names == ["search_offers", "request_email_verification", "confirm_email_verification", "create_order"]
    for name, keys in sent:
        assert keys <= set(mod.CONTRACT[name]), (name, keys - set(mod.CONTRACT[name]))


@pytest.mark.parametrize("change, expect", [
    (lambda t: [x for x in t if x["name"] != "get_offer"], "get_offer: 도구 없음"),
    (lambda t: [dict(x, inputSchema={"properties": {}, "required": []}) if x["name"] == "search_offers" else x
                for x in t], "search_offers: 보내는 인자 q 없어짐"),
    (lambda t: [dict(x, inputSchema={**x["inputSchema"], "required": x["inputSchema"]["required"] + ["agent_id"],
                                     "properties": {**x["inputSchema"]["properties"], "agent_id": {}}})
                if x["name"] == "create_order" else x for x in t], "create_order: 새 필수 인자 agent_id"),
])
def test_contract_catches_shop_changes(mod, change, expect):
    assert expect in mod.check_contract(change(snapshot()))


def test_new_optional_argument_is_fine(mod):
    t = [dict(x, inputSchema={**x["inputSchema"], "properties": {**x["inputSchema"]["properties"], "new_hint": {}}})
         if x["name"] == "create_order" else x for x in snapshot()]
    assert mod.check_contract(t) == []


def test_compat_endpoint_reports_old_version_and_caches(mod, monkeypatch):
    calls = []

    def fake_list():
        calls.append(1)
        return [x for x in snapshot() if x["name"] != "create_order"]

    monkeypatch.setattr(mod, "list_tools", fake_list)
    c = mod.app.test_client()
    d = c.get("/api/compat").get_json()
    assert d["compat"]["ok"] is False and "create_order: 도구 없음" in d["compat"]["problems"]
    assert d["version"] == mod.UA.split()[0].rsplit("/", 1)[-1]
    c.get("/api/compat")
    assert len(calls) == 1  # 한 시간 안에는 다시 묻지 않는다


def test_compat_unknown_when_list_fails_and_not_cached(mod, monkeypatch):
    def boom():
        raise OSError("down")

    monkeypatch.setattr(mod, "list_tools", boom)
    d = mod.app.test_client().get("/api/compat").get_json()
    assert d["compat"]["ok"] is None
    assert mod._compat["value"] is None


def test_screen_shows_update_notice_only_on_false():
    html = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
    assert "api/compat" in html and "d.compat.ok === false" in html


@pytest.mark.skipif(os.environ.get("MINIAPP_LIVE") != "1", reason="운영 몰에 묻는 시험은 MINIAPP_LIVE=1 일 때만")
def test_live_shop_still_matches(mod):
    problems = mod.check_contract(mod.list_tools())
    assert problems == [], problems
