"""전 · 후 화면 캡처(밝은 · 어두운, 390px). 백엔드 없이 fixture 값을 브라우저 안에서 돌려줘 네트워크를 쓰지 않는다.

    python3 tests/e2e/capture.py            # before = git show 67bafa3:mini-app/index.html, after = 지금 파일
    python3 tests/e2e/capture.py --before-rev 67bafa3 --out .e2e-out

결과: <out>/before_light.png · before_dark.png · after_light.png · after_dark.png
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://miniapp.test/"
OFFERS = [
    {"offer_id": "A1-001", "name": "다이브인 마일드 선크림 SPF50+ 60ml", "brand": "토리든", "image": None, "available": True,
     "price": 28000, "discount_percent": 10, "discount_price": 25200, "checked_at": "2026-12-22T00:00:00Z",
     "ranks": {"oliveyoung": 2, "coupang": 5}, "rating": {"score": 4.7, "count": 1283}, "volume": {"total": 60, "unit": "ml"},
     "unit_price": {"per": "10ml", "discounted_minor": 4200},
     "source_prices": [{"source": "oliveyoung", "price_minor": 26600, "checked_at": "2026-12-22T00:00:00Z"},
                       {"source": "coupang", "price_minor": 25900, "checked_at": "2026-12-22T00:00:00Z"}],
     "link": "https://buy-cosmetic.com/o/A1-001?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle"},
    {"offer_id": "A2-002", "name": "시카 데일리 선크림 50ml", "brand": "마데카", "image": None, "available": True,
     "price": 22000, "discount_percent": 10, "discount_price": 19800, "checked_at": "2026-12-22T00:00:00Z",
     "link": "https://buy-cosmetic.com/o/A2-002?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle"},
    {"offer_id": "A3-003", "name": "톤업 선크림 50ml", "brand": "라운드랩", "image": None, "available": False,
     "price": 19000, "link": "https://buy-cosmetic.com/o/A3-003?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle"},
]


def fake_api(route) -> None:
    url = route.request.url
    if "api/search-options" in url:
        body = {"coupang": True, "ui": {}}
    elif "api/search" in url:
        body = {"ok": True, "query_match": "all", "ui": {}, "offers": OFFERS}
    elif "api/compat" in url:
        body = {"version": "x", "compat": {"ok": True, "problems": []}}
    else:
        body = {"ok": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))


def shoot(browser, html: str, scheme: str, path: Path) -> None:
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme, device_scale_factor=2)
    page = ctx.new_page()
    page.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
               if r.request.url == ORIGIN else fake_api(r) if "/api/" in r.request.url else r.abort())
    page.goto(ORIGIN)
    page.fill("#q", "선크림")
    page.click("#b")
    page.wait_for_selector("#list li")
    page.screenshot(path=str(path), full_page=True)
    ctx.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before-rev", default="67bafa3")
    ap.add_argument("--out", type=Path, default=ROOT / ".e2e-out")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    before = subprocess.check_output(["git", "show", f"{a.before_rev}:mini-app/index.html"], cwd=ROOT, text=True)
    after = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for name, html in (("before", before), ("after", after)):
                for scheme in ("light", "dark"):
                    shoot(browser, html, scheme, a.out / f"{name}_{scheme}.png")
                    print(a.out / f"{name}_{scheme}.png")
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
