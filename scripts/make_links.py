"""몰의 지금 상품 주소를 index.html 에 미리 적는다(읽기만). 새 버전을 내기 전에 돌린다.

왜: 피클은 미니앱 파일에 처음부터 적혀 있던 주소만 연다. 검색 결과로 나중에 만든 링크라도, 같은 주소가 파일에 적혀 있으면 열린다
(12/22 실제 피클 1.1.24 에서 확인). 목록에 없는 상품은 화면이 "채팅에 이렇게 말하면 링크를 보내 줘요" 안내를 대신 보인다.
피클은 파일 위에서부터 서로 다른 주소 100개까지만 연다(12/22 피클의 links_limit_reached 경고). 그래서 주문 확인 주소를 맨 앞에 두고,
나머지 자리는 몰 목록 차례(순위)대로 채운다.

    python3 scripts/make_links.py          # index.html 고치기
    python3 scripts/make_links.py --check  # 몰과 얼마나 다른지만 보기(고치지 않음)
"""
import importlib.util
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = ROOT / "mini-app" / "index.html"
BLOCK = re.compile(r'(<nav id="known" hidden>\n)(.*?)(</nav>)', re.S)
MAX_PAGES = 40
LINK_LIMIT = 95  # 피클은 100개까지 연다. 딱 100개면 설치할 때마다 경고가 떠서(12/22 R593) 조금 비워 둔다
ORDERS = "https://buy-cosmetic.com/orders/find"


def load_app():
    os.environ.setdefault("MINIAPP_DATA_DIR", tempfile.mkdtemp(prefix="bc-miniapp-"))  # 앱 폴더에 파일을 남기지 않는다
    spec = importlib.util.spec_from_file_location("bc_app_links", ROOT / "mini-app" / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def shop_links(m):
    ids = []
    for page in range(1, MAX_PAGES + 1):
        d = m.call_tool("search_offers", {"page": page})
        ids += [o["offer_id"] for o in d.get("offers", []) if m.OFFER_ID.match(str(o.get("offer_id", "")))]
        if not d.get("has_next"):
            links = [ORDERS] + [m.slim({"offer_id": i})["link"] for i in ids]
            return list(dict.fromkeys(links))[:LINK_LIMIT]
    raise SystemExit(f"목록이 {MAX_PAGES}쪽을 넘음 — MAX_PAGES 를 확인")


def written_links(html):
    return re.findall(r'<a href="([^"]+)"></a>', BLOCK.search(html).group(2).replace("&amp;", "&"))


def main():
    m = load_app()
    html = HTML.read_text(encoding="utf-8")
    live, have = shop_links(m), written_links(html)
    print(f"넣을 주소 {len(live)}개 · 파일 {len(have)}개 · 파일에 없는 주소 {len(set(live) - set(have))}개 · 순위 밖으로 나간 상품 {len(set(have) - set(live))}개")
    if "--check" in sys.argv:
        return 0
    if len(live) < 50:
        raise SystemExit("몰 목록이 너무 적어 고치지 않음")
    body = "".join(f'<a href="{u.replace("&", "&amp;")}"></a>\n' for u in live)
    HTML.write_text(BLOCK.sub(lambda x: x.group(1) + body + x.group(3), html), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
