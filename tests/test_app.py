"""미니앱 백엔드 시험. 바이코스메틱 MCP 는 가짜로 바꿔 끼워 실제 주문을 만들지 않는다."""
import importlib.util
import json
import os
import pathlib
import sys

import pytest

APP = pathlib.Path(__file__).resolve().parents[1] / "mini-app" / "app.py"


@pytest.fixture()
def mod(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("bc_app", APP)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "PROFILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr(m, "PICKS", str(tmp_path / "picks.json"))
    m.TOKENS.clear()
    m.calls = []

    def fake(name, args):
        assert name in m.ALLOWED_TOOLS
        m.calls.append((name, dict(args)))
        if name == "request_email_verification":
            return {"status": "sent"}
        if name == "confirm_email_verification":
            if args["code"] != "12345678":
                raise m.McpError("verification_code_invalid", "틀린 코드", {})
            return {"buyer_token": "tok-verified"}
        if name == "create_order":
            return {"order_no": "BC-1", "status": "created", "total": {"amount_minor": 15770},
                    "payment_due_at": "2026-12-21T14:59:00Z",
                    "payment_url": "https://buy-cosmetic.com/pay/x?t=abc"}
        raise AssertionError(name)

    monkeypatch.setattr(m, "call_tool", fake)
    return m


GOOD = {"name": "김바이", "phone": "010-1234-5678", "email": "buyer@example.com",
        "postal_code": "", "address1": "서울시 어딘가 1", "address2": ""}


def test_pay_order_is_never_allowed(mod):
    assert "pay_order" not in mod.ALLOWED_TOOLS


def test_verify_start_rejects_bad_fields_without_calling(mod):
    c = mod.app.test_client()
    r = c.post("/api/verify/start", json={**GOOD, "phone": "12", "email": "x"})
    assert r.status_code == 400 and set(r.get_json()["fields"]) == {"phone", "email"}
    assert mod.calls == []


def test_verify_start_saves_profile_privately(mod):
    c = mod.app.test_client()
    r = c.post("/api/verify/start", json=GOOD)
    assert r.get_json()["ok"] and mod.calls[0] == ("request_email_verification", {"email": "buyer@example.com"})
    saved = json.load(open(mod.PROFILE, encoding="utf-8"))
    assert saved["phone"] == "01012345678"
    assert oct(os.stat(mod.PROFILE).st_mode & 0o777) == "0o600"


def test_order_flow_creates_order_and_keeps_token_out_of_responses(mod):
    c = mod.app.test_client()
    r = c.post("/api/order", json={"offer_id": "A0001-001", "name": "세럼", "query": "토리든",
                                    "profile": GOOD, "code": "1234 5678", "idempotency_key": KEY})
    d = r.get_json()
    assert d["ok"] and d["order"]["payment_url"].startswith("https://buy-cosmetic.com/pay/")
    assert "tok-verified" not in r.get_data(as_text=True)
    name, args = mod.calls[-1]
    assert name == "create_order" and args["idempotency_key"] == KEY and args["items"] == [{"offer_id": "A0001-001", "qty": 1}]
    assert "토리든" in args["q_request"] and "postal_code" not in args
    picks = json.load(open(mod.PICKS, encoding="utf-8"))
    assert picks[0]["kind"] == "payment" and picks[0]["order_no"] == "BC-1"


def test_wrong_code_is_reported_and_no_order(mod):
    c = mod.app.test_client()
    r = c.post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD, "code": "00000000"})
    assert r.status_code == 422 and r.get_json()["code"] == "verification_code_invalid"
    assert all(n != "create_order" for n, _ in mod.calls)


KEY = "11111111-aaaa"


def test_retry_of_same_order_needs_no_new_code(mod):
    c = mod.app.test_client()
    c.post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD, "code": "12345678", "idempotency_key": KEY})
    r = c.post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD, "code": "", "idempotency_key": KEY})
    assert r.get_json()["ok"]
    assert [n for n, _ in mod.calls].count("confirm_email_verification") == 1


def test_new_order_without_code_is_refused_even_after_a_verified_one(mod):
    c = mod.app.test_client()
    c.post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD, "code": "12345678", "idempotency_key": KEY})
    r = c.post("/api/order", json={"offer_id": "A0001-002", "profile": GOOD, "idempotency_key": "22222222-bbbb"})
    assert r.status_code == 400 and r.get_json()["code"] == "code_required"
    r = c.post("/api/order", json={"offer_id": "A0001-002", "profile": {**GOOD, "email": "other@example.com"},
                                    "idempotency_key": KEY})
    assert r.status_code == 400 and r.get_json()["code"] == "code_required"


def test_auth_error_drops_cached_token(mod, monkeypatch):
    c = mod.app.test_client()
    c.post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD, "code": "12345678", "idempotency_key": KEY})
    real = mod.call_tool

    def deny(name, args):
        if name == "create_order":
            raise mod.McpError("email_verification_required", "x", {})
        return real(name, args)

    monkeypatch.setattr(mod, "call_tool", deny)
    c.post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD, "idempotency_key": KEY})
    assert KEY not in mod.TOKENS


def test_payment_url_outside_site_is_dropped(mod, monkeypatch):
    real = mod.call_tool

    def evil(name, args):
        if name == "create_order":
            return {"order_no": "BC-2", "total": {"amount_minor": "<b>1</b>"}, "payment_url": "javascript:alert(1)"}
        return real(name, args)

    monkeypatch.setattr(mod, "call_tool", evil)
    d = mod.app.test_client().post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD, "code": "12345678",
                                                       "idempotency_key": KEY}).get_json()
    assert d["order"]["payment_url"] is None and d["order"]["total"] is None
    assert not os.path.exists(mod.PICKS)


def test_existing_profile_is_made_private_and_unchecked_save_deletes_it(mod):
    open(mod.PROFILE, "w").write("{}")
    os.chmod(mod.PROFILE, 0o644)
    c = mod.app.test_client()
    c.post("/api/verify/start", json=GOOD)
    assert oct(os.stat(mod.PROFILE).st_mode & 0o777) == "0o600"
    c.post("/api/verify/start", json={**GOOD, "save": False})
    assert not os.path.exists(mod.PROFILE)


def test_get_payment_url_is_not_allowed_either(mod):
    assert set(mod.ALLOWED_TOOLS) == {"search_offers", "get_offer", "request_email_verification",
                                      "confirm_email_verification", "create_order"}


def test_missing_code_asks_for_it(mod):
    c = mod.app.test_client()
    r = c.post("/api/order", json={"offer_id": "A0001-001", "profile": GOOD})
    assert r.status_code == 400 and r.get_json()["code"] == "code_required"


def test_session_number_goes_into_user_agent_only_when_well_formed(mod):
    with mod.app.test_request_context("/", headers={"X-BC-Session": "a1b2c3d4"}):
        assert mod.ua() == mod.UA + " s/a1b2c3d4"
    with mod.app.test_request_context("/", headers={"X-BC-Session": "zz; Evil/1"}):
        assert mod.ua() == mod.UA
    assert mod.ua() == mod.UA  # 요청 밖
