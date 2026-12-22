"""혜택 코드 시험: 붙여 넣은 글에서 읽기 · 저장 · 지우기 · 인증과 주문 요청에 싣기 · 인증 결과(쿠폰) 보이기."""
import importlib.util
import json
import logging
import os
import pathlib
import stat
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / "mini-app" / "app.py"
SCRIPT = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8").split("<script>")[1].split("</script>")[0]
ORDER = json.loads((ROOT / "tests" / "fixtures" / "create_order_20261222.json").read_text(encoding="utf-8"))
# 회사 서버의 발급 함수(benefit-code.ts generateBenefitCode)로 만든 시험용 값. 운영에서 나간 코드가 아니다.
CODE, OTHER, LETTERS = "F6ZR7E5GKG", "2FDM683SEP", "CTBAGWDYSB"
SITE = "https://buy-cosmetic.com"
GOOD = {"name": "김바이", "phone": "010-1234-5678", "email": "buyer@example.com",
        "postal_code": "", "address1": "서울시 어딘가 1", "address2": ""}
ORDER_BODY = {"offer_id": "A1-001", "code": "12345678", "profile": GOOD, "idempotency_key": "11111111-aaaa"}


@pytest.fixture()
def pickle(tmp_path, monkeypatch):
    """실제 피클처럼 요청마다 app.py 를 새로 읽고, 저장은 DATA_DIR 에만 남는다. calls 에 몰에 보낸 인자가 쌓인다."""
    monkeypatch.delenv("MINIAPP_DATA_DIR")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    os.mkdir(tmp_path / "data")
    answers = {"request_email_verification": {"status": "sent"}, "confirm_email_verification": {"buyer_token": "tok"},
               "create_order": ORDER}

    def shop(name, args):
        ask.calls.append((name, dict(args)))
        if isinstance(answers[name], Exception):
            raise answers[name]
        return answers[name]

    def ask(method, path, body=None):
        m = load()
        m.call_tool = shop
        r = getattr(m.app.test_client(), method)(path, **({"json": body} if body is not None else {}))
        return r.status_code, r.get_json()

    ask.calls, ask.answers, ask.dir = [], answers, tmp_path / "data"
    return ask


def load():
    spec = importlib.util.spec_from_file_location("bc_app_benefit", APP)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------- 1. 코드 읽기 표

@pytest.mark.parametrize("raw,want", [
    # 코드만
    (CODE, CODE), (LETTERS, LETTERS), (CODE.lower(), CODE), (f"  {CODE}\n", CODE), ("F6ZR7-E5GKG", CODE), ("f6zr 7e5g kg", CODE),
    ("4TOYKCT2PP", "4T0YKCT2PP"), ("Ｆ６ＺＲ７Ｅ５ＧＫＧ", CODE), (f"​{CODE}﻿", CODE),
    # 주소
    (f"{SITE}/promo/{CODE}", CODE), (f"{SITE}/promo/{CODE}/", CODE), (f"{SITE}/start?promo={CODE}", CODE), (f"{SITE}/?c={CODE}", CODE),
    (f"{SITE}?promo={CODE}", CODE), (f"{SITE}/start?utm_source=a&promo={CODE.lower()}&v=b", CODE),
    (f"{SITE}/onboarding/antler/{CODE}", CODE), (f"{SITE}/onboarding/antler/{CODE}?v=a&utm_source=x", CODE),
    (f"buy-cosmetic.com/promo/{CODE}", CODE), (f"/promo/{CODE}", CODE), (f"/onboarding/antler/{CODE}", CODE), (f"/start?promo={CODE}", CODE), (f"?c={CODE}", CODE),
    # 프로모션 주소: 지금은 /welcome, 먼저 나간 /onboarding 도 계속 읽는다
    (f"{SITE}/welcome/antler/{CODE}", CODE), (f"{SITE}/welcome/antler/{CODE}/", CODE), (f"{SITE}/onboarding/antler/{CODE}/", CODE),
    (f"{SITE}/welcome/antler/{CODE.lower()}?v=a&utm_source=x", CODE), (f"buy-cosmetic.com/welcome/antler/{CODE}", CODE), (f"/welcome/antler/{CODE}/", CODE),
    (f"{SITE}/welcome/antler/{CODE} 에서 선크림 찾아 줘. 이메일 인증을 요청하거나 주문할 때 이 코드를 같이 넣어 줘.", CODE),
    (f"친구가 준 주소예요 → {SITE}/welcome/antler/{CODE}/ 여기서 골라 줘", CODE), (f"{SITE}/onboarding/antler/{CODE}/에서 골라 줘", CODE),
    (f"{SITE}/welcome/antler/{CODE}?promo={OTHER}", CODE), (f"{SITE}/welcome/%EC%95%A4%ED%8B%80%EB%9F%AC/{CODE}", CODE),
    # 결정 409: 경로가 쿼리보다, promo 가 c 보다 먼저. promo 가 틀리면 c 를 본다
    (f"{SITE}/promo/{CODE}?promo={OTHER}", CODE), (f"{SITE}/?c={OTHER}&promo={CODE}", CODE), (f"{SITE}/?promo=bad&c={CODE}", CODE),
    # 문장 속
    (f"{SITE}/promo/{CODE} 에서 선크림 찾아 줘. 혜택 코드: {CODE} — 이메일 인증을 요청하거나 주문할 때 이 코드를 같이 넣어 줘.", CODE),
    (f"{SITE}/promo/{CODE}에서 골라 줘", CODE), (f"혜택 코드는 {CODE}예요", CODE), (f"혜택 코드:{CODE.lower()}.", CODE), (f"코드/{CODE}", CODE),
    # 다른 주소가 먼저 있어도 우리 주소의 코드를 읽는다
    (f"https://example.com/promo/{OTHER} {SITE}/promo/{CODE}", CODE),
])
def test_code_is_read_from_what_people_paste(raw, want):
    assert load().read_benefit_code(raw) == want


@pytest.mark.parametrize("raw", [
    "", "   ", None, 3, [CODE], "안녕하세요", CODE[:9], CODE + "A", "F6ZR7E5GKH",  # 확인 글자가 틀림
    "U6ZR7E5GKG", f"{SITE}/", f"{SITE}/start", f"{SITE}/promo/", f"{SITE}/promo/F6ZR7E5GKH", f"{SITE}/promo/{CODE}X",
    f"{SITE}/onboarding/antler", f"{SITE}/welcome/antler", f"{SITE}/welcome/{CODE[:9]}", f"{SITE}/welcome/antler/F6ZR7E5GKH", f"https://example.com/welcome/antler/{CODE}", f"{SITE}/invite/ABCD1234", f"{SITE}/?i=ABCD1234",
    f"https://example.com/promo/{CODE}", f"https://buy-cosmetic.com.example.com/promo/{CODE}", f"https://notbuy-cosmetic.com/?c={CODE}",
    "가" * 2000 + CODE,  # 너무 긴 글은 앞 2000자만 본다
])
def test_anything_else_is_not_a_code(raw):
    assert load().read_benefit_code(raw) == ""


# ---------------------------------------------------------------- 2. 저장 · 지우기

def test_code_survives_the_next_request_and_can_be_cleared(pickle):
    assert pickle("get", "/api/benefit") == (200, {"ok": True, "code": ""})
    assert pickle("post", "/api/benefit", {"text": f"{SITE}/promo/{CODE}"}) == (200, {"ok": True, "code": CODE})
    assert pickle("get", "/api/benefit")[1]["code"] == CODE
    assert stat.S_IMODE(os.stat(pickle.dir / "benefit.json").st_mode) == 0o600
    for _ in range(2):  # 없는 것을 또 지워도 괜찮다
        assert pickle("post", "/api/benefit/clear", {}) == (200, {"ok": True, "code": ""})
    assert pickle("get", "/api/benefit")[1]["code"] == "" and os.listdir(pickle.dir) == []
    assert pickle.calls == []  # 바이코스메틱은 부르지 않는다


@pytest.mark.parametrize("body", [{"text": "이상한 글"}, {"text": ""}, {"text": 3}, {}, [], "x"])
def test_unreadable_text_is_told_kindly_and_keeps_the_saved_code(pickle, body):
    pickle("post", "/api/benefit", {"text": CODE})
    status, d = pickle("post", "/api/benefit", body)
    assert status == 400 and "찾지 못했어요" in d["detail"] and "코드 없이도" in d["detail"]
    assert pickle("get", "/api/benefit")[1]["code"] == CODE


def test_profile_choices_do_not_touch_the_code(pickle):
    pickle("post", "/api/benefit", {"text": CODE})
    pickle("post", "/api/verify/start", {**GOOD, "save": False})
    assert pickle("get", "/api/benefit")[1]["code"] == CODE


@pytest.mark.parametrize("saved", ["{", "[]", '{"code": 3}', '{"code": "F6ZR7E5GKH"}', '{"code": "<b>"}'])
def test_broken_file_means_no_code(pickle, saved):
    (pickle.dir / "benefit.json").write_text(saved, encoding="utf-8")
    assert pickle("get", "/api/benefit")[1]["code"] == ""
    assert pickle("post", "/api/verify/start", GOOD)[0] == 200 and "benefit_code" not in pickle.calls[0][1]


def test_cannot_save_says_so_and_order_still_works(pickle):
    os.chmod(pickle.dir, 0o500)
    try:
        status, d = pickle("post", "/api/benefit", {"text": CODE})
        assert status == 500 and "저장하지 못했어요" in d["detail"] and CODE not in json.dumps(d)
        assert pickle("post", "/api/order", ORDER_BODY)[1]["ok"]
    finally:
        os.chmod(pickle.dir, 0o700)


# ---------------------------------------------------------------- 3. 요청에 싣기

def test_code_goes_into_both_verification_and_order(pickle):
    pickle("post", "/api/benefit", {"text": CODE.lower()})
    used = pickle("post", "/api/verify/start", GOOD)[1]["benefit_code"]
    assert used == CODE
    assert pickle("post", "/api/order", {**ORDER_BODY, "benefit_code": used})[1]["ok"]
    sent = dict(pickle.calls)
    assert sent["request_email_verification"] == {"email": "buyer@example.com", "benefit_code": CODE}
    assert sent["create_order"]["benefit_code"] == CODE
    assert "benefit_code" not in sent["confirm_email_verification"]  # 계약에 없는 칸


@pytest.mark.parametrize("cleared", [False, True])
def test_without_a_code_the_field_is_not_sent_at_all(pickle, cleared):
    if cleared:
        pickle("post", "/api/benefit", {"text": CODE})
        pickle("post", "/api/benefit/clear", {})
    assert pickle("post", "/api/verify/start", GOOD)[1]["benefit_code"] == ""
    assert pickle("post", "/api/order", ORDER_BODY)[1]["ok"]
    assert len(pickle.calls) == 3 and all("benefit_code" not in args for _, args in pickle.calls)


def test_order_keeps_the_code_used_for_verification_even_if_it_is_cleared_or_retried(pickle):
    """인증 메일을 받은 뒤 코드를 지우거나 바꿔도 주문의 코드는 인증 때와 같고, 같은 주문 키의 재시도도 같은 내용이다."""
    pickle("post", "/api/benefit", {"text": CODE})
    used = pickle("post", "/api/verify/start", GOOD)[1]["benefit_code"]
    pickle("post", "/api/benefit/clear", {})
    for _ in range(2):
        assert pickle("post", "/api/order", {**ORDER_BODY, "benefit_code": used})[1]["ok"]
    orders = [args for name, args in pickle.calls if name == "create_order"]
    assert len(orders) == 2 and orders[0] == orders[1] and orders[0]["benefit_code"] == CODE
    assert "benefit_code: od.sent || ''" in SCRIPT


@pytest.mark.parametrize("odd", [3, None, ["x"], {"a": 1}, "short", CODE[:-1] + "0"])
def test_odd_code_from_the_screen_is_dropped_and_order_still_works(pickle, odd):
    assert pickle("post", "/api/order", {**ORDER_BODY, "benefit_code": odd})[1]["ok"]
    assert "benefit_code" not in dict(pickle.calls)["create_order"]


def test_ten_digit_numbers_in_a_sentence_are_never_a_code():
    m = load()
    hits = [n for n in range(200000000, 200002000) if m.benefit_shape(f"{n:010d}")]
    assert hits  # 확인 글자만으로는 숫자 10자리가 통과할 수 있다
    assert all(m.read_benefit_code(f"전화번호는 {n:010d} 예요") == "" for n in hits)


def test_contract_watches_the_field(pickle):
    m = load()
    tools = json.loads((ROOT / "tests" / "fixtures" / "mcp_tools_20261222.json").read_text(encoding="utf-8"))
    assert m.check_contract(tools) == []
    for t in tools:
        t["inputSchema"]["properties"].pop("benefit_code", None)
    assert m.check_contract(tools) == ["request_email_verification: 보내는 인자 benefit_code 없어짐", "create_order: 보내는 인자 benefit_code 없어짐"]


def test_code_never_reaches_logs_or_the_agent_list(pickle, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    pickle("post", "/api/benefit", {"text": CODE})
    pickle("post", "/api/verify/start", GOOD)
    pickle("post", "/api/order", {**ORDER_BODY, "benefit_code": CODE})
    assert CODE not in json.dumps(pickle("get", "/api/last")[1])
    out = capfd.readouterr()
    assert CODE not in caplog.text + out.out + out.err
    assert "api/benefit?" not in SCRIPT  # 주소에 실으면 접속 로그에 남는다


# ---------------------------------------------------------------- 4. 인증 결과

COUPON = {"coupon_id": "0b0e5a0e-0000-4000-8000-000000000000", "percent": 20, "available_until": "2027-01-21T14:59:00Z"}


def test_issued_coupon_is_passed_without_its_id(pickle):
    pickle.answers["confirm_email_verification"] = {"buyer_token": "tok", "customer_created": True, "coupons_issued": [COUPON], "new_field": {"x": 1}}
    d = pickle("post", "/api/order", ORDER_BODY)[1]
    assert d["ok"] and d["benefit"] == {"coupons": [{"percent": 20, "available_until": "2027-01-21T14:59:00Z"}]}


def test_issued_coupon_is_still_told_when_the_order_fails(pickle):
    pickle.answers["confirm_email_verification"] = {"buyer_token": "tok", "coupons_issued": [COUPON]}
    pickle.answers["create_order"] = TimeoutError("답이 없음")
    d = pickle("post", "/api/order", ORDER_BODY)[1]
    assert d["code"] == "order_unknown" and d["benefit"]["coupons"][0]["percent"] == 20


@pytest.mark.parametrize("extra", [{}, {"coupons_issued": []}, {"coupons_issued": None}, {"coupons_issued": "x"}, {"coupons_issued": [None, 3, {}, {"percent": "20"}, {"percent": 0}, {"percent": True}]},
                                   {"promotion": {"name": "antler"}}, {"display": "x"}, {"display": {"version": 9, "rows": []}}])
def test_unknown_or_odd_results_show_nothing_and_break_nothing(pickle, extra):
    pickle.answers["confirm_email_verification"] = {"buyer_token": "tok", **extra}
    status, d = pickle("post", "/api/order", ORDER_BODY)
    assert status == 200 and d["ok"] and "benefit" not in d


def test_shop_can_add_a_promotion_line_through_display(pickle):
    pickle.answers["confirm_email_verification"] = {"buyer_token": "tok", "display": {"version": 1, "rows": [{"label": "프로모션", "value": "적용됐어요"}, {"label": "x", "value": "<b>"}]}}
    assert pickle("post", "/api/order", ORDER_BODY)[1]["benefit"] == {"display": {"version": 1, "rows": [{"label": "프로모션", "value": "적용됐어요"}]}}


UNTIL = "2027-01-21T14:59:00Z"
PROMO = {"slug": "antler", "display_name": "앤틀러", "result": "issued", "percent": 20, "available_until": UNTIL}


def verified(pickle, **more):
    pickle.answers["confirm_email_verification"] = {"buyer_token": "tok", **more}
    status, d = pickle("post", "/api/order", ORDER_BODY)
    assert status == 200 and d["ok"]  # 어떤 결과여도 주문은 막지 않는다
    return d.get("benefit")


def test_promotion_coupon_is_told_once_even_though_it_is_listed_twice(pickle):
    twin = {**COUPON, "role": "invitee_or_whatever", "available_until": "2027-01-21T23:59:00.000+09:00"}  # 같은 시각, 다른 글자
    other = {**COUPON, "percent": 5, "role": "x"}
    shown = {"name": "앤틀러", "result": "issued", "percent": 20, "available_until": UNTIL}
    assert verified(pickle, promotion=PROMO, coupons_issued=[twin]) == {"promotion": shown}
    assert verified(pickle, promotion=PROMO, coupons_issued=[other, twin]) == {"promotion": shown, "coupons": [{"percent": 5, "available_until": UNTIL}]}
    assert len(verified(pickle, promotion=PROMO, coupons_issued=[twin, twin])["coupons"]) == 1  # 진짜 두 장이면 한 장만 뺀다
    assert verified(pickle, promotion=PROMO) == {"promotion": shown}


@pytest.mark.parametrize("result", ["already_issued", "ended", "paused", "not_started", "sold_out", "code_expired"])
def test_promotion_without_a_coupon_passes_name_and_result_only(pickle, result):
    assert verified(pickle, promotion={**PROMO, "result": result, "new": {"x": 1}}, coupons_issued=[]) == {"promotion": {"name": "앤틀러", "result": result}}


@pytest.mark.parametrize("change", [{"result": "new_value"}, {"result": None}, {"result": ["issued"]}, {"result": {"a": 1}}, {"display_name": None}, {"display_name": ""},
                                    {"display_name": "가" * 41}, {"display_name": "a\nb"}, {"display_name": "a\u202eb"}, {"display_name": ["a"]}, {"display_name": "문의 a@b.co"},
                                    {"percent": None}, {"percent": "20"}, {"percent": 0}, {"percent": 100}, {"percent": True}, {"available_until": None}, {"available_until": "곧"}])
def test_odd_promotion_shows_nothing_but_the_coupon_is_still_told(pickle, change):
    assert verified(pickle, promotion={**PROMO, **change}) is None
    assert verified(pickle, promotion={**PROMO, **change}, coupons_issued=[COUPON]) == {"coupons": [{"percent": 20, "available_until": UNTIL}]}


@pytest.mark.parametrize("promotion", [None, [], "x", 3, {}, [PROMO]])
def test_promotion_of_another_shape_is_ignored(pickle, promotion):
    assert verified(pickle, promotion=promotion) is None


# ---------------------------------------------------------------- 5. 화면

def screen(body):
    """가짜 화면. calls 에 [주소, 본문], reply(주소)로 답을 정한다."""
    harness = """
    const els = {}, mk = () => ({ value: '', innerHTML: '', textContent: '', dataset: {}, addEventListener() {}, focus() {}, checked: true });
    global.document = { getElementById: (id) => els[id] || (els[id] = mk()), addEventListener() {} };
    global.localStorage = { getItem: () => '', setItem() {}, removeItem() {} };
    global.window = global; const calls = [];
    let reply = () => ({ ok: true, offers: [] });
    global.fetch = (u, o) => { calls.push([u, o && o.body ? JSON.parse(o.body) : null]); return Promise.resolve(reply(u)).then((d) => ({ json: () => d })); };
    const tick = () => new Promise((r) => setTimeout(r, 5));
    const open = () => { od = { offer: { offer_id: 'A1-001', name: '세럼', price: 1000 }, query: '', key: 'k-12345678' }; drawInfo({}); calls.length = 0; };
    """
    out = subprocess.check_output(["node", "-e", harness + SCRIPT + "\n(async () => { await tick(); " + body + "})()"], text=True)
    return json.loads(out)


def test_saved_code_is_shown_after_reload_with_a_clear_button():
    got = screen("reply = () => ({ ok: true, code: '%s' }); await fetch('api/benefit').then((r) => r.json()).then((d) => { benefit.code = d.code; drawBenefit(); }); console.log(JSON.stringify([els.benefit.innerHTML, els.o_benefit.innerHTML]))" % CODE)
    assert all(CODE in x and 'data-benefit="clear">지우기' in x and "<input" not in x for x in got)


def test_pasted_but_not_saved_text_is_saved_before_the_mail_request():
    got = screen("""open(); benefit.text = 'https://buy-cosmetic.com/promo/%s';
      reply = (u) => u === 'api/benefit' ? { ok: true, code: '%s' } : { ok: true, email: 'a@b.co', benefit_code: '%s' };
      orderAct('send', mk()); await tick(); console.log(JSON.stringify([calls.map((c) => c[0]), els.order.innerHTML]))""" % (CODE, CODE, CODE))
    assert got[0] == ["api/benefit", "api/verify/start"] and f"혜택 코드 {CODE}도 같이 보냈어요" in got[1]


@pytest.mark.parametrize("answer", ["{ ok: false, detail: '혜택 코드를 찾지 못했어요.' }", "Promise.reject(new Error('down'))"])
def test_unreadable_code_does_not_stop_the_order(answer):
    got = screen("""open(); benefit.text = '이상한 글'; reply = (u) => u === 'api/benefit' ? %s : { ok: true, email: 'a@b.co', benefit_code: '' };
      orderAct('send', mk()); await tick(); console.log(JSON.stringify([calls.map((c) => c[0]), els.order.innerHTML, benefit]))""" % answer)
    assert got[0] == ["api/benefit", "api/verify/start"] and "읽지 못해 빼고 보냈어요" in got[1] and "o_code" in got[1]
    assert got[2]["text"] == "이상한 글" and got[2]["err"] is True


def test_no_code_means_no_extra_request_and_no_line():
    got = screen("""open(); reply = () => ({ ok: true, email: 'a@b.co', benefit_code: '' });
      orderAct('send', mk()); await tick(); console.log(JSON.stringify([calls.map((c) => c[0]), els.order.innerHTML]))""")
    assert got[0] == ["api/verify/start"] and "혜택 코드" not in got[1]


def test_code_added_after_the_mail_asks_to_send_the_mail_again():
    got = screen("""open(); reply = () => ({ ok: true, email: 'a@b.co', benefit_code: '' }); orderAct('send', mk()); await tick();
      benefit.code = '%s'; drawBenefit(); const late = els.benefit.innerHTML; orderAct('back'); console.log(JSON.stringify([late, els.benefit.innerHTML]))""" % CODE)
    assert "코드 다시 받기" in got[0] and "코드 다시 받기" not in got[1]


def test_result_box_draws_only_known_values():
    draw = lambda r: screen("console.log(JSON.stringify(benefitResult(" + json.dumps(r) + ")))")
    for empty in (None, {}, "x", {"coupons": "x"}, {"coupons": [None, {"percent": "<b>"}]}, {"promotion": {"a": 1}}):
        assert draw(empty) == ""
    html = draw({"coupons": [{"percent": 20, "available_until": "2027-01-21T14:59:00Z"}, {"percent": 5, "available_until": "<b>"}]})
    assert "20% 쿠폰이 생겼어요." in html and "1월 21일" in html and "5% 쿠폰이 생겼어요.</p>" in html and "<b>까지" not in html


def test_result_stays_when_the_order_step_fails():
    got = screen("""open(); od.profile = { email: 'a@b.co' }; reply = () => ({ ok: false, code: 'network', benefit: { coupons: [{ percent: 20 }] } });
      orderAct('make', mk()); await tick(); console.log(JSON.stringify(els.order.innerHTML))""")
    assert "20% 쿠폰이 생겼어요." in got and "연결하지 못했어요" in got


def test_screen_does_not_promise_a_coupon():
    boxes = screen("const a = benefitBox('x'); benefit.code = '%s'; console.log(JSON.stringify(a + benefitBox('x')))" % CODE)
    assert "쿠폰이 있는지는 바이코스메틱이 확인해요" in boxes
    assert not any(w in boxes for w in ("쿠폰을 드려요", "쿠폰이 생겨요", "할인돼요", "받을 수 있어요"))


def test_asking_for_the_code_again_keeps_the_first_save_choice():
    page = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
    assert "od.save = document.getElementById('o_save').checked" in page
    assert ".checked : false" not in page


KEEPS = "요청한 내용을 적은 주문에는 10% 할인이 그대로 적용돼요."
NONE = "이번 인증으로는 쿠폰이 생기지 않았어요."


@pytest.mark.parametrize("result,want", [
    ("issued", ["20% 앤틀러 프로모션 쿠폰 1장이 생겼어요. 1월 21일 오후 11:59 (한국 시간)까지 한 주문에 쓸 수 있어요."]),
    ("sold_out", ["앤틀러 프로모션 쿠폰이 모두 나가 이번 인증으로는 쿠폰이 생기지 않았어요.", KEEPS]),
    ("already_issued", ["이 이메일은 이미 앤틀러 프로모션 쿠폰을 받았어요.", KEEPS]),
    ("ended", ["앤틀러 프로모션이 끝나 쿠폰이 생기지 않았어요.", KEEPS]),
    ("paused", [NONE, KEEPS]), ("not_started", [NONE, KEEPS]), ("code_expired", [NONE, KEEPS]),
    ("new_value", []), ("toString", []), (None, []), (3, []),
])
def test_promotion_lines_are_the_agreed_sentences(result, want):
    r = {"promotion": {"name": "앤틀러", "result": result, "percent": 20, "available_until": UNTIL}}
    html = screen("console.log(JSON.stringify(benefitResult(" + json.dumps(r) + ")))")
    assert html == ("" if not want else '<div class="say got"><b>이메일 인증 결과</b>' + "".join(f"<p>{x}</p>" for x in want) + "</div>")


def test_promotion_name_is_text_only():
    for result in ("issued", "sold_out", "already_issued", "ended"):
        r = {"promotion": {"name": "<img src=x onerror=alert(1)>", "result": result, "percent": 20, "available_until": UNTIL}}
        html = screen("console.log(JSON.stringify(benefitResult(" + json.dumps(r) + ")))")
        assert "<img" not in html and "&lt;img src=x onerror=alert(1)&gt;" in html


def test_screen_and_readme_name_only_the_new_address():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "/welcome/<이름>/<코드>" in readme
    assert "/onboarding" not in readme + (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
