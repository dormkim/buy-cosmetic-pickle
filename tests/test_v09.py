"""0.9 시험: 목록과 상세 · 종류 단추 · 정렬 · 더 보기 · 다시 쓰기 · 코드 없이 이어서 주문 · 요청한 내용(할인) · 기록 지우기 · 화면 크기.

브라우저 시험은 Playwright 가 있을 때만 돈다(CI 의 unit 은 flask · pytest 만 깐다). 몰은 언제나 가짜라 운영을 부르지 않는다.
"""
import importlib.util
import json
import os
import pathlib
import re
import stat
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
SCRIPT = HTML.split("<script>")[1].split("</script>")[0]
sys.path.insert(0, str(ROOT / "tests" / "e2e"))
import flow  # noqa: E402

GOOD = {**flow.BUYER}
OID, OTHER = "T100-001", "T200-001"
ORDER = {"offer_id": OID, "code": flow.CODE, "profile": GOOD, "idempotency_key": "11111111-aaaa"}


@pytest.fixture()
def pickle(tmp_path, monkeypatch):
    """실제 피클처럼 요청마다 app.py 를 새로 읽는다. 저장은 DATA_DIR 에만 남고 메모리는 이어지지 않는다."""
    monkeypatch.delenv("MINIAPP_DATA_DIR", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    os.mkdir(tmp_path / "data")
    shop = flow.Shop()

    def ask(method, path, body=None):
        m = flow.load()
        shop.error = m.McpError
        m.call_tool = ask.tool or shop
        r = getattr(m.app.test_client(), method)(path, **({"json": body} if body is not None else {}))
        ask.raw = r.get_data(as_text=True)
        return r.status_code, r.get_json()

    ask.tool, ask.shop, ask.dir = None, shop, tmp_path / "data"
    return ask


def later(monkeypatch, seconds):
    import time
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + seconds)


# ---------------------------------------------------------------- 1. 코드 없이 이어서 주문(서버 규칙 20분 안)

def test_next_order_within_20_minutes_needs_no_code(pickle):
    first = pickle("post", "/api/order", ORDER)[1]
    status, d = pickle("post", "/api/order", {**ORDER, "offer_id": OTHER, "code": "", "idempotency_key": "22222222-bbbb", "pass": first["pass"]["half"]})
    assert status == 200 and d["ok"]
    assert len(pickle.shop.sent("confirm_email_verification")) == 1
    orders = pickle.shop.sent("create_order")
    assert [o["buyer_token"] for o in orders] == ["secret-token-1"] * 2 and orders[0]["idempotency_key"] != orders[1]["idempotency_key"]


def test_token_is_never_whole_in_a_file_or_an_answer(pickle):
    d = pickle("post", "/api/order", ORDER)[1]
    half = d["pass"]["half"]
    files = {f: (pickle.dir / f).read_text(encoding="utf-8") for f in os.listdir(pickle.dir)}
    assert "pass.json" in files and stat.S_IMODE(os.stat(pickle.dir / "pass.json").st_mode) == 0o600
    for t in ("secret-token", b"secret-token".hex()):
        assert t not in pickle.raw and all(t not in v for v in files.values())
    assert half not in "".join(files.values()) and GOOD["email"] not in files["pass.json"]


def test_halves_change_with_every_verification(pickle):
    a = pickle("post", "/api/order", ORDER)[1]["pass"]["half"]
    b = pickle("post", "/api/order", {**ORDER, "idempotency_key": "33333333-cccc"})[1]["pass"]["half"]
    assert a != b
    status, d = pickle("post", "/api/order", {**ORDER, "code": "", "idempotency_key": "44444444-dddd", "pass": a})  # 옛 조각은 못 쓴다
    assert status == 400 and d["code"] == "code_required"


@pytest.mark.parametrize("change", [{"pass": None}, {"pass": ""}, {"pass": "zz"}, {"pass": "00" * 60}, {"pass": 3}, {"pass": ["x"]},
                                    {"profile": {**GOOD, "email": "other@example.com"}}])
def test_wrong_half_or_other_email_asks_for_a_code(pickle, change):
    half = pickle("post", "/api/order", ORDER)[1]["pass"]["half"]
    status, d = pickle("post", "/api/order", {**ORDER, "code": "", "idempotency_key": "22222222-bbbb", "pass": half, **change})
    assert status == 400 and d["code"] == "code_required" and len(pickle.shop.sent("create_order")) == 1


def test_after_19_minutes_a_code_is_needed_again(pickle, monkeypatch):
    first = pickle("post", "/api/order", ORDER)[1]
    assert first["pass"]["seconds"] == 19 * 60  # 서버는 20분. 1분 먼저 끝낸다
    later(monkeypatch, 19 * 60 + 5)
    assert pickle("post", "/api/order", {**ORDER, "code": "", "idempotency_key": "22222222-bbbb", "pass": first["pass"]["half"]})[1]["code"] == "code_required"


def test_shop_refusing_the_token_ends_it(pickle):
    first = pickle("post", "/api/order", ORDER)[1]

    def refuse(name, args):
        raise pickle.shop.error("email_verification_required", "x", {})

    pickle.tool = refuse
    status, d = pickle("post", "/api/order", {**ORDER, "code": "", "pass": first["pass"]["half"]})
    assert status == 422 and d["code"] == "email_verification_required" and "pass" not in d
    assert not (pickle.dir / "pass.json").exists()


def test_order_that_failed_after_the_code_can_be_retried_without_a_new_code(pickle):
    """맞은 코드는 닫힌다. 0.8 은 인증 뒤 주문서만 실패하면 같은 코드를 또 넣게 해서 막혔다."""
    def flaky(name, args):
        if name == "create_order" and not pickle.shop.sent("create_order"):
            pickle.shop.calls.append((name, args))
            raise TimeoutError("답이 없음")
        return pickle.shop(name, args)

    pickle.tool = flaky
    d = pickle("post", "/api/order", ORDER)[1]
    assert d["code"] == "order_unknown" and d["pass"]["half"]
    assert pickle("post", "/api/order", {**ORDER, "code": "", "pass": d["pass"]["half"]})[1]["ok"]
    a, b = pickle.shop.sent("create_order")
    assert a == b  # 같은 키 · 같은 내용이면 몰은 이미 만든 주문을 돌려준다


# ---------------------------------------------------------------- 2. 요청한 내용: 화면에 보인 할인가대로 주문된다

def test_request_line_goes_as_written_and_blank_means_no_discount(pickle):
    d = pickle("post", "/api/order", {**ORDER, "request": "  첫 목록에서\n이 상품을 골랐어요. "})[1]
    assert pickle.shop.sent("create_order")[0]["q_request"] == "첫 목록에서 이 상품을 골랐어요." and d["order"]["total"] == 27000
    d = pickle("post", "/api/order", {**ORDER, "request": "  ", "query": "세럼", "idempotency_key": "22222222-bbbb"})[1]
    assert "q_request" not in pickle.shop.sent("create_order")[1] and d["order"]["total"] == 30000
    pickle("post", "/api/order", {**ORDER, "request": "가" * 900, "idempotency_key": "33333333-cccc"})
    assert len(pickle.shop.sent("create_order")[2]["q_request"]) == 500


# ---------------------------------------------------------------- 3. 다시 쓰기

def test_again_lists_orders_first_then_views_without_prices_or_links(pickle):
    pickle("get", "/api/search")
    for oid in (OTHER, "T400-001", OID):
        pickle("post", "/api/pick", {"offer_id": oid})
    pickle("post", "/api/order", ORDER)
    items = pickle("get", "/api/again")[1]["items"]
    assert [(i["offer_id"], i["ordered"]) for i in items] == [(OID, True), ("T400-001", False), (OTHER, False)]
    assert items[0]["name"] == "수분 세럼 50ml 기획 · 60ml" and items[0]["pay_until"]
    assert "price" not in pickle.raw and "buy-cosmetic.com" not in pickle.raw


def test_looking_around_does_not_push_out_the_order_link(pickle):
    """0.8 은 최근 5개를 한 줄로 세어, 주문 뒤 같은 상품을 다시 보거나 여러 개 구경하면 결제 링크가 사라졌다."""
    pickle("post", "/api/order", ORDER)
    for i in range(8):
        pickle("post", "/api/pick", {"offer_id": f"V{i}-001"})
    pickle("post", "/api/pick", {"offer_id": OID})
    picks = pickle("get", "/api/last")[1]["picks"]
    assert [p["offer_id"] for p in picks if p.get("kind") != "payment"] == [OID, "V7-001", "V6-001", "V5-001", "V4-001"]
    assert [p["link"].split("?")[0] for p in picks if p.get("kind") == "payment"] == ["https://buy-cosmetic.com/pay/00000000-0000-4000-8000-000000000001"]


@pytest.mark.parametrize("saved", ["{", "{}", "[3, null, \"x\"]", '[{"offer_id": "../x"}, {"offer_id": 3, "name": {"a": 1}}, {}]'])
def test_broken_history_does_not_break_the_app(pickle, saved):
    (pickle.dir / "picks.json").write_text(saved, encoding="utf-8")
    status, d = pickle("get", "/api/again")
    assert status == 200 and all(re.fullmatch(r"[A-Za-z0-9-]+", i["offer_id"]) and isinstance(i["name"], str) for i in d["items"])
    assert pickle("post", "/api/pick", {"offer_id": OID})[0] == 200 and pickle("get", "/api/last")[1]["picks"][0]["offer_id"] == OID


# ---------------------------------------------------------------- 4. 기록 지우기

def test_clear_removes_everything_at_once_without_calling_the_shop(pickle):
    pickle("get", "/api/search")
    pickle("post", "/api/pick", {"offer_id": OTHER})
    pickle("post", "/api/benefit", {"text": "F6ZR7E5GKG"})
    pickle("post", "/api/verify/start", {**GOOD, "save": True})
    half = pickle("post", "/api/order", ORDER)[1]["pass"]["half"]
    assert sorted(os.listdir(pickle.dir)) == ["benefit.json", "names.json", "pass.json", "picks.json", "profile.json"]
    n = len(pickle.shop.calls)
    for _ in range(2):  # 지울 것이 없어도 괜찮다
        assert pickle("post", "/api/clear", {}) == (200, {"ok": True})
    assert os.listdir(pickle.dir) == [] and len(pickle.shop.calls) == n
    assert pickle("get", "/api/profile")[1]["profile"] == {} and pickle("get", "/api/again")[1]["items"] == []
    assert pickle("post", "/api/order", {**ORDER, "code": "", "pass": half})[1]["code"] == "code_required"  # 인증도 같이 끝난다


def test_clear_says_what_is_left(pickle):
    pickle("post", "/api/profile", GOOD)
    os.chmod(pickle.dir, 0o500)
    try:
        status, d = pickle("post", "/api/clear", {})
    finally:
        os.chmod(pickle.dir, 0o700)
    assert status == 500 and "받는 분 정보" in d["detail"] and GOOD["name"] not in d["detail"]


# ---------------------------------------------------------------- 5. 더 보기 · 종류 단추

def test_page_is_passed_only_when_it_makes_sense(pickle):
    pickle.tool = lambda n, a: pickle.shop.calls.append((n, a)) or {"offers": [], "has_next": True}
    for q, want in (("", {}), ("&page=1", {}), ("&page=2", {"page": 2}), ("&page=0", {}), ("&page=-3", {}), ("&page=x", {}), ("&page=999", {})):
        assert pickle("get", "/api/search?q=" + q)[1]["has_next"] is True
        assert pickle.shop.calls[-1] == ("search_offers", want)
    pickle.tool = lambda n, a: {"offers": []}
    assert pickle("get", "/api/search")[1]["has_next"] is False


def test_category_buttons_match_the_script():
    words = re.findall(r'id="c(\d+)" data-cat="([^"]*)"', HTML)
    listed = json.loads(re.search(r"var CATS = (\[.*?\]);", SCRIPT).group(1).replace("'", '"'))
    assert [w for _, w in words] == listed and [int(i) for i, _ in words] == list(range(len(listed)))
    assert {"세럼", "크림", "토너", "선크림"} <= {w for _, w in words}


# ---------------------------------------------------------------- 6. 화면 규칙

def js(body, items=()):
    harness = """const els = {}, mk = () => ({ value: '', innerHTML: '', textContent: '', dataset: {}, addEventListener() {}, focus() {}, checked: true });
    global.document = { getElementById: (id) => els[id] || (els[id] = mk()), addEventListener() {} };
    global.window = global; const calls = []; let reply = () => ({ ok: true, offers: [] });
    global.fetch = (u, o) => { calls.push([u, o && o.body ? JSON.parse(o.body) : null]); return Promise.resolve(reply(u)).then((d) => ({ json: () => d })); };
    const tick = () => new Promise((r) => setTimeout(r, 5)); const ITEMS = """ + json.dumps(list(items)) + ";\n"
    return json.loads(subprocess.check_output(["node", "-e", harness + SCRIPT + "\n(async () => { await tick(); " + body + " })()"], text=True))


def item(oid, price, **more):
    return {"offer_id": oid, "name": oid, "available": True, "price": price, "discount_price": price * 9 // 10, **more}


def test_no_outside_scripts_styles_or_images_and_no_forbidden_words():
    assert not re.search(r"<(?:script|link|img|iframe)[^>]+(?:src|href)=", HTML.split("<script>")[0])
    for w in ("역대 최저", "최저가", "prompt:오", "Buy Cosmetic"):
        assert w not in re.sub(r"//.*", "", HTML)


def test_sort_is_inside_the_received_list_and_keeps_ties_in_shop_order():
    items = [item("A", 300), item("B", 100, available=False), item("C", 100), item("D", 200), item("E", 100)]
    got = js("mallOrder = ITEMS; const ids = () => sorted().map((o) => o.offer_id).join(''); const a = ids(); sortBy = 'price'; const b = ids(); sortBy = 'shop'; console.log(JSON.stringify([a, b, ids(), calls.filter((c) => c[0].startsWith('api/search?')).length]))", items)
    assert got == ["ABCDE", "CEDAB", "ABCDE", 1]


def test_unit_price_sort_shows_only_when_the_shop_gives_comparable_values():
    unit = lambda per, v: {"unit_price": {"per": per, "discounted_minor": v}}
    hidden = lambda items: js("mallOrder = ITEMS; drawTools(); console.log(JSON.stringify(els.sort_unit.hidden))", items)
    assert hidden([item("A", 1), item("B", 2)]) is True and hidden([item("A", 1, **unit("10ml", 5)), item("B", 2)]) is True
    assert hidden([item("A", 1, **unit("10ml", 5)), item("B", 2, **unit("1매", 9))]) is True
    assert hidden([item("A", 1, **unit("10ml", 5)), item("B", 2, **unit("10ml", 9))]) is False
    assert "10ml당 5원" in js("render(ITEMS); console.log(JSON.stringify(els.list.innerHTML.split('</button>')[0]))", [item("A", 1, **unit("10ml", 5))])


def test_options_are_other_offers_of_the_same_product_in_the_list_only():
    items = [item("A1-001", 300, name="60ml"), item("A1-c1", 100, name="30ml<b>"), item("A1-c2", 100, available=False), item("A10-001", 200), item("noid", 5)]
    got = js("render(ITEMS); console.log(JSON.stringify(ITEMS.map((o, i) => options(o, i))))", items)
    assert 'aria-current="true"><span>60ml</span>' in got[0] and got[0].count("data-open") == 1 and "30ml&lt;b&gt;" in got[0]
    assert got[3] == "" and got[4] == ""


def test_price_and_hint_follow_the_request_box():
    got = js("""od = { offer: ITEMS[0], request: '골랐어요', profile: {}, key: 'k' }; const a = [priceNow(), hint()]; od.request = ' '; const b = [priceNow(), hint()];
      console.log(JSON.stringify([a, b]))""", [item("A", 10000)])
    assert got[0] == [9000, "적은 내용은 주문과 함께 바이코스메틱에 보내요. 비우면 할인 없이 10,000원이에요."]
    assert got[1][0] == 10000 and got[1][1].startswith("비어 있어서 할인 없이 10,000원으로 주문해요.")


def test_request_line_says_only_what_the_user_did():
    got = js("""again = [{ ordered: true }, { ordered: false }]; const out = [requestLine('a0'), requestLine('a1')]; listQ = '세럼'; out.push(requestLine(3)); listQ = ''; out.push(requestLine(3));
      console.log(JSON.stringify(out))""")
    assert got == ["피클 미니앱에서 지난번에 주문서를 만든 상품을 다시 골랐어요.", "피클 미니앱에서 지난번에 본 상품을 다시 골랐어요.",
                   "피클 미니앱에서 '세럼' 검색으로 이 상품을 골랐어요.", "피클 미니앱 첫 목록에서 이 상품을 골랐어요."]


@pytest.mark.parametrize("change,ok", [("", True), ("pass.until = Date.now() - 1", False), ("od.profile.email = 'x@b.co'", False),
                                       ("benefit.code = 'F6ZR7E5GKG'", False), ("benefit.text = '코드'", False), ("pass = null", False)])
def test_code_is_skipped_only_for_the_same_email_and_benefit_code_in_time(change, ok):
    """인증 뒤에 넣은 혜택 코드는 그 인증에 실리지 않았으니, 다시 인증해야 쿠폰이 붙을 수 있다."""
    assert js("""od = { offer: ITEMS[0], profile: { email: 'A@b.co' }, step: 'confirm' }; pass = { half: 'x', until: Date.now() + 60000, email: 'a@b.co', sent: '' };
      %s; drawGo(); console.log(JSON.stringify([passOk(), els.o_go.textContent]))""" % change, [item("A", 1)]) == [ok, "주문서 만들기" if ok else "인증 코드 받기"]


def test_saved_product_shows_no_price_until_the_shop_answers():
    got = js("""reply = (u) => u === 'api/again' ? { ok: true, items: [{ offer_id: 'A1-001', name: '<i>세럼', ordered: true, pay_until: null }] } : new Promise(() => {});
      loadAgain(); await tick(); const a = els.again.innerHTML; again[0].failed = true; drawAgain(); console.log(JSON.stringify([a, els.again.innerHTML]))""")
    assert "지금 가격을 받고 있어요" in got[0] and "&lt;i&gt;세럼" in got[0] and "다시 주문하기" not in got[0] and not re.search(r"\d원", got[0])
    assert "지금 가격을 받지 못했어요" in got[1]


# ---------------------------------------------------------------- 7. 브라우저: 전체 흐름 · 뒤로 가기 · 크기

@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def visit(browser, tmp_path):
    shop, errors, data = flow.Shop(), [], tmp_path / "pickle"
    os.mkdir(data)
    with flow.serve(shop, data) as url:
        go = lambda **k: flow.new_page(browser, url, errors=errors, **k)
        go.shop, go.dir, go.url = shop, data, url
        yield go
        for ctx in browser.contexts:
            ctx.close()
    assert errors == []


def test_whole_flow_then_reopen_and_order_again(visit):
    page = visit()
    flow.first_order(page)
    assert "27,000원" in page.locator("#order .done").inner_text()
    flow.expire_payment(visit.dir)
    visit.shop.offers[0] = flow.offer("T100-001", "수분 세럼 50ml 기획 · 60ml", 40000)  # 그 사이 값이 올랐다

    page = visit()  # 다시 열기: localStorage 도 비어 있다
    card = page.locator(".acard").first
    card.get_by_role("button", name="다시 주문하기").wait_for()
    assert "36,000원" in card.inner_text() and "27,000원" not in card.inner_text()
    card.get_by_role("button", name="다시 주문하기").click()
    page.locator("#o_go").wait_for()
    text = page.locator("#order").inner_text()
    assert flow.BUYER["name"] in text and flow.BUYER["address1"] in text and "36,000원" in text
    page.locator("#o_go").click()
    page.locator("#o_code").fill("00000000")  # 틀린 코드
    page.get_by_text("코드가 맞지 않아요").wait_for()
    page.locator("#o_code").fill(flow.CODE)
    page.locator("#order .done").wait_for()
    assert "36,000원" in page.locator("#order .done").inner_text() and len(visit.shop.sent("create_order")) == 2

    page.locator("#order .back").click()  # 20분 안에 다른 상품: 메일 코드 없이
    mails = len(visit.shop.sent("request_email_verification"))
    page.locator("#list .item").nth(2).click()
    page.locator(".detail:visible .buy").click()
    page.get_by_role("button", name="주문서 만들기").click()
    page.locator("#order .done").wait_for()
    assert len(visit.shop.sent("request_email_verification")) == mails == 2 and len(visit.shop.sent("create_order")) == 3


def test_second_order_takes_two_presses_and_one_code(visit):
    flow.first_order(visit())
    flow.expire_payment(visit.dir)
    page = visit()
    page.get_by_role("button", name="다시 주문하기").click()
    page.locator("#o_go").click()
    page.locator("#o_code").fill(flow.CODE)
    page.locator("#order .done").wait_for()
    assert flow.counts(page) == {"press": 2, "type": 1}


def test_saved_benefit_code_goes_with_the_second_order(visit):
    page = visit()
    page.locator("#benefit summary").click()
    page.locator("#benefit_top").fill("F6ZR7E5GKG")
    flow.first_order(page)
    flow.expire_payment(visit.dir)
    page = visit()
    page.get_by_role("button", name="다시 주문하기").click()
    page.locator("#o_benefit b", has_text="F6ZR7E5GKG").wait_for()
    page.locator("#o_go").click()
    page.locator("#o_code").fill(flow.CODE)
    page.locator("#order .done").wait_for()
    assert [a.get("benefit_code") for a in visit.shop.sent("request_email_verification") + visit.shop.sent("create_order")] == ["F6ZR7E5GKG"] * 4


@pytest.mark.parametrize("result,line", [("issued", "20% 앤틀러 프로모션 쿠폰 1장이 생겼어요."), ("sold_out", "앤틀러 프로모션 쿠폰이 모두 나가"), ("brand_new", "")])
def test_promotion_address_to_result_line(visit, result, line):
    """받은 /welcome 주소를 붙여 넣고 주문까지: 결과 한 줄은 한 번만 보이고, 어떤 결과여도 주문서는 만들어진다."""
    until = {"percent": 20, "available_until": "2027-01-21T14:59:00Z"}
    visit.shop.verified = {"promotion": {"slug": "antler", "display_name": "앤틀러", "result": result, **(until if result == "issued" else {})},
                           "coupons_issued": [{**until, "role": "x"}] if result == "issued" else []}
    page = visit()
    page.locator("#benefit summary").click()
    page.locator("#benefit_top").fill("https://buy-cosmetic.com/welcome/antler/F6ZR7E5GKG/ 에서 골라 줘")
    flow.first_order(page)
    assert visit.shop.sent("create_order")[0]["benefit_code"] == "F6ZR7E5GKG"
    text = page.locator("#order .done").inner_text()
    assert ("이메일 인증 결과" in text) == bool(line) and line in text and text.count("쿠폰") == (0 if not line else 1 if result == "issued" else 2)


def test_back_closes_one_layer_at_a_time_with_button_device_and_escape(visit):
    page = visit()
    detail, order = page.locator(".detail:visible"), page.locator("#order")
    for go_back in (lambda: page.go_back(), lambda: page.keyboard.press("Escape"),
                    lambda: page.locator(".back:visible").last.click()):
        page.locator("#list .item").first.click()
        detail.wait_for()
        detail.locator(".buy").click()
        order.wait_for()
        go_back()
        order.wait_for(state="hidden")
        assert detail.count() == 1
        go_back()
        page.wait_for_function("document.querySelectorAll('.sheet:not([hidden])').length === 0")
        page.wait_for_function("history.state === null")
        assert page.evaluate("document.activeElement.dataset.open") == "0"  # 누르던 줄로 초점이 돌아온다


def test_back_button_works_even_when_history_is_blocked(visit):
    page = visit()
    page.evaluate("() => { history.pushState = () => { throw new Error('막힘'); }; }")
    page.locator("#list .item").first.click()
    page.locator(".detail:visible .back").click()
    assert page.locator(".detail:visible").count() == 0 and page.locator("#list .item").first.is_visible()


def test_leaving_for_the_mail_code_and_coming_back_keeps_the_place(visit):
    page = visit()
    page.locator("#list .item").first.click()
    page.locator(".detail:visible .buy").click()
    for k, v in flow.BUYER.items():
        page.locator(f"#o_{k}").fill(v)
    page.get_by_role("button", name="인증 코드 받기").click()
    page.locator("#o_code").wait_for()
    page.locator("#order .back").click()
    page.locator(".detail:visible .buy").click()
    page.locator("#o_code").fill(flow.CODE)
    page.locator("#order .done").wait_for()
    assert len(visit.shop.sent("request_email_verification")) == 1


def test_wipe_button_asks_once_more_then_clears_screen_and_files(visit):
    flow.first_order(visit())
    page = visit()
    page.locator(".acard").first.wait_for()
    page.locator("[data-wipe=ask]").click()
    page.locator("[data-wipe=no]").click()
    assert "profile.json" in os.listdir(visit.dir)
    page.locator("[data-wipe=ask]").click()
    page.locator("[data-wipe=yes]").click()
    page.get_by_text("모두 지웠어요.").wait_for()
    assert os.listdir(visit.dir) == [] and page.locator(".acard").count() == 0
    page = visit()
    page.wait_for_load_state("networkidle")
    assert page.locator(".acard").count() == 0


def test_category_and_sort_buttons(visit):
    page = visit()
    page.locator("#c2").click()  # 크림
    page.get_by_text("'크림' 검색 결과").wait_for()
    names = page.locator("#list .item .name").all_inner_texts()
    assert names and all("크림" in n for n in names) and "<b>진정</b> 크림 80ml" in names  # 이름은 글자로만
    assert page.locator("#c2").get_attribute("aria-pressed") == "true" and page.locator("#c0").get_attribute("aria-pressed") == "false"
    page.locator("#sort_price").click()
    prices = [int(re.sub(r"\D", "", t)) for t in page.locator("#list .item .sale").all_inner_texts()]
    assert prices == sorted(prices) and len(prices) > 1 and page.locator("#sort_price").get_attribute("aria-pressed") == "true"


@pytest.mark.parametrize("width", [320, 375, 390, 768])
@pytest.mark.parametrize("times", [1, 1.25])
def test_every_screen_fits_with_even_and_big_enough_buttons(visit, width, times):
    """모든 화면에서: 가로 넘침 0 · 같은 묶음 단추의 폭과 높이가 같음 · 누르는 것 44px 이상 · 고정 단추가 창 안에 있음."""
    seen, bad = [], {}
    visit.shop.verified = {"promotion": {"slug": "x", "display_name": "가나다라마바사아자차" * 4, "result": "issued", "percent": 20, "available_until": "2027-01-21T14:59:00Z"},
                           "coupons_issued": [{"percent": 20, "available_until": "2027-01-21T14:59:00Z", "role": "x"}]}  # 가장 긴 이름

    def open_app():
        page = visit(width=width, height=599)
        if times != 1:
            flow.bigger_text(page, times)
            assert page.evaluate("getComputedStyle(document.querySelector('h1')).fontSize") == "27.5px"
        return page

    def look(name, page):
        seen.append(name)
        got = flow.measure(page)
        if got:
            bad[name] = got

    flow.every_screen(open_app, visit.shop, visit.dir, look)
    assert bad == {} and len(seen) == 20


def test_measure_notices_broken_layouts(visit):
    """검사가 정말 잡는지: 일부러 망가뜨리면 항목마다 걸린다."""
    page = visit(width=375, height=599)
    assert flow.measure(page) == {}
    page.evaluate("() => { document.getElementById('c3').style.width = '120px'; document.getElementById('b').style.minHeight = '30px'; document.getElementById('b').style.height = '30px'; document.getElementById('note').style.width = '500px'; }")
    assert set(flow.measure(page)) == {"small", "wide", "uneven"}
    page.locator("#list .item").nth(0).click()
    flow.ready(page)  # 새 가격을 받아 다시 그린 뒤에 망가뜨린다
    page.evaluate("() => { document.querySelector('.detail:not([hidden]) .linkbox').innerHTML = '<a class=btn style=width:167px href=x>보기</a>'; document.querySelector('.detail:not([hidden]) .foot').style.bottom = '-60px'; }")
    assert set(flow.measure(page)) >= {"uneven", "out"}


def test_every_font_size_is_a_token():
    css = HTML.split("<style>")[1].split("</style>")[0]
    assert re.findall(r"font(?:-size)?:[^;}]*\d+px", css) == []  # 글자 크게 보기 시험이 빠뜨리는 글자가 없게


def test_price_is_visible_in_detail_without_scrolling(visit):
    page = visit(width=375, height=599)
    for i in (0, 5):
        page.locator("#list .item").nth(i).click()
        flow.ready(page)
        price, foot = (page.locator(".detail:visible " + q).bounding_box() for q in (".price", ".foot"))
        assert price["y"] + price["height"] <= foot["y"]
        page.locator(".detail:visible .back").click()


def test_words_do_not_break_in_the_middle(visit):
    page = visit(width=375)
    page.locator("#list .item").nth(5).click()
    lines = page.evaluate("""() => { const t = document.querySelector('.detail:not([hidden]) .name').firstChild, out = []; let top = null, line = '';
      for (let i = 0; i < t.length; i++) { const r = document.createRange(); r.setStart(t, i); r.setEnd(t, i + 1); const y = r.getBoundingClientRect().top;
        if (top !== null && y > top + 5) { out.push(line); line = ''; } top = Math.max(top ?? y, y); line += t.data[i]; } return out.concat(line); }""")
    words = flow.OFFERS[5]["name"].split(" ")
    assert len(lines) > 1 and all(w in words for line in lines for w in line.split()), lines


def test_first_screen_shows_at_least_two_products(visit):
    """피클 창 375x699 에서 위쪽 단추 줄 100 을 뺀 높이."""
    whole = "() => [...document.querySelectorAll('.item')].filter((e) => { const r = e.getBoundingClientRect(); return r.width && r.left < 375 && r.bottom <= 599; }).length"
    visit.shop.has_next = True  # 운영과 같게: 한 쪽 20개, 이름은 두 줄, 다음 쪽 있음
    long = "수분 히알루론산 세럼 100ml 어워즈 더블기획 (+크림10ml +패드2매 +파우치)"
    visit.shop.offers = [flow.offer(f"L{i}-001", long, 28410) for i in range(20)]
    page = visit(width=375, height=599)
    assert page.evaluate(whole) >= 2
    assert page.locator("h1").inner_text() == "바이코스메틱" and "바이코스메틱" not in page.locator(".trust summary").inner_text()
    flow.first_order(page)
    page = visit(width=375, height=599)
    page.locator(".acard .price").first.wait_for()
    assert page.evaluate(whole) >= 2
    flow.expire_payment(visit.dir)
    page = visit(width=375, height=599)
    page.locator(".acard .buy").wait_for()
    assert page.evaluate(whole) >= 2


def test_trust_facts_are_all_there_when_opened(visit):
    page = visit(width=375, height=599)
    box = page.locator(".trust ul")
    assert not box.is_visible()
    page.locator(".trust summary").click()
    text = box.inner_text()
    for fact in ("카드 정보를 받지 않아요", "내 피클 컴퓨터의 나만 읽는 파일에만 저장", "buy-cosmetic.com에만 연결해요", "주문서까지만 만들어요", "GitHub에 공개"):
        assert fact in text


def test_inside_the_real_pickle_frame_nothing_hides_under_the_top_bar(visit, browser):
    """실제 피클 틀(위 100, 샌드박스라 localStorage 를 쓸 수 없음)에서 끝까지 되고, 고정 단추가 위쪽 줄에 덮이지 않는다."""
    ctx = browser.new_context(viewport={"width": 375, "height": 699}, has_touch=True, is_mobile=True)
    seen = []

    def open_app():
        page = ctx.new_page()
        page.goto(visit.url + "pickle")
        frame = page.frame(name="app")
        frame.locator("#list li").first.wait_for()
        assert frame.evaluate("() => { try { localStorage.length; return true; } catch (e) { return false; } }") is False
        open_app.page = page
        return frame

    def look(name, frame):
        seen.append(name)
        assert flow.measure(frame) == {}, name
        for b in frame.locator(".sheet:not([hidden]) .back, .sheet:not([hidden]) .foot button").all():
            r = b.bounding_box()  # 바깥 창 기준 자리
            assert r["y"] >= 100 and r["y"] + r["height"] <= 699, (name, r)
            top = open_app.page.evaluate("([x, y]) => document.elementFromPoint(x, y).tagName", [r["x"] + 5, r["y"] + 5])
            assert top == "IFRAME", name

    flow.every_screen(open_app, visit.shop, visit.dir, look)
    assert len(seen) == 20


CONTRAST = """() => { const lum = (c) => { const v = c.map((x) => { x /= 255; return x <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]; };
  const rgb = (s) => (s.match(/[\\d.]+/g) || []).map(Number); const bad = []; let n = 0;
  for (const e of document.querySelectorAll('body *')) { if (!e.checkVisibility() || ![...e.childNodes].some((c) => c.nodeType === 3 && c.data.trim())) continue;
    let b = e, bg; do { bg = rgb(getComputedStyle(b).backgroundColor); b = b.parentElement; } while (b && bg[3] === 0);
    if (bg[3] === 0) bg = [255, 255, 255];
    const f = lum(rgb(getComputedStyle(e).color).slice(0, 3)), g = lum(bg.slice(0, 3)), r = (Math.max(f, g) + .05) / (Math.min(f, g) + .05); n++;
    if (r < 4.5 && !e.disabled) bad.push([e.className || e.tagName, e.textContent.slice(0, 20), r.toFixed(2)]); } return { n, bad }; }"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_drawn_text_contrast(visit, scheme):
    page = visit(scheme=scheme)

    def check(name):
        got = page.evaluate(CONTRAST)
        assert got["n"] > 5 and got["bad"] == [], (name, got["bad"])

    flow.first_order(page, check)
    page = visit(scheme=scheme)
    page.locator(".acard .price").first.wait_for()
    check("다시 열기")


def test_before_trust_the_screen_says_what_to_press():
    """신뢰하기 전에는 백엔드가 인터넷을 못 써서 요청 자체가 실패한다(12/22 실제 피클에서 봄)."""
    page = (pathlib.Path(__file__).resolve().parents[1] / "mini-app" / "index.html").read_text(encoding="utf-8")
    assert "이 미니앱 신뢰하기" in page.split("<script>")[1] and "인터넷이 막힌 환경" not in page
