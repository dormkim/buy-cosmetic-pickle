"""Buy Cosmetic 피클 미니앱 백엔드(읽기 전용).

화면이 /api/search · /api/offer 를 부르면 buy-cosmetic.com 공개 MCP(search_offers · get_offer)를 대신 불러 결과를 줄여서 돌려준다.
주문 · 결제 · 이메일 인증 도구는 부르지 않는다. 사용자 정보도 저장하지 않는다.
표준 라이브러리와 Flask 만 쓴다.
"""

import json
import os
import re
import urllib.error
import urllib.request

from flask import Flask, jsonify, request, send_from_directory

MCP_URL = "https://buy-cosmetic.com/api/mcp"
SITE = "https://buy-cosmetic.com"
UA = "buy-cosmetic-pickle-miniapp/0.2"
ALLOWED_TOOLS = ("search_offers", "get_offer")  # 이 두 개 말고는 부르지 않는다
OFFER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,127}$")

app = Flask(__name__, static_folder=None)


def call_tool(name, arguments):
    if name not in ALLOWED_TOOLS:
        raise ValueError("허용하지 않은 도구")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}).encode()
    req = urllib.request.Request(MCP_URL, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as res:
        raw = res.read().decode("utf-8")
    if raw.lstrip().startswith("event:") or "\ndata:" in raw:
        raw = [x[5:] for x in raw.splitlines() if x.startswith("data:")][-1]
    result = json.loads(raw).get("result") or {}
    data = result.get("structuredContent") or json.loads(result["content"][0]["text"])
    if result.get("isError"):
        raise RuntimeError(data.get("message", "오류"))
    return data


def slim(o):
    tiers = (o.get("discount") or {}).get("tiers") or []
    std = next((t for t in tiers if t.get("tier") == "standard"), None)
    return {
        "offer_id": o.get("offer_id"),
        "name": o.get("name"),
        "brand": o.get("brand"),
        "image": (o.get("image") or {}).get("url"),
        "available": o.get("available"),
        "price": (o.get("prices") or {}).get("list"),
        "discount_percent": std and std.get("percent"),
        "discount_price": std and std.get("unit_price_minor"),
        "checked_at": o.get("price_checked_at"),
        "link": f"{SITE}/o/{o.get('offer_id')}?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle",
    }


@app.get("/")
def index():
    return send_from_directory(app.root_path, "index.html")


@app.get("/api/search")
def search():
    q = (request.args.get("q") or "").strip()[:200]
    if not q:
        return jsonify(ok=False, detail="찾을 낱말을 넣어 주세요"), 400
    try:
        data = call_tool("search_offers", {"q": q})
    except (urllib.error.URLError, RuntimeError, ValueError, KeyError) as e:
        return jsonify(ok=False, detail=f"바이코스메틱에 연결하지 못했어요 ({type(e).__name__})"), 502
    return jsonify(ok=True, query_match=data.get("query_match"),
                   offers=[slim(o) for o in data.get("offers", [])])


@app.get("/api/offer")
def offer():
    oid = request.args.get("id") or ""
    if not OFFER_ID.match(oid):
        return jsonify(ok=False, detail="상품 번호 형식이 아니에요"), 400
    try:
        data = call_tool("get_offer", {"offer_id": oid})
    except (urllib.error.URLError, RuntimeError, ValueError, KeyError) as e:
        return jsonify(ok=False, detail=f"바이코스메틱에 연결하지 못했어요 ({type(e).__name__})"), 502
    return jsonify(ok=True, offer=slim(data.get("offer") or data))


IMG_PREFIX = SITE + "/img/"
IMG_MAX = 300 * 1024


@app.get("/api/img")
def img():
    """미니앱 화면은 바깥 이미지를 직접 못 불러서, 바이코스메틱 상품 사진만 백엔드가 대신 받아 준다."""
    u = request.args.get("u", "")
    if not u.startswith(IMG_PREFIX) or ".." in u:
        return jsonify(ok=False, error="이미지 주소가 아니에요"), 400
    try:
        req = urllib.request.Request(u, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read(IMG_MAX + 1)
    except (urllib.error.URLError, TimeoutError):
        return jsonify(ok=False, error="이미지를 받지 못했어요"), 502
    if not ctype.startswith("image/") or len(data) > IMG_MAX:
        return jsonify(ok=False, error="이미지가 아니거나 너무 커요"), 502
    return data, 200, {"Content-Type": ctype, "Cache-Control": "public, max-age=3600"}


PICKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "picks.json")


@app.post("/api/pick")
def pick():
    """화면에서 고른 상품을 기억한다. 미니앱 화면에서 링크가 안 열릴 때 피클이 이걸 읽어 채팅으로 링크를 보낸다."""
    d = request.get_json(silent=True) or {}
    oid = str(d.get("offer_id", ""))
    if not OFFER_ID.match(oid):
        return jsonify(ok=False), 400
    item = {"offer_id": oid, "name": str(d.get("name", ""))[:200],
            "link": f"{SITE}/o/{oid}?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle"}
    try:
        old = json.load(open(PICKS, encoding="utf-8"))
    except (OSError, ValueError):
        old = []
    json.dump(([item] + [x for x in old if x.get("offer_id") != oid])[:5], open(PICKS, "w", encoding="utf-8"), ensure_ascii=False)
    return jsonify(ok=True)


@app.get("/api/last")
def last_picks():
    """최근에 고른 상품(최대 5개, 최신 먼저). 피클이 사용자에게 링크를 보낼 때 쓴다."""
    try:
        return jsonify(ok=True, picks=json.load(open(PICKS, encoding="utf-8")))
    except (OSError, ValueError):
        return jsonify(ok=True, picks=[])


@app.get("/api/health")
def health():
    """바깥(buy-cosmetic.com) 연결이 되는지 본다. 받은 앱 · 스토어판의 인터넷 제한을 확인하는 데 쓴다."""
    try:
        call_tool("search_offers", {"q": "선크림"})
        return jsonify(ok=True, internet=True)
    except Exception as e:  # noqa: BLE001 — 진단용
        return jsonify(ok=False, internet=False, detail=type(e).__name__)
