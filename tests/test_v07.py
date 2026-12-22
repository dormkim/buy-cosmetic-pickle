"""0.7 시험: 정한 칸만 넘기기(허용 목록) · display 묶음 · 값 검사 · 판매처는 글자만 · 값 없으면 숨김 · 문구 기본값 · 진짜 <a href> 링크 · 결제 링크 만료 안내 · 정보만 저장 · 대비."""
import importlib.util
import json
import os
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / "mini-app" / "app.py"
HTML = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
SCRIPT = HTML.split("<script>")[1].split("</script>")[0]
GOOD = {"name": "김바이", "phone": "010-1234-5678", "email": "buyer@example.com",
        "postal_code": "", "address1": "서울시 어딘가 1", "address2": ""}
BASE = {"offer_id": "A1-001", "name": "수분 세럼", "brand": "토리든", "available": True, "prices": {"list": 20000},
        "discount": {"tiers": [{"tier": "standard", "percent": 10, "unit_price_minor": 18000}]}}


@pytest.fixture()
def mod(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("bc_app_v07", APP)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "PROFILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr(m, "PICKS", str(tmp_path / "picks.json"))
    m.calls = []

    def fake(name, args):
        m.calls.append(name)
        raise AssertionError(f"MCP 를 부르면 안 됨: {name}")

    monkeypatch.setattr(m, "call_tool", fake)
    return m


HARNESS = """const els = {};
const mk = () => ({addEventListener() {}, dataset: {}, style: {}, focus() {}});
global.document = {getElementById: (id) => (els[id] = els[id] || mk()), addEventListener() {}};
global.window = global;
"""


def js(tail):
    return subprocess.check_output(["node", "-e", HARNESS + SCRIPT + "\n" + tail], text=True)


def card(item):
    return js("render([" + json.dumps(item) + "]); console.log(els.list.innerHTML)")


# ---------------------------------------------------------------- 1. 허용 목록: 정한 칸만 넘긴다

# slim 이 넘길 수 있는 칸 이름 전부(어느 깊이든). 이 밖의 이름은 하나도 나오면 안 된다.
ALLOWED_KEYS = {"offer_id", "name", "brand", "image", "available", "price", "discount_percent", "discount_price",
                "checked_at", "link", "ranks", "oliveyoung", "coupang", "rating", "score", "count", "volume", "total",
                "unit", "unit_price", "per", "discounted_minor", "source_prices", "source", "price_minor",
                "display", "version", "rows", "label", "value", "emphasis"}
BYPASS_NAMES = ["phonenumber", "accesstoken", "sessionid", "userid", "contact", "shipping", "card_number",
                "bank_account", "pw", "bearer", "nonce", "guid", "callback_url", "signed_url"]
SECRET = "LEAKME-0f3a"  # 우회 이름 칸에 넣는 값. 응답 어디에도 나오면 안 된다


def variants(name):
    """구분자 유무 · 대소문자를 바꾼 이름들(phone_number · phone-number · phoneNumber · PHONENUMBER …)."""
    parts = name.split("_")
    out = {name, name.upper(), name.title(), "".join(parts), "-".join(parts), "_" + name,
           parts[0] + "".join(p.title() for p in parts[1:]), "".join(p.title() for p in parts)}
    if name == "phonenumber":
        out |= {"phone_number", "phone-number", "phoneNumber", "PhoneNumber"}
    if name == "accesstoken":
        out |= {"access_token", "accessToken", "ACCESS-TOKEN"}
    if name == "sessionid":
        out |= {"session_id", "sessionId"}
    if name == "userid":
        out |= {"user_id", "userId", "USER-ID"}
    return out


def leaky():
    """우회 이름을 맨 위 · 허용 칸 안 · 목록 줄 안 · display 안 · 정하지 않은 묶음(reviews[]) 안에 모두 심은 몰 응답."""
    bad = {v: SECRET for n in BYPASS_NAMES for v in variants(n)}
    return {**BASE, **bad,
            "image": {"url": "https://buy-cosmetic.com/img/a.jpg", **bad},
            "prices": {"list": 20000, **bad},
            "discount": {"tiers": [{"tier": "standard", "percent": 10, "unit_price_minor": 18000, **bad}], **bad},
            "ranks": {"oliveyoung": 2, "coupang": 3, **bad}, "rating": {"score": 4.7, "count": 120, **bad},
            "volume": {"total": 50, "unit": "ml", **bad}, "unit_price": {"per": "10ml", "discounted_minor": 3600, **bad},
            "source_prices": [{"source": "oliveyoung", "price_minor": 21000, "url": "https://www.oliveyoung.co.kr/x", **bad}],
            "reviews": [{"text": "좋아요", "contact": "010-1234-5678", **bad}], "seller": {"name": "올영", **bad},
            "display": {"version": 1, "rows": [{"label": "30일 최저", "value": "17,000원", **bad}], **bad}}


def all_keys(v):
    if isinstance(v, dict):
        return set(v) | set().union(*(all_keys(x) for x in v.values()))
    if isinstance(v, list):
        return set().union(*(all_keys(x) for x in v)) if v else set()
    return set()


def test_slim_passes_only_allowlisted_keys_whatever_the_name(mod):
    src = leaky()
    item = mod.slim(src)
    assert all_keys(item) <= ALLOWED_KEYS, all_keys(item) - ALLOWED_KEYS
    text = json.dumps(item, ensure_ascii=False)
    assert SECRET not in text and "010-1234-5678" not in text and "oliveyoung.co.kr" not in text
    for n in BYPASS_NAMES:
        for v in variants(n):
            assert v not in all_keys(item), v
    # 허용한 값은 그대로 온다
    assert item["ranks"] == {"oliveyoung": 2, "coupang": 3} and item["rating"] == {"score": 4.7, "count": 120}
    assert item["volume"] == {"total": 50, "unit": "ml"} and item["unit_price"] == {"per": "10ml", "discounted_minor": 3600}
    assert item["source_prices"] == [{"source": "oliveyoung", "price_minor": 21000}]
    assert item["display"] == {"version": 1, "rows": [{"label": "30일 최저", "value": "17,000원"}]}
    assert item["image"] == "https://buy-cosmetic.com/img/a.jpg" and item["price"] == 20000 and item["discount_price"] == 18000
    assert "reviews" not in item and "seller" not in item


def test_search_and_offer_endpoints_leak_nothing(mod, monkeypatch):
    monkeypatch.setattr(mod, "call_tool", lambda n, a: {"offers": [leaky()]} if n == "search_offers" else {"offer": leaky()})
    c = mod.app.test_client()
    for body in (c.get("/api/search?q=세럼").get_json(), c.get("/api/offer?id=A1-001").get_json()):
        offers = body.get("offers") or [body["offer"]]
        assert offers and all(all_keys(o) <= ALLOWED_KEYS for o in offers)
        assert SECRET not in json.dumps(body, ensure_ascii=False)


def test_new_mall_fields_outside_display_are_dropped(mod):
    item = mod.slim({**BASE, "price_trend": {"low_30d_minor": 17000}, "description": "설명"})
    assert "price_trend" not in item and "description" not in item


@pytest.mark.parametrize("field,bad", [("ranks", {"oliveyoung": {"contact": SECRET}}), ("rating", {"score": [SECRET]}),
                                       ("volume", {"total": {"x": SECRET}, "unit": {"y": SECRET}}),
                                       ("unit_price", {"per": {"x": SECRET}}), ("image", {"url": {"x": SECRET}}),
                                       ("name", {"x": SECRET}), ("available", {"x": SECRET})])
def test_allowlisted_fields_only_take_scalars(mod, field, bad):
    """허용한 칸이라도 정한 꼴(글자 · 수)이 아니면 넘기지 않는다(중첩으로 새는 길 막기)."""
    assert SECRET not in json.dumps(mod.slim({**BASE, field: bad}), ensure_ascii=False)


def test_source_prices_only_oliveyoung_coupang_in_stock_without_url(mod):
    rows = [{"source": "oliveyoung", "price_minor": 21000, "checked_at": "2026-12-22T01:00:00Z", "url": "https://x.example/o"},
            {"source": "coupang", "price_minor": 21500, "available": False},
            {"source": "coupang", "price_minor": 22000, "available": True, "vendor_item_id": "v1", "label": "쿠팡 로켓"},
            {"source": "hwahae", "price_minor": 1}, {"source": "11st", "price_minor": 2}, "bad", None, 3]
    item = mod.slim({**BASE, "source_prices": rows})
    assert item["source_prices"] == [{"source": "oliveyoung", "price_minor": 21000, "checked_at": "2026-12-22T01:00:00Z"},
                                     {"source": "coupang", "price_minor": 22000}]
    assert "source_prices" not in mod.slim({**BASE, "source_prices": [{"source": "hwahae", "price_minor": 1}]})
    assert "source_prices" not in mod.slim({**BASE, "source_prices": {"source": "coupang"}})


def test_block_list_is_gone(mod):
    for name in ("DENY_PARTS", "denied", "scrub", "key_parts", "PASS_MAX_DEPTH"):
        assert not hasattr(mod, name), name


# ---------------------------------------------------------------- display 묶음(몰 표시 규격 v1)

def rows(*r):
    return {"version": 1, "rows": list(r)}


def test_display_good_shape(mod):
    d = rows({"label": "30일 최저", "value": "17,000원", "emphasis": True}, {"label": "별점", "value": 4.7},
             {"label": "배송", "value": "오늘 출발", "emphasis": False})
    assert mod.display(d) == d


@pytest.mark.parametrize("d", [None, [], "x", {"rows": [{"label": "a", "value": "b"}]},
                               {"version": 2, "rows": [{"label": "a", "value": "b"}]},
                               {"version": "1", "rows": [{"label": "a", "value": "b"}]},
                               {"version": True, "rows": [{"label": "a", "value": "b"}]},
                               {"version": 1, "rows": {"label": "a", "value": "b"}}, {"version": 1, "rows": []}])
def test_display_wrong_shape_is_dropped(mod, d):
    assert mod.display(d) is None
    assert "display" not in mod.slim({**BASE, "display": d})


def test_display_drops_bad_rows_and_cells(mod):
    good = {"label": "30일 최저", "value": "17,000원"}
    d = rows(good,
             {"label": "링크", "value": "https://buy-cosmetic.com/o/A1"}, {"label": "주소", "value": "www.example.com"},
             {"label": "그림", "value": "data:image/png;base64,AAAA"}, {"label": "html", "value": "<b>x</b>"},
             {"label": "<i>라벨</i>", "value": "x"}, {"label": "가" * 21, "value": "x"}, {"label": "x", "value": "가" * 61},
             {"label": "", "value": "x"}, {"label": "x", "value": ""}, {"label": "x", "value": True},
             {"label": "x", "value": None}, {"label": "x", "value": ["a"]}, {"label": "x", "value": {"a": 1}},
             {"label": 3, "value": "x"}, {"label": "번호", "value": 1012345678}, {"label": "x", "value": float("nan")},
             "bad", None,
             {"label": "칸", "value": "남음", "emphasis": "yes", "url": "https://x.example", "image": "a.png", "html": "<b>"})
    out = mod.display(d)
    assert out["rows"] == [good, {"label": "칸", "value": "남음"}]


def test_display_max_8_rows(mod):
    out = mod.display(rows(*[{"label": f"줄{i}", "value": i} for i in range(12)]))
    assert [r["value"] for r in out["rows"]] == list(range(8))


# ---------------------------------------------------------------- 값 검사(safe_text)

LEAK_VALUES = ["010-1234-5678", "01012345678", "010 1234 5678", "010.1234.5678", "02-123-4567", "+82 10-1234-5678",
               "문의 010-1234-5678", "123456789", "4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111",
               "me@example.com", "문의 me@example.com",
               "sk_live_abc123", "pk_test_x1", "rk_live_x", "ghp_abcdef123", "github_pat_11AB", "xoxb-123", "AKIA" + "ABCDEFGHIJKLMNOP",  # 비밀 값 검사기가 잡지 않게 나눠 씀(가짜 값)
               "Bearer abc.def", "bearer abc", "Authorization: Bearer x",
               "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc", "  eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc  ",
               "보기 eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc",
               "https://x.example/a?token=1", "https://x.example/a?access_token=1", "https://x.example/a?b=1&api_key=2",
               "https://x.example/a?sig=1", "https://x.example/a?X-Amz-Signature=1", "https://x.example/a?session=1",
               "https://x.example/a?sessionid=1", "?key=1"]
SAFE_VALUES = ["18,000원", "4.7", "2026-12-22", "2026-12-22T01:00:00Z", "50ml", "1+1", "오늘 출발", "10ml당 3,600원",
               "30일 최저 17,000원", "리뷰 1,234개", "SPF50+ PA++++", "올영 2위"]


@pytest.mark.parametrize("v", LEAK_VALUES)
def test_safe_text_rejects_private_and_secret_values(mod, v):
    assert mod.unsafe_text(v) and mod.safe_text(v, 200) is None
    assert mod.display(rows({"label": "x", "value": v})) is None
    if len(v.strip()) <= 20:
        assert mod.display(rows({"label": v, "value": "x"})) is None


@pytest.mark.parametrize("v", SAFE_VALUES)
def test_safe_text_keeps_plain_display_values(mod, v):
    assert mod.safe_text(v, 60) == v


def test_safe_text_length_and_type(mod):
    assert mod.safe_text("가" * 60, 60) == "가" * 60 and mod.safe_text("가" * 61, 60) is None
    assert mod.safe_text("  가  ", 60) == "가" and mod.safe_text("   ", 60) is None
    for v in (None, 1, True, ["a"], {"a": 1}):
        assert mod.safe_text(v, 60) is None


def test_ui_text_uses_value_check(mod):
    keys = mod.UI_TEXT_KEYS
    assert mod.ui_text({keys["notice"]: "문의 010-1234-5678"}) == {}
    assert mod.ui_text({keys["search_examples"]: ["쿠션", "sk_live_abc", "010-1234-5678"]}) == {"search_examples": ["쿠션"]}


# ---------------------------------------------------------------- 화면: display 표 · 판매처는 글자만

def test_card_draws_display_rows_escaped_and_bold():
    d = rows({"label": "30일 최저", "value": "17,000원", "emphasis": True}, {"label": "별점", "value": 4.7},
             {"label": "<i>x</i>", "value": "<img src=x onerror=alert(1)>"})
    html = card(dict(BASE, price=20000, display=d))
    assert '<table class="disp">' in html
    assert "<tr><th>30일 최저</th><td><b>17,000원</b></td></tr>" in html and "<tr><th>별점</th><td>4.7</td></tr>" in html
    assert "<img src=x" not in html and "&lt;img src=x onerror=alert(1)&gt;" in html and "&lt;i&gt;x&lt;/i&gt;" in html
    assert "accent" not in html and 'class="pct"' not in html.split('<table class="disp">')[1]


@pytest.mark.parametrize("d", [None, {"version": 2, "rows": [{"label": "a", "value": "b"}]}, {"version": 1, "rows": "x"},
                               {"version": 1, "rows": [{"label": "a", "value": {"x": 1}}, {"label": "", "value": "b"}]}])
def test_card_skips_bad_display(d):
    assert 'class="disp"' not in card(dict(BASE, price=20000, display=d))


def test_card_draws_at_most_8_display_rows():
    html = card(dict(BASE, price=20000, display=rows(*[{"label": f"줄{i}", "value": i} for i in range(12)])))
    assert html.count("<tr><th>줄") == 8


def test_seller_names_are_text_not_links():
    """판매처 이름은 링크가 아니다 — 화면에 url 이 와도(옛 백엔드 · 손으로 넣은 값) <a> 로 만들지 않는다."""
    html = card(dict(BASE, price=20000, discount_price=18000,
                     source_prices=[{"source": "oliveyoung", "price_minor": 21000, "url": "https://www.oliveyoung.co.kr/x"},
                                    {"source": "coupang", "price_minor": 21500, "url": "https://www.coupang.com/x"}]))
    table = html.split('<table class="cmp">')[1].split("</table>")[0]
    assert "<th>올리브영</th>" in table and "<th>쿠팡</th>" in table
    assert "<a " not in table and "oliveyoung.co.kr" not in html and "coupang.com" not in html


# ---------------------------------------------------------------- 값이 없으면 줄을 숨김

def test_card_hides_rows_without_values():
    html = card(dict(BASE, price=20000, discount_price=18000, discount_percent=10, link="https://buy-cosmetic.com/o/A1-001"))
    for absent in ('class="chips"', 'class="facts"', 'class="cmp"', 'class="meta"', "★", "위</span>"):
        assert absent not in html, absent
    full = card(dict(BASE, price=20000, discount_price=18000, discount_percent=10, checked_at="2026-12-22T00:00:00Z",
                     ranks={"oliveyoung": 2}, rating={"score": 4.5, "count": 3}, volume="50ml",
                     source_prices=[{"source": "coupang", "price_minor": 21500}]))
    for present in ('class="chips"', "올리브영 2위", 'class="facts"', "★ 4.5", "50ml", 'class="cmp"', "<th>쿠팡</th>", 'class="meta"'):
        assert present in full, present


def test_scenario_m1_passes_once_mall_ships_compare_fields(monkeypatch):
    spec = importlib.util.spec_from_file_location("scn_v07", ROOT / "scripts" / "scenarios.py")
    scn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scn)
    m = scn.load_app()
    compare = {"ranks": {"oliveyoung": 1}, "source_prices": [{"source": "coupang", "price_minor": 1}],
               "unit_price": {"per": "10ml", "discounted_minor": 1}, "rating": {"score": 4, "count": 1}}
    m.call_tool = lambda n, a: {"offers": [BASE]} if n == "search_offers" else {**BASE, **compare}
    m.list_tools = lambda: []
    st = {r["id"]: r["status"] for r in scn.run(m)}
    assert st["M1"] == "pass"


# ---------------------------------------------------------------- 2. 화면 문구: 몰 값이 있으면 그것, 없으면 기본값

def test_ui_text_defaults_when_mall_sends_nothing():
    out = js("applyUi({}); console.log(JSON.stringify([els.q.placeholder, els.note.textContent]))")
    placeholder, note = json.loads(out)
    assert placeholder == "예: 선크림, 토리든, 수분크림"
    assert note == "할인가는 요청한 내용을 적은 주문에 붙는 10% 기준이에요."
    # 화면 HTML 의 기본 문구와 스크립트 기본값이 같아야 시나리오(placeholder_words)와 어긋나지 않는다
    assert f'placeholder="{placeholder}"' in HTML and f">{note}</p>" in HTML


def test_ui_text_uses_mall_values():
    out = js("applyUi({search_examples: ['쿠션', '립밤'], notice: '오늘 배송 마감 3시'});"
             "console.log(JSON.stringify([els.q.placeholder, els.note.textContent]))")
    assert json.loads(out) == ["예: 쿠션, 립밤", "오늘 배송 마감 3시"]


def test_backend_picks_ui_text_only_from_named_keys(mod, monkeypatch):
    keys = mod.UI_TEXT_KEYS
    data = {"offers": [], keys["search_examples"]: ["쿠션", "", 3, "x" * 30, "립밤"], keys["notice"]: "오늘 배송 마감 3시",
            "search_examples": ["다른 이름은 안 씀"]}
    monkeypatch.setattr(mod, "call_tool", lambda n, a: data)
    d = mod.app.test_client().get("/api/search?q=세럼").get_json()
    assert d["ui"] == {"search_examples": ["쿠션", "립밤"], "notice": "오늘 배송 마감 3시"}
    assert mod.ui_text({keys["notice"]: "문의 a@b.co"}) == {} and mod.ui_text(None) == {}
    monkeypatch.setattr(mod, "call_tool", lambda n, a: {"offers": []})
    assert mod.app.test_client().get("/api/search?q=세럼").get_json()["ui"] == {}


def test_readme_lists_ui_text_keys(mod):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for v in mod.UI_TEXT_KEYS.values():
        assert f"`{v}`" in readme


# ---------------------------------------------------------------- 링크: 진짜 <a href> 만

def test_screen_has_no_window_open_clipboard_or_location_jump():
    for banned in ("window.open", "navigator.clipboard", "clipboard", "location.href", "location.assign", 'target="_blank"', "target="):
        assert banned not in SCRIPT and banned not in HTML, banned


def test_product_link_is_real_anchor_with_visible_url_and_help_line():
    link = "https://buy-cosmetic.com/o/A1-001?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle"
    html = card(dict(BASE, price=20000, link=link))
    anchors = re.findall(r'<a ([^>]*)>', html)
    assert anchors and all("prompt:방금 고른 상품 링크 보내 줘" in a for a in anchors)  # 파일에 없는 주소는 피클에게 부탁한다(0.8.2)
    assert all("target" not in a for a in anchors)
    assert '<p class="url">' + link.replace("&", "&amp;") + "</p>" in html
    assert "단추가 안 되면 피클 채팅에 '방금 고른 상품 링크 보내 줘'라고 말해 주세요" in html


@pytest.mark.parametrize("link", ["http://buy-cosmetic.com/o/A1", "javascript:alert(1)", "https://evil.example/o/A1",
                                  "https://buy-cosmetic.com/o/" + "a" * 2100, "https://buy-cosmetic.com/o/a b"])
def test_bad_links_are_not_anchors(link):
    html = card(dict(BASE, price=20000, link=link))
    assert "<a " not in html and "링크를 만들지 않았어요" in html


def draw_done(order):
    return js("od = {offer: {name: '세럼', offer_id: 'A1'}, profile: {}};drawDone(" + json.dumps(order) +
              "); console.log(els.order.innerHTML)")


def test_payment_link_is_anchor_and_reorder_line_is_shown():
    pay = "https://buy-cosmetic.com/pay/x?t=abc"
    html = draw_done({"order_no": "BC-1", "total": 15770, "payment_due_at": "2999-01-01T00:00:00Z", "payment_url": pay})
    assert '<a class="btn go" href="prompt:방금 만든 주문 결제 링크 보내 줘">피클에게 결제 링크 받기</a>' in html
    assert f'href="{pay}"' not in html  # 피클이 조용히 막는 단추는 그리지 않는다(0.8.2)
    assert f'<p class="url">{pay}</p>' in html and "방금 만든 주문 결제 링크 보내 줘" in html
    assert "새로 주문하기" in html and "새 주문" in html


def test_expired_payment_link_offers_new_order_only():
    html = draw_done({"order_no": "BC-1", "total": 15770, "payment_due_at": "2026-01-01T00:00:00Z",
                      "payment_url": "https://buy-cosmetic.com/pay/x?t=abc"})
    assert "<a " not in html and "결제 기한이 지났어요" in html
    assert 'data-act="reorder">새로 주문하기</button>' in html


def test_get_payment_url_still_not_allowed(mod):
    assert "get_payment_url" not in mod.ALLOWED_TOOLS and "get_payment_url" not in mod.CONTRACT


# ---------------------------------------------------------------- 정보만 저장

def test_profile_only_save_and_load_without_mail(mod):
    c = mod.app.test_client()
    r = c.post("/api/profile", json=GOOD)
    assert r.status_code == 200 and r.get_json()["ok"] and mod.calls == []
    assert oct(os.stat(mod.PROFILE).st_mode & 0o777) == "0o600"
    got = c.get("/api/profile").get_json()["profile"]
    assert got["phone"] == "01012345678" and got["email"] == "buyer@example.com" and got["address1"] == GOOD["address1"]


def test_profile_only_save_rejects_bad_fields(mod):
    r = mod.app.test_client().post("/api/profile", json={**GOOD, "phone": "12"})
    assert r.status_code == 400 and r.get_json()["fields"] == ["phone"]
    assert not os.path.exists(mod.PROFILE) and mod.calls == []


@pytest.mark.parametrize("body", ["[]", '"x"', "null", "3", "true", '[{"name": "a"}]', "not json"])
def test_profile_only_save_rejects_non_object_body(mod, body):
    r = mod.app.test_client().post("/api/profile", data=body, content_type="application/json")
    assert r.status_code == 400 and r.get_json()["ok"] is False
    assert not os.path.exists(mod.PROFILE) and mod.calls == []


@pytest.mark.parametrize("field,value", [("phone", 1012345678), ("name", ["김바이"]), ("email", None),
                                         ("address1", {"a": 1}), ("address2", True), ("postal_code", 12345)])
def test_profile_only_save_rejects_non_string_fields(mod, field, value):
    r = mod.app.test_client().post("/api/profile", json={**GOOD, field: value})
    assert r.status_code == 400 and r.get_json()["fields"] == [field]
    assert not os.path.exists(mod.PROFILE) and mod.calls == []


def test_screen_has_profile_only_save_button():
    html = js("od = {offer: {name: '세럼'}}; drawInfo({}); console.log(els.order.innerHTML)")
    assert 'data-act="saveprofile">정보만 저장</button>' in html and "'api/profile'" in SCRIPT


# ---------------------------------------------------------------- 판 · 문서

def test_version_is_08_and_compat_keeps_shape(mod, monkeypatch):
    assert mod.UA == "buy-cosmetic-pickle-miniapp/0.8.2"
    monkeypatch.setattr(mod, "list_tools", lambda: [])
    d = mod.app.test_client().get("/api/compat").get_json()
    assert d["version"] == "0.8.2" and set(d["compat"]) >= {"ok", "problems"}


def test_readme_agent_rules_for_field_names_and_contacts():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "q_request" in readme and "요청한 내용" in readme
    assert re.search(r"[Nn]ever (invent|make up).*(e-?mail|contact)", readme)
    assert "0.8" in readme and "2026-12-22" in readme


# ---------------------------------------------------------------- 디자인: 본문 대비 4.5:1 이상(밝은 · 어두운)

def _lum(hexv):
    h = hexv.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    ch = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    ch = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def contrast(a, b):
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def tokens(block):
    return dict(re.findall(r"--([\w-]+):(#[0-9a-fA-F]{3,6})", block))


def test_text_contrast_is_at_least_4_5_in_light_and_dark():
    css = HTML.split("<style>")[1].split("</style>")[0]
    light = tokens(css.split("@media")[0])
    dark = {**light, **tokens(css.split("prefers-color-scheme:dark")[1])}
    for t in (light, dark):
        for fg, bg in (("fg", "bg"), ("muted", "bg"), ("accent", "bg"), ("fg", "card"), ("muted", "card"),
                       ("accent", "card"), ("fg", "soft"), ("muted", "soft"), ("pri-fg", "pri"), ("ok", "card")):
            assert contrast(t[fg], t[bg]) >= 4.5, (fg, bg, t[fg], t[bg], round(contrast(t[fg], t[bg]), 2))


def test_contrast_comments_match_computed_values():
    """CSS 주석에 적은 대비 숫자가 실제 토큰 값으로 계산한 값과 같은지(지어낸 숫자 막기)."""
    css = HTML.split("<style>")[1].split("</style>")[0]
    light_part, dark_part = css.split("@media")
    light = tokens(light_part)
    dark = {**light, **tokens(dark_part)}
    # 밝은 모드 주석은 :root 앞, 어두운 모드 주석은 @media 바로 앞에 있다
    light_note = light_part.split(":root{")[0]
    dark_note = light_part.split(":root{")[1].split("}")[1]
    checked = 0
    for note, t in ((light_note, light), (dark_note, dark)):
        for fg, bg, ratio in re.findall(r"--([\w-]+) on --([\w-]+) ([\d.]+):1", note):
            assert abs(contrast(t[fg], t[bg]) - float(ratio)) < 0.1, (fg, bg, ratio, round(contrast(t[fg], t[bg]), 2))
            checked += 1
    assert checked >= 8


def test_accent_is_not_used_on_buttons():
    css = HTML.split("<style>")[1].split("</style>")[0]
    for rule in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        sel, body = rule
        if re.search(r"\b(button|\.btn)\b", sel) and "background" in body:
            assert "--accent" not in body, sel
