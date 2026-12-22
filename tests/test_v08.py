"""0.8 시험: 첫 화면 목록 · 상품 하나만 판매처 가격 보기 · 늦게 온 앞 검색 버리기."""
import importlib.util
import json
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8").split("<script>")[1].split("</script>")[0]
OFFER = {"offer_id": "A1-001", "name": "세럼", "available": True, "price": 20000, "discount_price": 18000}


@pytest.fixture()
def mod():
    spec = importlib.util.spec_from_file_location("bc_app_v08", ROOT / "mini-app" / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def run(body, saved=""):
    """가짜 화면에서 스크립트를 돌린다. calls 에 부른 주소, reply(주소)로 답을 정한다."""
    harness = """
    const els = {}, mk = () => ({ value: '', innerHTML: '', textContent: '', dataset: {}, addEventListener() {} });
    global.document = { getElementById: (id) => els[id] || (els[id] = mk()), addEventListener() {} };
    global.localStorage = { getItem: () => SAVED, setItem() {}, removeItem() {} };
    global.window = global; const calls = []; let reply = () => ({ ok: true, offers: [] });
    global.fetch = (u) => { calls.push(u); return Promise.resolve(reply(u)).then((d) => ({ json: () => d })); };
    const tick = () => new Promise((r) => setTimeout(r, 5));
    """.replace("SAVED", json.dumps(saved))
    out = subprocess.check_output(["node", "-e", harness + SCRIPT + "\n(async () => {" + body + "})()"], text=True)
    return json.loads(out)


def test_empty_query_lists_shop_first_page(mod, monkeypatch):
    seen = []
    monkeypatch.setattr(mod, "call_tool", lambda n, a: seen.append((n, a)) or {"offers": [{"offer_id": "A1-001", "name": "세럼"}]})
    c = mod.app.test_client()
    assert len(c.get("/api/search").get_json()["offers"]) == 1 and c.get("/api/search?q=%20").status_code == 200
    assert seen == [("search_offers", {}), ("search_offers", {})]


def test_opening_the_app_searches_once():
    got = run("await tick(); console.log(JSON.stringify(calls.filter((u) => u.startsWith('api/search?'))))")
    assert got == ["api/search?q="]
    got = run("await tick(); console.log(JSON.stringify(calls.filter((u) => u.startsWith('api/search?'))))", saved="토리든")
    assert got == ["api/search?q=%ED%86%A0%EB%A6%AC%EB%93%A0"]


def test_price_button_only_when_list_lacks_seller_prices():
    show = lambda o: run("render([" + json.dumps(o) + "]); console.log(JSON.stringify(els.list.innerHTML))")
    assert "data-look" not in show(OFFER)  # 몰이 비교 값을 전혀 안 주면 누를 것도 없다
    assert 'data-look="0">판매처 가격 보기' in show({**OFFER, "ranks": {"oliveyoung": 3}})
    full = {**OFFER, "ranks": {"oliveyoung": 3}, "source_prices": [{"source": "coupang", "price_minor": 19000}]}
    assert "data-look" not in show(full) and "쿠팡보다 1,000원 낮아요" in show(full)


def test_price_button_asks_one_offer_and_redraws():
    base = json.dumps({**OFFER, "ranks": {"oliveyoung": 3}})
    full = json.dumps({**OFFER, "ranks": {"oliveyoung": 3}, "source_prices": [{"source": "coupang", "price_minor": 19000}]})
    got = run(f"""await tick(); render([{base}, {base}]); calls.length = 0; reply = () => ({{ ok: true, offer: {full} }});
      lookPrices(1, mk()); await tick(); console.log(JSON.stringify([calls, els.list.innerHTML]))""")
    assert got[0] == ["api/offer?id=A1-001"]
    assert got[1].count("data-look") == 1 and got[1].count("쿠팡보다 1,000원 낮아요") == 1


def test_price_button_stops_when_offer_has_no_seller_prices_either():
    base = json.dumps({**OFFER, "ranks": {"oliveyoung": 3}})
    got = run(f"""await tick(); render([{base}]); reply = () => ({{ ok: true, offer: {base} }});
      lookPrices(0, mk()); await tick(); console.log(JSON.stringify([els.list.innerHTML, els.s.textContent]))""")
    assert "data-look" not in got[0] and "판매처 가격이 없어요" in got[1]


def test_late_first_list_does_not_replace_a_newer_search():
    got = run("""await tick(); let slow; reply = (u) => u.endsWith('q=') ? new Promise((r) => { slow = r; }) :
        { ok: true, query_match: 'all', offers: [{ offer_id: 'N', name: '새 결과', price: 1 }] };
      search(''); search('토리든'); await tick();
      slow({ ok: true, offers: [{ offer_id: 'O', name: '옛 목록', price: 1 }] }); await tick();
      console.log(JSON.stringify(els.list.innerHTML))""")
    assert "새 결과" in got and "옛 목록" not in got


def test_two_cheapest_sellers_are_both_named():
    o = {**OFFER, "source_prices": [{"source": "oliveyoung", "price_minor": 19000}, {"source": "coupang", "price_minor": 19000}]}
    assert "올리브영 · 쿠팡보다 1,000원 낮아요" in run("render([" + json.dumps(o) + "]); console.log(JSON.stringify(els.list.innerHTML))")


def test_hidden_elements_stay_hidden():
    """단추 CSS(display:inline-flex)가 hidden 을 이겨, 몰이 지원하지 않는 '쿠팡 랭킹 순' 단추가 보이던 것(0.7)."""
    html = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
    assert "[hidden]{display:none!important}" in html and 'id="ranking" type="button" class="btn2" hidden' in html


def test_old_check_time_is_shown_in_days():
    got = run("const t = (h) => ago(new Date(Date.now() - h * 3600e3).toISOString()); console.log(JSON.stringify([t(0.5), t(5), t(72)]))")
    assert got == ["30분 전 확인", "5시간 전 확인", "3일 전 확인"]
