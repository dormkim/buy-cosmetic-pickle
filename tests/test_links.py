"""0.8.2 시험: 피클은 파일에 처음부터 적힌 주소와 말만 연다. 상품 주소를 미리 적고, 없는 주소는 피클에게 부탁한다."""
import importlib.util
import json
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
SCRIPT = HTML.split("<script>")[1].split("</script>")[0]
STATIC = HTML.split("<script>")[0]
KNOWN = [u.replace("&amp;", "&") for u in re.findall(r'<a href="([^"]+)"></a>', STATIC)]


def card(link):
    harness = """const el = () => ({ addEventListener() {}, dataset: {} }), els = {};
    global.document = { getElementById: (id) => els[id] || (els[id] = el()), addEventListener() {},
      querySelectorAll: () => KNOWN.map((h) => ({ getAttribute: () => h })) };
    global.window = global;""".replace("KNOWN", json.dumps(KNOWN))
    offer = {"offer_id": "A1", "name": "세럼", "available": True, "price": 1000, "link": link}
    return subprocess.check_output(["node", "-e", harness + SCRIPT + "\nrender([" + json.dumps(offer) + "]); console.log(els.list.innerHTML)"], text=True)


def test_file_carries_shop_addresses_in_the_exact_form_the_backend_sends():
    links = [u for u in KNOWN if "/o/" in u]
    assert len(links) > 90 and len(set(links)) == len(links)
    # 피클은 파일 위에서부터 서로 다른 주소 100개까지만 연다(12/22 links_limit_reached). 주문 확인 주소가 맨 앞이어야 한다.
    every = re.findall(r'<a\b[^>]*?href="([^"]+)"', STATIC)
    assert len(set(every)) <= 100 and every[0] == "https://buy-cosmetic.com/orders/find"
    spec = importlib.util.spec_from_file_location("bc_app_l", ROOT / "mini-app" / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for u in links:  # 한 글자라도 다르면 피클이 열지 않는다
        assert m.slim({"offer_id": re.search(r"/o/([^?]+)", u).group(1)})["link"] == u


def test_listed_product_is_a_real_link_with_a_way_out():
    url = next(u for u in KNOWN if "/o/" in u)
    html = card(url)
    assert f'<a class="btn go btn2" href="{url.replace("&", "&amp;")}" data-i="0">바이코스메틱에서 보기</a>' in html
    assert html.index("<details") < html.index("<b>방금 고른 상품 링크 보내 줘</b>")


def test_unlisted_product_tells_what_to_say_instead_of_a_dead_button():
    html = card("https://buy-cosmetic.com/o/NEW-001?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle")
    assert "<b>바이코스메틱에서 세럼 링크 보내 줘</b>" in html and "<a " not in html  # 아직 고른 기록이 없으니 이름으로 말한다
    assert 'data-i="0"' in html and "NEW-001" in html  # 주소를 펼치면 고른 상품으로 기억한다


def test_no_prompt_links_because_received_apps_cannot_send_them():
    assert 'href="prompt:' not in HTML and "'prompt:'" not in SCRIPT


def test_order_check_page_is_written_in_the_file():
    assert "https://buy-cosmetic.com/orders/find" in KNOWN and SCRIPT.count("https://buy-cosmetic.com/orders/find") == 1
