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
    assert len(links) > 150 and len(set(links)) == len(links)
    spec = importlib.util.spec_from_file_location("bc_app_l", ROOT / "mini-app" / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for u in links:  # 한 글자라도 다르면 피클이 열지 않는다
        assert m.slim({"offer_id": re.search(r"/o/([^?]+)", u).group(1)})["link"] == u


def test_listed_product_is_a_real_link_with_a_way_out():
    url = next(u for u in KNOWN if "/o/" in u)
    html = card(url)
    assert f'<a class="btn go btn2" href="{url.replace("&", "&amp;")}" data-i="0">바이코스메틱에서 보기</a>' in html
    assert html.count("prompt:") == 1 and html.index("<details") < html.index("prompt:")


def test_unlisted_product_asks_pickle_instead_of_a_dead_button():
    html = card("https://buy-cosmetic.com/o/NEW-001?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle")
    assert 'href="prompt:방금 고른 상품 링크 보내 줘" data-i="0">피클에게 링크 받기</a>' in html
    assert 'href="https://' not in html and "NEW-001" in html  # 주소 글자는 보인다


def test_every_prompt_used_by_the_screen_is_written_in_the_file():
    used = set(re.findall(r"'(방금 [^']+ 보내 줘)'", SCRIPT))
    assert used == {"방금 고른 상품 링크 보내 줘", "방금 만든 주문 결제 링크 보내 줘"}
    assert {"prompt:" + t for t in used} <= set(KNOWN)


def test_order_check_page_is_written_in_the_file():
    assert "https://buy-cosmetic.com/orders/find" in KNOWN and SCRIPT.count("https://buy-cosmetic.com/orders/find") == 1
