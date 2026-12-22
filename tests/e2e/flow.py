"""전체 흐름 확인(390px): 첫 화면 → 상세 → 주문서 → 코드 → 완료 → 다시 열기 → 다시 주문 → 기록 지우기.

실제 피클처럼 요청마다 app.py 를 새로 읽고, 저장은 임시 DATA_DIR 에만 남는다.
주문 · 인증(request_email_verification · confirm_email_verification · create_order)은 언제나 가짜 응답이다. 운영으로 나가는 길이 없다.

    python3 tests/e2e/flow.py --out .e2e-out/v09           # 상품도 가짜(네트워크 없음)
    python3 tests/e2e/flow.py --live --out .e2e-out/v09    # 상품 조회(search_offers · get_offer)와 사진만 운영에서 읽는다
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import importlib.util
import json
import os
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "mini-app" / "app.py"
READS = ("search_offers", "get_offer")
CODE = "12345678"
BUYER = {"name": "테스트주문-피클-도민", "phone": "01000000000", "email": "pickle-test@example.com",
         "postal_code": "04524", "address1": "서울시 시험구 시험로 1", "address2": "101호"}


def offer(oid, name, price, **more):
    return {"offer_id": oid, "name": name, "brand": "시험브랜드", "available": True, "prices": {"list": price},
            "price_checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "discount": {"tiers": [{"tier": "standard", "percent": 10, "unit_price_minor": price * 9 // 10}]}, **more}


OFFERS = [offer("T100-001", "수분 세럼 50ml 기획 · 60ml", 30000), offer("T100-c1", "수분 세럼, 30ml, 1개 · 30ml", 18000),
          offer("T200-001", "<b>진정</b> 크림 80ml", 25000), offer("T300-001", "다 팔린 토너", 9000, available=False),
          offer("T400-001", "아주 긴 이름을 가진 " + "촉촉한" * 20 + " 선크림 50ml", 1234567, image={"url": "https://buy-cosmetic.com/img/none"}),
          offer("T500-001", "사진 없는 토너 어워즈 한정기획 (+토너 200ml +드롭세럼 20ml +인텐시브크림20ml) · 700ml", 28800,
                ranks={"oliveyoung": 2, "coupang": 13}, rating={"score": 4.7, "count": 12345}, volume={"total": 700, "unit": "ml"},
                unit_price={"per": "10ml", "discounted_minor": 370}, source_prices=[{"source": "oliveyoung", "price_minor": 28800}, {"source": "coupang", "price_minor": 24900}])]


class Shop:
    """가짜 몰. calls 에 보낸 도구와 인자를 쌓고, 가격을 바꿔 '지금 가격'을 새로 받는지 본다."""

    def __init__(self, live=None):
        self.live, self.calls, self.offers, self.tokens = live, [], [dict(o) for o in OFFERS], 0
        self.has_next, self.verified = False, {}  # verified: 인증 확인 응답에 더 실을 값(프로모션 · 쿠폰)
        self.lose_next = False  # 참이면 다음 주문은 만들어지지만 답이 오다 끊긴다
        self.error = RuntimeError  # serve() 가 app.py 의 McpError 로 바꿔 끼운다

    def __call__(self, name, args):
        self.calls.append((name, dict(args)))
        if name in READS and self.live:
            return self.live(name, args)
        if name == "search_offers":
            q = args.get("q", "")
            return {"query_match": "all", "has_next": self.has_next, "offers": [o for o in self.offers if q in o["name"]]}
        if name == "get_offer":
            return next(o for o in self.offers if o["offer_id"] == args["offer_id"])
        if name == "request_email_verification":
            return {"status": "sent"}
        if name == "confirm_email_verification":
            if args["code"] != CODE:
                raise self.error("verification_code_invalid", "틀린 코드", {})
            self.tokens += 1
            return {"buyer_token": f"secret-token-{self.tokens}", **self.verified}
        assert name == "create_order"
        if self.lose_next:
            self.lose_next = False
            raise TimeoutError("답이 없음")
        order = json.loads((ROOT / "tests" / "fixtures" / "create_order_20261222.json").read_text(encoding="utf-8"))
        due = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=20)
        oid = args["items"][0]["offer_id"]
        picked = self.live("get_offer", {"offer_id": oid}) if self.live else next(o for o in self.offers if o["offer_id"] == oid)
        total = picked["discount"]["tiers"][0]["unit_price_minor"] if "q_request" in args else picked["prices"]["list"]
        return {**order, "total": total, "payment_due_at": due.isoformat()}

    def sent(self, name):
        return [args for n, args in self.calls if n == name]


class NoPhotos:
    @staticmethod
    def open(*args, **kwargs):
        raise TimeoutError("시험에서는 사진을 받지 않는다")


def load():
    spec = importlib.util.spec_from_file_location("bc_app_flow", APP)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.UA += " e2e"
    return m


@contextlib.contextmanager
def serve(shop, data_dir):
    """요청 하나에 app.py 를 새로 하나 읽는 서버. 주소를 돌려준다."""
    from werkzeug.serving import WSGIRequestHandler, make_server

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    names = ("MINIAPP_DATA_DIR", "DATA_DIR")
    before = [(k, os.environ.pop(k, None)) for k in names]
    os.environ["DATA_DIR"] = str(data_dir)

    def wsgi(environ, start):
        if environ["PATH_INFO"] == "/pickle":  # 실제 피클 틀: 위쪽 단추 줄 100pt 아래, 저장소 접근이 막힌 샌드박스 안(host.js 12/22 확인)
            start("200 OK", [("Content-Type", "text/html; charset=utf-8")])
            return [HOST.encode()]
        # 샌드박스는 출처가 비어 있어(null) 브라우저가 답을 막는다. 피클은 앱이 대신 전해 주므로, 시험 서버에서만 열어 둔다.
        cors = [("Access-Control-Allow-Origin", "*"), ("Access-Control-Allow-Headers", "*")]
        if environ["REQUEST_METHOD"] == "OPTIONS":
            start("204 No Content", cors)
            return [b""]
        real_start = start
        start = lambda status, headers, *more: real_start(status, list(headers) + cors, *more)  # noqa: E731
        m = load()
        shop.error = m.McpError
        m.call_tool = shop
        if not shop.live:
            m.NO_REDIRECT = NoPhotos
        m.compat_status = lambda: {"ok": True, "problems": []}
        m.rpc = lambda method, params: {"tools": []}
        return m.app(environ, start)

    srv = make_server("127.0.0.1", 0, wsgi, threaded=True, request_handler=Quiet)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_port}/"
    finally:
        srv.shutdown()
        t.join(5)
        for k, v in before:
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


HOST = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><body style="margin:0;background:#fff">
<iframe name=app sandbox="allow-scripts allow-forms" src="/" style="position:fixed;left:0;width:100%;border:0;top:100px;height:calc(100% - 100px)"></iframe>
<div id=bar style="position:fixed;top:0;left:0;right:0;height:100px;background:#eee;z-index:9">피클 단추 줄</div>"""

# 사용자가 누른 횟수와 적은 칸 수를 화면 안에서 센다.
COUNT = """window.__n = { press: 0, type: 0 }; let was = null;
addEventListener('click', (e) => { if (e.isTrusted && e.target.closest('button,a,summary,input[type=checkbox]')) window.__n.press++; }, true);
addEventListener('input', (e) => { if (e.target !== was) { was = e.target; window.__n.type++; } }, true);"""


def new_page(browser, url, scheme="light", width=390, errors=None, height=844):
    """새 방문: localStorage 도 비어 있는 새 창."""
    ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2, has_touch=True, is_mobile=True, color_scheme=scheme)
    page = ctx.new_page()
    if errors is not None:
        page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script(COUNT)
    page.goto(url)
    page.locator("#list li").first.wait_for()
    return page


def bigger_text(page, times=1.25):
    """글자 크게 보기: 화면이 쓰는 글자 크기 토큰을 모두 키운다(시험이 토큰 밖의 글자 크기가 없는지 따로 본다)."""
    page.evaluate("""(k) => { const r = document.documentElement, c = getComputedStyle(r);
      for (const n of ['--fs-xs', '--fs-sm', '--fs', '--fs-lg', '--fs-xl', '--fs-in', '--fs-code']) r.style.setProperty(n, parseFloat(c.getPropertyValue(n)) * k + 'px'); }""", times)


# 화면 크기 검사. small: 44px 보다 작은 누르는 것 · wide: 가로로 넘친 것 · uneven: 같은 묶음인데 폭이나 높이가 다른 단추 · out: 창 밖으로 나간 고정 단추
MEASURE = """() => { const W = document.documentElement.clientWidth, H = document.documentElement.clientHeight;  // innerWidth 는 넘치면 같이 커진다
  const seen = (e) => e.checkVisibility() && e.getBoundingClientRect().width > 0, box = (e) => e.getBoundingClientRect(), tag = (e) => e.outerHTML.slice(0, 90);
  const sheet = document.querySelector('.sheet:not([hidden])'), root = sheet || document.querySelector('main');
  const all = (q) => [...root.querySelectorAll(q)].filter((e) => seen(e) && (sheet || !e.closest('.sheet')));
  const small = all('button,a[href],summary,textarea,input:not([type=checkbox]),.chk').filter((e) => box(e).width < 43.9 || box(e).height < 43.9).map((e) => tag(e) + ' ' + box(e).width + 'x' + box(e).height);
  const strip = (e) => e.closest('.cats,.again');  // 옆으로 미는 줄은 안의 단추가 창 밖에 있는 것이 정상
  const wide = all('*').filter((e) => !strip(e) && (box(e).right > W + .5 || box(e).left < -.5)).map(tag);
  if (document.documentElement.scrollWidth > W) wide.push('page ' + document.documentElement.scrollWidth);
  for (const e of all('button,.name,.price,.help,p,dd,.opt span')) if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline') wide.push('글자 넘침 ' + tag(e));
  const uneven = [], groups = all('.actions,.row,.cats,.sorts,.opts').map((g) => [...g.children].filter((e) => e.matches('button,.btn') && seen(e)));
  groups.push(all('.foot .buy,.linkbox .btn'), all('.done .btn2'));
  for (const g of groups) for (const e of g) if (Math.abs(box(e).width - box(g[0]).width) > 1 || Math.abs(box(e).height - box(g[0]).height) > 1 && !e.matches('.opt'))
    uneven.push([g[0], e].map((x) => x.textContent.trim().slice(0, 14) + ' ' + Math.round(box(x).width) + 'x' + Math.round(box(x).height)).join(' / '));
  const out = all('.foot button').filter((e) => box(e).bottom > H + .5 || box(e).top < 0).map(tag);
  return { small, wide, uneven, out }; }"""


def measure(page):
    """어긋난 것만 돌려준다(없으면 빈 묶음)."""
    return {k: v for k, v in page.evaluate(MEASURE).items() if v}


def ready(page):
    page.wait_for_load_state("networkidle")
    # 보이는 사진이 다 그려질 때까지. 화면 밖(옆으로 미는 줄)의 사진은 아예 받지 않으므로 3초까지만 기다린다.
    page.evaluate("""() => Promise.race([new Promise((r) => setTimeout(r, 3000)), Promise.all([...document.images].filter((i) => {
      const b = i.getBoundingClientRect(); return b.width && b.top < innerHeight && b.left < innerWidth; }).map((i) => i.decode().catch(() => 0)))])""")


def counts(page):
    return page.evaluate("window.__n")


def first_order(page, shot=lambda name: None, nth=0):
    """첫 주문: 상품 고르기 → 받는 분 정보 → 코드 → 완료."""
    shot("1_첫화면")
    page.locator("#list .item").nth(nth).click()
    page.locator(".detail:visible .buy").wait_for()
    shot("2_상세")
    page.locator(".detail:visible .buy").click()
    page.locator("#o_name").wait_for()
    for k, v in BUYER.items():
        page.locator(f"#o_{k}").fill(v)
    shot("3_받는분_정보")
    page.get_by_role("button", name="인증 코드 받기").click()
    page.locator("#o_code").wait_for()
    shot("4_코드")
    page.locator("#o_code").fill(CODE)
    page.locator("#order .done").wait_for()
    shot("5_완료")


def every_screen(open_app, shop, data_dir, look):
    """모든 화면과 상태를 한 바퀴 돌며 look(이름, page) 를 부른다. open_app() 은 앱을 새로 연 page(또는 frame)를 준다."""
    page = open_app()
    look("첫 화면", page)
    page.locator(".trust summary").click()
    look("안내 펼침", page)
    page.locator(".trust summary").click()
    page.locator("#benefit summary").click()
    page.locator("#benefit_top").fill("이상한 글")
    page.locator("#benefit [data-benefit=save]").click()
    page.locator("#benefit .err").wait_for()
    look("혜택 코드 못 읽음", page)
    page.locator("#benefit_top").fill("")
    for i, name in enumerate(("다른 구성 있는 상세", "", "태그 이름 상세", "품절 상세", "긴 이름 상세", "사진 없음 상세")):
        if not name:
            continue
        page.locator("#list .item").nth(i).click()
        page.locator(".detail:visible .back").wait_for()
        look(name, page)
        page.locator(".detail:visible .back").click()
    page.locator("#q").fill("없는상품")
    page.locator("#b").click()
    page.get_by_text("맞는 상품이 없어요").wait_for()
    look("빈 결과", page)
    page.locator("#c0").click()
    page.locator("#list .item").nth(4).click()
    page.locator(".detail:visible .buy").click()
    page.locator("#o_name").wait_for()
    look("받는 분 정보", page)
    page.get_by_role("button", name="인증 코드 받기").click()
    page.locator("#o_name[aria-invalid]").wait_for()
    look("받는 분 정보 빠짐", page)
    for k, v in BUYER.items():
        page.locator(f"#o_{k}").fill(v)
    page.get_by_role("button", name="인증 코드 받기").click()
    page.locator("#o_code").wait_for()
    look("코드", page)
    page.locator("#o_code").fill("00000000")
    page.get_by_text("코드가 맞지 않아요").wait_for()
    look("코드 틀림", page)
    shop.lose_next = True
    page.locator("#o_code").fill(CODE)
    page.get_by_text("만들어졌는지 확인하지 못했어요").wait_for()
    look("주문 답을 못 받음", page)
    page.locator("#o_go").click()  # 같은 주문을 코드 없이 다시 묻는다
    page.locator("#order .done").wait_for()
    look("완료", page)
    page.locator("#order .back").click()
    page.locator("#list .item").nth(0).click()
    page.locator(".detail:visible .buy").click()
    page.locator("#o_go").wait_for()
    look("코드 없이 확인", page)
    page = open_app()
    page.locator(".acard .price").nth(1).wait_for()
    look("다시 열기(결제 전)", page)
    expire_payment(data_dir)
    page = open_app()
    page.locator(".acard .buy").wait_for()
    page.locator(".acard .price").nth(1).wait_for()
    look("다시 열기", page)
    page.locator(".acard .buy").click()
    page.locator("#o_go").wait_for()
    look("다시 주문 확인", page)
    page.locator("#order .back").click()
    page.locator("[data-wipe=ask]").click()
    look("기록 지우기", page)


def expire_payment(data_dir):
    """결제 기한이 지난 뒤 다시 연 것을 흉내 낸다."""
    path = Path(data_dir) / "picks.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    for x in saved:
        if x.get("pay_until"):
            x["pay_until"] = "2026-01-01T00:00:00Z"
    path.write_text(json.dumps(saved), encoding="utf-8")


def tour(browser, url, data_dir, scheme, out, errors):
    page = new_page(browser, url, scheme, errors=errors)

    def shot(name):
        ready(page)
        page.screenshot(path=str(out / f"{name}_{scheme}.png"))

    first_order(page, shot, 2)
    page = new_page(browser, url, scheme, errors=errors)
    page.locator(".acard .price").first.wait_for()
    shot("6_다시열기_결제전")
    page.locator("#list .item").nth(4).click()
    page.locator(".detail:visible .buy").wait_for()
    ready(page)
    expire_payment(data_dir)
    page = new_page(browser, url, scheme, errors=errors)
    page.locator(".acard .buy").wait_for()
    page.locator(".acard .price").nth(1).wait_for()
    shot("7_다시열기")
    page.locator(".acard .buy").click()
    page.locator("#o_go").wait_for()
    shot("8_다시주문_확인")
    page.locator("#o_go").click()
    page.locator("#o_code").fill(CODE)
    page.locator("#order .done").wait_for()
    print(scheme, "두 번째 주문", counts(page))
    page.locator("#order .back").click()
    page.locator("#list .item").nth(0).click()
    page.locator(".detail:visible .buy").click()
    page.locator("#o_go").wait_for()
    shot("9_이어서_주문_코드없이")
    page.locator("#order .back").click()
    page.locator(".detail:visible .back").click()
    page.locator("[data-wipe=ask]").click()
    page.locator("[data-wipe=yes]").scroll_into_view_if_needed()
    shot("10_기록_지우기")

    ctx = browser.new_context(viewport={"width": 375, "height": 699}, device_scale_factor=2, has_touch=True, is_mobile=True, color_scheme=scheme)
    page = ctx.new_page()  # 실제 피클 창과 같은 틀(위 100 은 피클 단추 줄)
    page.goto(url + "pickle")
    frame = page.frame(name="app")
    frame.locator(".acard .price").first.wait_for()
    ready(frame)
    page.screenshot(path=str(out / f"11_피클틀_다시열기_{scheme}.png"))
    frame.locator("#list .item").nth(1).click()
    frame.locator(".detail:visible .buy").wait_for()
    ready(frame)
    page.screenshot(path=str(out / f"12_피클틀_상세_{scheme}.png"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--out", type=Path, default=ROOT / ".e2e-out" / "v09")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright
    errors: list[str] = []
    with sync_playwright() as p, contextlib.closing(p.chromium.launch()) as browser:
        for scheme in ("light", "dark"):
            shop = Shop(load().call_tool if a.live else None)
            with tempfile.TemporaryDirectory() as data, serve(shop, data) as url:
                tour(browser, url, data, scheme, a.out, errors)
    print("화면 오류", errors or "없음")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
