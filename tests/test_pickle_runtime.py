"""실제 피클 흉내: 요청마다 백엔드가 새로 뜨고, 저장해도 되는 폴더는 DATA_DIR 로만 알려 준다(12/22 실제 피클 0.8 에서 확인).

0.8 은 다른 이름(MINIAPP_DATA_DIR)만 봐서 코드 폴더에 썼고, 저장은 200 인데 다음 요청에서 사라졌다.
"""
import importlib.util
import json
import os
import pathlib
import stat

import pytest

APP = pathlib.Path(__file__).resolve().parents[1] / "mini-app" / "app.py"
GOOD = {"name": "김바이", "phone": "010-1234-5678", "email": "buyer@example.com",
        "postal_code": "", "address1": "서울시 어딘가 1", "address2": ""}
# 회사 서버의 OpenAPI 계약(createOrder 응답)에서 만든 꼴. 손으로 지어낸 꼴로 시험해 0.4~0.8.2 의 주문 버그를 놓쳤다.
ORDER = json.loads((APP.parents[1] / "tests" / "fixtures" / "create_order_20261222.json").read_text(encoding="utf-8"))
OFFER = {"offer_id": "A1-001", "name": "수분 세럼", "available": True, "prices": {"list": 20000}}


def shop(name, args):
    return {"search_offers": {"offers": [OFFER]}, "get_offer": {"offer": OFFER},
            "request_email_verification": {"status": "sent"}, "confirm_email_verification": {"buyer_token": "tok"},
            "create_order": ORDER}[name]


@pytest.fixture()
def pickle(tmp_path, monkeypatch):
    """한 요청에 새 프로세스 하나: 부를 때마다 app.py 를 처음부터 다시 읽는다."""
    monkeypatch.delenv("MINIAPP_DATA_DIR")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    os.mkdir(tmp_path / "data")

    def ask(method, path, body=None):
        spec = importlib.util.spec_from_file_location("bc_app_fresh", APP)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        m.call_tool = shop
        r = getattr(m.app.test_client(), method)(path, **({"json": body} if body is not None else {}))
        return r.status_code, r.get_json()

    ask.dir = tmp_path / "data"
    return ask


def test_picked_product_survives_the_next_request(pickle):
    assert pickle("get", "/api/search?q=세럼")[0] == 200
    assert pickle("post", "/api/pick", {"offer_id": "A1-001", "name": "화면이 보낸 이름"}) == (200, {"ok": True})
    pick = pickle("get", "/api/last")[1]["picks"][0]
    assert pick["offer_id"] == "A1-001" and pick["name"] == "수분 세럼"


def test_saved_profile_survives_the_next_request(pickle):
    assert pickle("post", "/api/profile", GOOD)[0] == 200
    assert pickle("get", "/api/profile")[1]["profile"]["name"] == "김바이"


def test_order_then_payment_link_is_readable_by_the_agent(pickle):
    pickle("get", "/api/search?q=세럼")
    assert pickle("post", "/api/verify/start", {**GOOD, "save": True})[0] == 200
    code, d = pickle("post", "/api/order", {"offer_id": "A1-001", "code": "12345678"})  # 받는 분 정보는 저장한 것을 쓴다
    assert code == 200 and d["ok"] and d["order"]["total"] == 15930 and d["order"]["order_no"] == "20261222-TEST01"
    last = pickle("get", "/api/last")[1]["picks"][0]
    assert last["kind"] == "payment" and last["name"] == "수분 세럼" and last["link"].startswith("https://buy-cosmetic.com/pay/")


def test_files_stay_private_and_leave_no_leftovers(pickle):
    pickle("get", "/api/search?q=세럼")
    pickle("post", "/api/pick", {"offer_id": "A1-001"})
    pickle("post", "/api/profile", GOOD)
    files = sorted(os.listdir(pickle.dir))
    assert files == ["names.json", "picks.json", "profile.json"]
    assert all(stat.S_IMODE(os.stat(pickle.dir / f).st_mode) == 0o600 for f in files)
    assert not any((APP.parent / f).exists() for f in files)
    assert "tok" not in "".join((pickle.dir / f).read_text(encoding="utf-8") for f in files)


def test_search_still_works_when_nothing_can_be_saved(pickle):
    os.chmod(pickle.dir, 0o500)
    try:
        code, d = pickle("get", "/api/search?q=세럼")
    finally:
        os.chmod(pickle.dir, 0o700)
    assert code == 200 and len(d["offers"]) == 1


@pytest.mark.parametrize("change", [{"total": None}, {"total": {"amount_minor": 15930}}, {"quote": None}, {"buyer_summary": "글자"},
                                    {"buyer_summary": {"text": 3}}, {"payment_url": None}, {"payment_due_at": None}])
def test_created_order_is_never_reported_as_a_failure(pickle, monkeypatch, change):
    """주문이 만들어진 뒤에는 응답 꼴이 달라져도 실패로 보이지 않는다(실패로 보이면 손님이 또 주문한다)."""
    monkeypatch.setitem(globals(), "ORDER", {**ORDER, **change})
    code, d = pickle("post", "/api/order", {"offer_id": "A1-001", "code": "12345678", "profile": GOOD})
    assert code == 200 and d["ok"] and d["order"]["order_no"] == "20261222-TEST01"


def test_lost_answer_says_unknown_not_failed(pickle, monkeypatch):
    real = shop

    def lost(name, args):
        if name == "create_order":
            raise TimeoutError("답이 없음")
        return real(name, args)

    monkeypatch.setitem(globals(), "shop", lost)
    code, d = pickle("post", "/api/order", {"offer_id": "A1-001", "code": "12345678", "profile": GOOD})
    assert code == 502 and d["code"] == "order_unknown"
