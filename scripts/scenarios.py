#!/usr/bin/env python3
"""운영 buy-cosmetic.com 에 대고 미니앱 시나리오 행렬을 돌린다(읽기만, 주문 · 결제 없음).

미니앱 백엔드(mini-app/app.py)를 그대로 불러 Flask 시험 클라이언트로 화면과 같은 요청을 보낸다.
요청 UA 끝에 ' ci-watch' 를 붙여 운영 로그에서 손님과 섞이지 않게 한다.

    python3 scripts/scenarios.py --out result.json

상태: pass(됨) · fail(깨짐) · warn(돌지만 손님이 빈 화면을 봄) · pending(몰에 아직 없음) · skip(비밀 값이 없거나 확인 못 함 = 모름)
종료 코드: fail 이 하나라도 있으면 1.
"""
import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPARE_FIELDS = ("ranks", "source_prices", "unit_price", "rating")  # 몰 MCP 비교값 칸


def load_app():
    os.environ.setdefault("MINIAPP_DATA_DIR", tempfile.mkdtemp(prefix="bc-miniapp-"))  # 앱 폴더에 파일을 남기지 않는다
    spec = importlib.util.spec_from_file_location("bc_app_watch", ROOT / "mini-app" / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.UA = m.UA + " ci-watch"
    return m


def placeholder_words():
    """화면 검색창 예시(placeholder)에 적힌 낱말. 손님이 가장 먼저 쳐 볼 말이라 늘 결과가 있어야 한다."""
    import re
    html = (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")
    m = re.search(r'placeholder="예:\s*([^"]+)"', html)
    return [w.strip() for w in m.group(1).split(",") if w.strip()][:5] if m else ["선크림"]


def category_words():
    """첫 화면 종류 단추에 적힌 낱말. 누르면 몰 검색에 그대로 보내므로 결과가 있어야 한다."""
    return [w for w in re.findall(r'data-cat="([^"]*)"', (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8")) if w]


def pin_tools(m):
    """도구 목록은 한 실행에 한 번만 받는다. 도구 지문 · 계약(C1) · health 가 같은 답을 보게 한다(실패도 같은 실패)."""
    real = m.list_tools
    try:
        got, err = real(), None
    except Exception as e:  # noqa: BLE001
        got, err = None, e

    def pinned():
        if err is not None:
            raise err
        return got

    m.list_tools = pinned
    return m


def tools_summary(tools):
    out = {}
    for t in tools:
        s = t.get("inputSchema") or {}
        out[t["name"]] = {"args": sorted((s.get("properties") or {}).keys()), "required": sorted(s.get("required") or [])}
    digest = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:12]
    return out, digest


def run(m):
    c = m.app.test_client()
    res = []

    def add(sid, name, status, detail=""):
        res.append({"id": sid, "name": name, "status": status, "detail": detail})

    h = c.get("/api/health").get_json() or {}
    add("H1", "바깥 연결(health)", "pass" if h.get("internet") else "fail", json.dumps(h, ensure_ascii=False)[:200])

    comp = (c.get("/api/compat").get_json() or {}).get("compat") or {}
    ok = comp.get("ok")
    add("C1", "이 판과 몰 도구 계약", "pass" if ok is True else "fail" if ok is False else "skip",
        "; ".join(comp.get("problems") or []) or ("확인 못 함(모름) " + comp.get("detail", "") if ok is None else ""))

    first = None
    for i, q in enumerate(placeholder_words(), 1):
        r = c.get("/api/search", query_string={"q": q})
        d = r.get_json() or {}
        offers = d.get("offers") or []
        bad = [o.get("offer_id") for o in offers if o.get("available") and not isinstance(o.get("price"), int)]
        if r.status_code != 200 or not d.get("ok") or bad:
            status = "fail"
        else:
            status = "pass" if offers else "warn"  # 화면 예시 낱말인데 결과 0개면 손님이 처음부터 빈 화면을 본다
        add(f"S{i}", f"화면 예시 검색 '{q}'", status, f"{len(offers)}개" + (f", 가격 없음 {bad[:3]}" if bad else ""))
        if first is None and offers:
            first = next((o for o in offers if o.get("available")), offers[0])

    empty, down = [], []
    for w in category_words():
        r = c.get("/api/search", query_string={"q": w})
        (down if r.status_code != 200 else empty if not (r.get_json() or {}).get("offers") else []).append(w)
    add("K1", "종류 단추마다 상품이 있나", "fail" if down else "warn" if empty else "pass", f"연결 실패 {down} · 0개 {empty}" if down or empty else f"{len(category_words())}개 모두 있음")

    r = c.get("/api/search", query_string={"q": "zzqx없는상품이름"})
    d = r.get_json() or {}
    add("S8", "없는 상품 검색", "pass" if r.status_code == 200 and d.get("ok") else "fail", f"{len(d.get('offers') or [])}개")
    r = c.get("/api/search?q=")
    n = len((r.get_json() or {}).get("offers") or [])
    # 첫 화면은 낱말 없이 몰의 첫 목록을 그린다. 0개면 처음 여는 사람이 빈 화면을 본다.
    add("S9", "첫 화면 목록(낱말 없음)", "fail" if r.status_code != 200 else "pass" if n else "warn", f"{n}개")
    written = set(re.findall(r'<a href="(https://[^"]+)"></a>', (ROOT / "mini-app" / "index.html").read_text(encoding="utf-8").replace("&amp;", "&")))
    shown = [o.get("link") for o in (c.get("/api/search?q=").get_json() or {}).get("offers") or []]
    miss = [u for u in shown if u not in written]
    # 파일에 없는 상품은 피클이 링크를 열지 않는다(피클에게 받기 단추로 대신). 많이 쌓이면 make_links.py 로 새 버전을 낸다.
    add("L1", "첫 화면 상품 주소가 파일에 있나", "warn" if len(miss) * 5 > len(shown) else "pass", f"{len(shown) - len(miss)}/{len(shown)}")
    add("S10", "틀린 상품 번호는 막음", "pass" if c.get("/api/offer?id=../x").status_code == 400 else "fail")

    if first:
        r = c.get("/api/offer", query_string={"id": first["offer_id"]})
        d = (r.get_json() or {}).get("offer") or {}
        ok = r.status_code == 200 and d.get("offer_id") == first["offer_id"]
        add("O1", "상품 하나 보기", "pass" if ok else "fail", f"{first['offer_id']} 가격 {d.get('price')}")
        try:
            raw = m.call_tool("get_offer", {"offer_id": first["offer_id"]})
            raw = raw.get("offer") or raw
        except Exception as e:  # noqa: BLE001 — 한 번 실패로 행렬 전체가 끊기지 않게(결과 파일은 늘 남긴다)
            raw = None
            add("M1", "MCP 비교값이 몰에 있나", "skip", f"확인 못 함(모름) {type(e).__name__}")
        have = [f for f in COMPARE_FIELDS if f in raw] if raw is not None else None
        if have == []:
            add("M1", "MCP 비교값(순위 · 판매처 가격 · 10ml당 · 별점)이 몰에 있나", "pending", "몰에 아직 없음(몰 배포 전)")
        elif have:
            shown = [f for f in have if f in d]
            add("M1", "MCP 비교값이 미니앱 화면까지 오나", "pass" if len(shown) == len(have) else "fail",
                f"몰에 {have}, 미니앱 응답에 {shown}")
        # 요청한 내용을 적은 주문의 10% 할인은 지금 운영 몰의 약속이다. 살 수 있는 상품에 없으면 '아직 없음'이 아니라 깨짐.
        # 살 수 없는 상품(available=false)에는 몰이 할인을 싣지 않는다(get_offer 설명) → 판단하지 않음.
        # 0% 도 깨짐으로 본다: 몰 약속은 standard 10% 라 0 이면 할인이 빠진 것과 같다.
        o2 = "pass" if d.get("discount_percent") else "skip" if d.get("available") is False else "fail"
        add("O2", "할인 근거(standard 할인)가 실리나", o2,
            f"{d.get('discount_percent')}% → {d.get('discount_price')}")
    else:
        add("O1", "상품 하나 보기", "fail", "검색 결과가 없어 못 봄")

    add("P1", "주문서 → 결제 화면 열림", "skip",
        "이메일 인증 코드가 필요해 비밀 값 없이 못 감(issue_buyer_credential 토큰은 create_order 가 401 email_verification_required)")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    m = load_app()
    m = pin_tools(m)
    try:
        tools, digest = tools_summary(m.list_tools())
    except Exception as e:  # noqa: BLE001
        tools, digest = {}, f"error:{type(e).__name__}"
    out = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "version": m.UA.split()[0].rsplit("/", 1)[-1], "tools_digest": digest, "tools": tools,
           "results": run(m)}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.out:
        pathlib.Path(a.out).write_text(text, encoding="utf-8")
    for r in out["results"]:
        print(f"{r['status']:7} {r['id']} {r['name']} {r['detail']}")
    return 1 if any(r["status"] == "fail" for r in out["results"]) else 0


if __name__ == "__main__":
    sys.exit(main())
