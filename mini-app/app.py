"""Buy Cosmetic 피클 미니앱 백엔드.

화면이 /api/search · /api/offer 를 부르면 buy-cosmetic.com 공개 MCP(search_offers · get_offer)를 대신 불러 결과를 줄여서 돌려준다.
v2(0.4)부터 주문서까지 만든다: 이메일 인증 코드 → create_order → 결제 화면 주소. 결제(pay_order)는 부르지 않고, 카드 값은 받지 않는다.
받는 분 정보(profile.json)는 내 피클 컴퓨터에만 저장하고, 구매자 토큰은 파일에도 화면에도 통째로 두지 않는다(최대 20분).
표준 라이브러리와 Flask 만 쓴다.
"""

import datetime
import json
import os
import re
import urllib.error
import time
import unicodedata
import urllib.request
import uuid

from flask import Flask, jsonify, request, send_from_directory

MCP_URL = "https://buy-cosmetic.com/api/mcp"
SITE = "https://buy-cosmetic.com"
UA = "buy-cosmetic-pickle-miniapp/0.9.0"
UA_SUFFIX = os.environ.get("MINIAPP_UA_SUFFIX", "").strip()
SESSION = re.compile(r"^[a-f0-9]{8}$")


def ua():
    """화면이 열릴 때 만든 무작위 세션 번호(s)를 UA 끝에 붙인다. 사람 정보가 아니고 화면을 열 때마다 바뀐다.
    바이코스메틱 서버는 UA 를 이미 기록하므로, 서버를 고치지 않고 검색부터 주문까지 한 세션으로 이어 볼 수 있다."""
    try:
        sid = request.headers.get("X-BC-Session", "")
    except RuntimeError:  # 요청 밖(시험 · 진단)
        sid = ""
    base = f"{UA} s/{sid}" if SESSION.match(sid) else UA
    return f"{base} {UA_SUFFIX}" if UA_SUFFIX else base
# 이 도구들 말고는 부르지 않는다. 결제(pay_order)는 일부러 뺐다 — 카드 값은 바이코스메틱 결제 화면에서만 받는다.
ALLOWED_TOOLS = ("search_offers", "get_offer", "request_email_verification",
                 "confirm_email_verification", "create_order")
OFFER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,127}$")

app = Flask(__name__, static_folder=None, root_path=os.path.dirname(os.path.abspath(__file__)))


class McpError(RuntimeError):
    """MCP 도구가 오류로 답했다. code 는 바이코스메틱 오류 코드(예: verification_code_invalid)."""

    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.data = data or {}


def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(MCP_URL, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "User-Agent": ua()})
    with urllib.request.urlopen(req, timeout=15) as res:
        raw = res.read().decode("utf-8")
    if raw.lstrip().startswith("event:") or "\ndata:" in raw:
        raw = [x[5:] for x in raw.splitlines() if x.startswith("data:")][-1]
    return json.loads(raw).get("result") or {}


def call_tool(name, arguments):
    if name not in ALLOWED_TOOLS:
        raise ValueError("허용하지 않은 도구")
    result = rpc("tools/call", {"name": name, "arguments": arguments})
    data = result.get("structuredContent") or json.loads(result["content"][0]["text"])
    if result.get("isError"):
        raise McpError(str(data.get("error") or data.get("code") or "error"), str(data.get("message", "오류")), data)
    return data


# ---------------------------------------------------------------- 몰 값 넘기기: 허용 목록 + 화면용 묶음(display)
# 몰 상품 응답은 정한 칸만, 정한 꼴(글자 · 수)로만 넘긴다(slim). 정하지 않은 칸은 이름이 무엇이든 넘기지 않는다.
# 재설치 없이 새 표시 값을 받는 통로는 몰 응답의 display 묶음 하나뿐이다(몰 표시 규격 v1 자리, display()).
# 몰이 바꿔 주는 글자(display · 화면 문구)는 safe_text() 값 검사를 통과해야 한다.
UNSAFE_TEXT = [re.compile(p, re.I) for p in (
    r"[^@\s]+@[^@\s]+\.[a-z]{2,}",                                     # 메일
    r"\d{9,}",                                                          # 숫자 9자 이상 연속(전화 · 계좌 · 내부 번호)
    r"(?<!\d)(?:\+?82[-.\s]?0?|0)\d{1,2}[-.\s)]\d{3,4}[-.\s]\d{4}(?!\d)",  # 전화번호 하이픈 · 점 · 칸 꼴(010-1234-5678, 02-123-4567, +82 10-…)
    r"(?<!\d)(?:\d[-\s]?){12,18}\d(?!\d)",                              # 카드 번호 꼴(숫자 13~19자)
    r"eyJ[\w-]+\.[\w-]+\.",                                             # JWT(어디에 있든, 앞뒤 공백 무시)
    r"\bbearer\b",                                                      # Authorization: Bearer …
    r"\b(?:sk|pk|rk|ghp|gho|ghu|ghs|ghr|github_pat)_\w",                # 키 접두(sk_live_ · pk_test_ · ghp_ …)
    r"\bxox[abprs]-|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{20,}",            # 슬랙 · AWS · 구글 키 꼴
    r"[?&;#][\w.-]*(?:token|key|sig|signature|session)[\w.-]*=",       # 주소 쿼리의 토큰 · 키 · 서명 · 세션
)]


def unsafe_text(s):
    """이 글자에 개인정보 · 비밀 값 꼴이 들었나."""
    return any(p.search(s) for p in UNSAFE_TEXT)


def safe_text(v, max_len):
    """앞뒤 공백을 뺀 글자가 비지 않고 max_len 이하이며 값 검사를 통과하면 그 글자, 아니면 None."""
    if not isinstance(v, str):
        return None
    v = v.strip()
    if not v or len(v) > max_len or unsafe_text(v):
        return None
    return v


def num(v):
    """수(참 · 거짓 말고, 유한한 수)만. 아니면 None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        return None
    return v


def text(v, max_len=200):
    """몰 상품 목록 글자(이름 · 브랜드 · 시각)는 글자일 때만, 길이만 자른다."""
    return v[:max_len] if isinstance(v, str) else None


# 몰이 준 상품 이름(offer_id -> 이름). 피클(모델)이 읽는 /api/last 에는 화면이 보낸 이름이 아니라 이것만 싣는다.
# 피클은 요청마다 백엔드를 새로 띄우므로 메모리가 아니라 파일에 둔다.
NAMES_MAX = 500


def plain_name(v):
    """이름에서 줄바꿈 · 제어 문자 · 보이지 않는 글자를 빼고 80자로 자른다."""
    if not isinstance(v, str):
        return ""
    v = "".join(" " if c.isspace() else c for c in v if c.isspace() or c.isprintable())
    return " ".join(v.split())[:80]


def load_names():
    try:
        d = json.load(open(NAMES_FILE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def know_names(items):
    """이번 응답에 나온 상품 이름을 기억한다(최근 것부터 NAMES_MAX 개). 저장하지 못해도 검색은 그대로 보여 준다."""
    new = {i["offer_id"]: plain_name(i["name"]) for i in items if i.get("offer_id") and plain_name(i.get("name"))}
    if not new:
        return
    names = {k: v for k, v in load_names().items() if k not in new}
    names.update(new)
    try:
        write_private(NAMES_FILE, dict(list(names.items())[-NAMES_MAX:]))
    except OSError:
        pass


DISPLAY_VERSION, DISPLAY_MAX_ROWS, DISPLAY_LABEL_MAX, DISPLAY_VALUE_MAX = 1, 8, 20, 60
# 화면용 묶음에는 링크 · 그림 · html 을 받지 않는다.
DISPLAY_NO = re.compile(r"[<>]|://|\bwww\.|\b(?:javascript|data|vbscript|file):", re.I)


def display(d):
    """몰 표시 규격 v1: {"version": 1, "rows": [{"label", "value", "emphasis"?}]} 꼴만, 최대 8줄. 꼴에 맞지 않는 칸 · 줄은 버린다."""
    if not isinstance(d, dict) or num(d.get("version")) != DISPLAY_VERSION or not isinstance(d.get("rows"), list):
        return None
    rows = []
    for r in d["rows"]:
        if not isinstance(r, dict):
            continue
        label = safe_text(r.get("label"), DISPLAY_LABEL_MAX)
        value = r.get("value")
        if num(value) is not None:
            value = None if unsafe_text(str(value)) else value
        else:
            value = safe_text(value, DISPLAY_VALUE_MAX)
        if label is None or value is None or DISPLAY_NO.search(label) or DISPLAY_NO.search(str(value)):
            continue
        row = {"label": label, "value": value}
        if isinstance(r.get("emphasis"), bool):
            row["emphasis"] = r["emphasis"]
        rows.append(row)
        if len(rows) == DISPLAY_MAX_ROWS:
            break
    return {"version": DISPLAY_VERSION, "rows": rows} if rows else None


# 화면 문구 중 몰이 바꿔 줄 수 있는 것. 몰 응답(검색 결과 맨 위 칸, 또는 tools/list 의 search_offers 도구 _meta)에
# 이 이름의 값이 있으면 화면이 그걸 쓰고, 없으면 index.html 의 기본 문구를 쓴다. 몰 쪽 이름은 아직 정해지지 않아 여기 한 곳에만 둔다.
UI_TEXT_KEYS = {"search_examples": "miniapp_search_examples",  # 낱말 목록(최대 5개, 각 20자)
                "notice": "miniapp_notice"}  # 안내 한 줄(120자)


def ui_text(src):
    """몰 응답에서 화면 문구를 고른다. 꼴이 맞지 않으면 그 칸은 비워 화면 기본값을 쓰게 한다."""
    out = {}
    if not isinstance(src, dict):
        return out
    words = src.get(UI_TEXT_KEYS["search_examples"])
    if isinstance(words, list):
        words = [w for w in (safe_text(w, 20) for w in words) if w][:5]
        if words:
            out["search_examples"] = words
    notice = safe_text(src.get(UI_TEXT_KEYS["notice"]), 120)
    if notice:
        out["notice"] = notice
    return out


SOURCES = ("oliveyoung", "coupang")  # 판매처 가격 비교에 쓰는 판매처. 판매처 주소는 넘기지 않는다(경쟁 판매처로 링크하지 않음).


def _obj(v):
    return v if isinstance(v, dict) else {}


def slim(o):
    """몰 상품 응답에서 정한 칸만, 정한 꼴(글자 · 수)로 고른다. 정하지 않은 칸은 이름 · 깊이와 상관없이 넘기지 않는다."""
    tiers = _obj(o.get("discount")).get("tiers")
    std = next((t for t in tiers if isinstance(t, dict) and t.get("tier") == "standard"), {}) if isinstance(tiers, list) else {}
    available = o.get("available")
    item = {
        "offer_id": text(o.get("offer_id"), 128),
        "name": text(o.get("name")),
        "brand": text(o.get("brand")),
        "image": text(_obj(o.get("image")).get("url"), 2048),
        "available": available if isinstance(available, bool) else None,
        "price": num(_obj(o.get("prices")).get("list")),
        "discount_percent": num(std.get("percent")),
        "discount_price": num(std.get("unit_price_minor")),
        "checked_at": text(o.get("price_checked_at"), 40),
        "link": f"{SITE}/o/{o.get('offer_id')}?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle",
    }
    if isinstance(o.get("ranks"), dict):
        item["ranks"] = {k: o["ranks"][k] for k in SOURCES if num(o["ranks"].get(k)) is not None}
    if isinstance(o.get("rating"), dict):
        item["rating"] = {k: o["rating"][k] for k in ("score", "count") if num(o["rating"].get(k)) is not None}
    volume = o.get("volume")
    if isinstance(volume, dict):
        got = (("total", num(volume.get("total"))), ("unit", safe_text(volume.get("unit"), 10)))
        item["volume"] = {k: v for k, v in got if v is not None}
    elif safe_text(volume, 30):
        item["volume"] = safe_text(volume, 30)
    if isinstance(o.get("unit_price"), dict):
        got = (("per", safe_text(o["unit_price"].get("per"), 20)), ("discounted_minor", num(o["unit_price"].get("discounted_minor"))))
        item["unit_price"] = {k: v for k, v in got if v is not None}
    sources = []
    for row in o.get("source_prices") if isinstance(o.get("source_prices"), list) else []:
        if not isinstance(row, dict) or row.get("source") not in SOURCES or row.get("available") is False:
            continue
        got = (("source", row["source"]), ("price_minor", num(row.get("price_minor"))), ("checked_at", text(row.get("checked_at"), 40)))
        sources.append({k: v for k, v in got if v is not None})
    if sources:
        item["source_prices"] = sources
    shown = display(o.get("display"))
    if shown:
        item["display"] = shown
    return item


@app.get("/api/search-options")
def search_options():
    try:
        for tool in rpc("tools/list", {}).get("tools", []):
            if tool.get("name") == "search_offers":
                lists = tool["inputSchema"]["properties"].get("list", {})
                return jsonify(coupang="coupang" in lists.get("enum", []), ui=ui_text(tool.get("_meta")))
    except (OSError, ValueError, KeyError, RuntimeError):
        # 도구 계약을 확인하지 못하면 선택 기능인 쿠팡 순위를 숨긴다.
        pass
    return jsonify(coupang=False, ui={})


@app.get("/")
def index():
    return send_from_directory(app.root_path, "index.html")


PAGE_MAX = 50


@app.get("/api/search")
def search():
    q = (request.args.get("q") or "").strip()[:200]
    try:
        args = {"q": q} if q else {}  # 낱말이 없으면 몰의 첫 목록(첫 화면)
        if request.args.get("list") == "coupang":
            args["list"] = "coupang"
        page = request.args.get("page", 1, type=int)
        if 1 < page <= PAGE_MAX:
            args["page"] = page
        data = call_tool("search_offers", args)
    except (urllib.error.URLError, RuntimeError, ValueError, KeyError) as e:
        return jsonify(ok=False, detail=f"바이코스메틱에 연결하지 못했어요 ({type(e).__name__})"), 502
    offers = [slim(o) for o in data.get("offers", []) if isinstance(o, dict)]
    know_names(offers)
    return jsonify(ok=True, query_match=data.get("query_match"), has_next=data.get("has_next") is True, ui=ui_text(data), offers=offers)


@app.get("/api/offer")
def offer():
    oid = request.args.get("id") or ""
    if not OFFER_ID.match(oid):
        return jsonify(ok=False, detail="상품 번호 형식이 아니에요"), 400
    try:
        data = call_tool("get_offer", {"offer_id": oid})
    except (urllib.error.URLError, RuntimeError, ValueError, KeyError) as e:
        return jsonify(ok=False, detail=f"바이코스메틱에 연결하지 못했어요 ({type(e).__name__})"), 502
    item = slim(data.get("offer") or data)
    know_names([item])
    return jsonify(ok=True, offer=item)


IMG_PREFIX = SITE + "/img/"
IMG_MAX = 300 * 1024
# 사진 꼴만 넘긴다(SVG 는 글자 · 스크립트를 품을 수 있어 뺀다).
IMG_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """이미지 주소가 다른 곳으로 넘기면 따라가지 않는다(받는 곳은 몰 이미지 주소 하나)."""
    def redirect_request(self, *args, **kwargs):
        return None


NO_REDIRECT = urllib.request.build_opener(_NoRedirect)


@app.get("/api/img")
def img():
    """미니앱 화면은 바깥 이미지를 직접 못 불러서, 바이코스메틱 상품 사진만 백엔드가 대신 받아 준다."""
    u = request.args.get("u", "")
    if not u.startswith(IMG_PREFIX) or ".." in u:
        return jsonify(ok=False, error="이미지 주소가 아니에요"), 400
    try:
        req = urllib.request.Request(u, headers={"User-Agent": ua()})
        with NO_REDIRECT.open(req, timeout=10) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read(IMG_MAX + 1)
    except (urllib.error.URLError, TimeoutError):
        return jsonify(ok=False, error="이미지를 받지 못했어요"), 502
    ctype = ctype.split(";")[0].strip().lower()
    if ctype not in IMG_TYPES or len(data) > IMG_MAX:
        return jsonify(ok=False, error="이미지가 아니거나 너무 커요"), 502
    return data, 200, {"Content-Type": ctype, "Cache-Control": "public, max-age=3600"}


# 피클은 저장해도 되는 폴더를 DATA_DIR 로 알려 준다(12/22 실제 피클에서 확인). 코드 폴더에 쓰면 다음 요청 때 사라진다.
DATA_DIR = os.environ.get("MINIAPP_DATA_DIR") or os.environ.get("DATA_DIR") or app.root_path
NAMES_FILE = os.path.join(DATA_DIR, "names.json")
PICKS = os.path.join(DATA_DIR, "picks.json")
VIEWS_MAX, ORDERS_MAX = 5, 3


def load_picks():
    try:
        d = json.load(open(PICKS, encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []


def is_order(x):
    return x.get("kind") == "payment"


def save_pick(item):
    """최신 먼저. 본 상품과 주문서를 따로 세어, 상품을 여러 개 구경해도 방금 만든 주문서가 밀려나지 않게 한다."""
    kept, n = [item], {True: 0, False: 0}
    n[is_order(item)] += 1
    for x in load_picks():
        same_view = not is_order(x) and not is_order(item) and x.get("offer_id") == item["offer_id"]
        if same_view or n[is_order(x)] >= (ORDERS_MAX if is_order(x) else VIEWS_MAX):
            continue
        n[is_order(x)] += 1
        kept.append(x)
    write_private(PICKS, kept)


@app.post("/api/pick")
def pick():
    """화면에서 고른 상품을 기억한다. 미니앱 화면에서 링크가 안 열릴 때 피클이 이걸 읽어 채팅으로 링크를 보낸다."""
    d = request.get_json(silent=True) or {}
    oid = str(d.get("offer_id", ""))
    if not OFFER_ID.match(oid):
        return jsonify(ok=False), 400
    item = {"offer_id": oid, "name": load_names().get(oid, ""),
            "link": f"{SITE}/o/{oid}?utm_source=pickle&utm_medium=miniapp&utm_campaign=buy-cosmetic-pickle"}
    save_pick(item)
    return jsonify(ok=True)


@app.get("/api/last")
def last_picks():
    """최근에 본 상품(최대 5개)과 만든 주문서(최대 3개, kind=payment). 최신 먼저. 피클이 사용자에게 링크를 보낼 때 쓴다."""
    return jsonify(ok=True, picks=load_picks())


@app.get("/api/again")
def again():
    """다시 열었을 때 첫 화면 위에 보일 상품: 지난 주문서(최대 2개) 먼저, 그다음 본 상품(최대 3개).
    가격은 저장하지도 넘기지도 않는다. 화면이 상품마다 /api/offer 로 지금 가격을 새로 받는다. 결제 주소도 넘기지 않는다."""
    items, seen = [], set()
    for ordered, most in ((True, 2), (False, 3)):
        n = 0
        for x in load_picks():
            oid = str(x.get("offer_id", ""))
            if is_order(x) != ordered or oid in seen or not OFFER_ID.match(oid) or n == most:
                continue
            seen.add(oid)
            n += 1
            item = {"offer_id": oid, "name": plain_name(x.get("name")) or load_names().get(oid, ""), "ordered": ordered}
            if ordered:
                item["pay_until"] = text(x.get("pay_until"), 40)
            items.append(item)
    return jsonify(ok=True, items=items)


# ---------------------------------------------------------------- 계약 확인(몰이 바뀌어도 이 판이 아직 맞나)

# 이 판이 부르는 도구와 보내는 인자. 바이코스메틱 MCP 의 tools/list 와 맞대어 본다.
# 도구가 사라졌거나, 우리가 보내는 인자가 없어졌거나, 우리가 안 보내는 인자가 새로 '필수'가 되면 이 판은 낡았다.
CONTRACT = {
    "search_offers": ("q", "page"),
    "get_offer": ("offer_id",),
    "request_email_verification": ("email", "benefit_code"),
    "confirm_email_verification": ("email", "code"),
    "create_order": ("idempotency_key", "buyer_token", "name", "phone", "email", "address1",
                     "items", "postal_code", "address2", "q_request", "benefit_code"),
}


def list_tools():
    """바이코스메틱 MCP 의 도구 목록(tools/list). 읽기만 한다."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode()
    req = urllib.request.Request(MCP_URL, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "User-Agent": ua()})
    with urllib.request.urlopen(req, timeout=15) as res:
        raw = res.read().decode("utf-8")
    if raw.lstrip().startswith("event:") or "\ndata:" in raw:
        raw = [x[5:] for x in raw.splitlines() if x.startswith("data:")][-1]
    return json.loads(raw)["result"]["tools"]


ARG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")


def check_contract(tools, contract=None):
    """tools/list 결과와 이 판의 계약을 맞대어 어긋난 점 목록을 돌려준다(빈 목록이면 맞음)."""
    contract = CONTRACT if contract is None else contract
    by = {t.get("name"): (t.get("inputSchema") or {}) for t in tools}
    problems = []
    for name, sent in contract.items():
        if name not in by:
            problems.append(f"{name}: 도구 없음")
            continue
        props = set((by[name].get("properties") or {}).keys())
        required = {str(a) for a in by[name].get("required") or []}
        for a in sent:
            if a not in props:
                problems.append(f"{name}: 보내는 인자 {a} 없어짐")
        for a in sorted(required - set(sent)):
            # 몰이 준 글자라 이름 꼴일 때만 싣는다(피클이 이 응답을 읽는다).
            problems.append(f"{name}: 새 필수 인자 {a if ARG_NAME.fullmatch(str(a)) else '(이름 꼴 아님)'}")
    return problems


COMPAT_TTL = 60 * 60
_compat = {"at": 0.0, "value": None}


def compat_status():
    """계약 확인 결과(한 시간 동안 다시 쓰는 값). 확인을 못 하면 ok 는 None(모름)."""
    if _compat["value"] is not None and time.time() - _compat["at"] < COMPAT_TTL:
        return _compat["value"]
    try:
        problems = check_contract(list_tools())
        value = {"ok": not problems, "problems": problems[:10]}
    except Exception as e:  # noqa: BLE001 — 계약 확인 실패는 '모름'이지 '낡음'이 아니다
        return {"ok": None, "problems": [], "detail": type(e).__name__}
    _compat.update(at=time.time(), value=value)
    return value


@app.get("/api/compat")
def compat():
    """화면이 열릴 때 한 번 부른다. ok 가 false 면 '최신으로 업데이트' 안내를 띄운다."""
    return jsonify(version=UA.split()[0].rsplit("/", 1)[-1], compat=compat_status())


@app.get("/api/health")
def health():
    """바깥(buy-cosmetic.com) 연결과, 이 판이 지금 몰과 맞는지(계약) 본다.
    compat.ok 가 false 면 화면이 '최신으로 업데이트해 달라'는 안내를 띄운다."""
    version = UA.split()[0].rsplit("/", 1)[-1]
    try:
        call_tool("search_offers", {"q": "선크림"})
    except Exception as e:  # noqa: BLE001 — 진단용
        return jsonify(ok=False, internet=False, version=version, detail=type(e).__name__)
    return jsonify(ok=True, internet=True, version=version, compat=compat_status())


# ---------------------------------------------------------------- v2: 주문서까지

PROFILE = os.path.join(DATA_DIR, "profile.json")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$")
# 주문 한 번(idempotency_key)마다 받은 토큰. 같은 주문의 재시도만 코드 없이 쓴다. 파일에 쓰지 않는다.
TOKENS = {}  # idempotency_key -> (buyer_token, email 소문자, 받은 시각)
TOKEN_TTL = 19 * 60
PAY_PREFIX = SITE + "/"
REQUEST_MAX = 500
# 인증한 토큰은 서버 규칙으로 20분 동안 새 코드 없이 다음 주문에도 쓸 수 있다(confirm_email_verification 도구 설명, 12/22 확인).
# 그런데 피클은 요청마다 백엔드를 새로 띄워 메모리(TOKENS)가 남지 않는다. 그래서 토큰을 두 조각으로 가른다:
# 무작위 조각은 파일(pass.json)에, 그 조각과 섞은 값은 열려 있는 화면의 메모리에만. 한쪽만으로는 토큰을 알 수 없고, 화면을 닫으면 끝난다.
PASS_FILE = os.path.join(DATA_DIR, "pass.json")


def split_token(tok):
    """토큰을 가르고 화면이 들고 있을 조각을 돌려준다. 저장하지 못하면 빈 글자(다음 주문에 코드를 다시 받을 뿐이다)."""
    data = json.dumps(tok[:2]).encode()
    pad = os.urandom(len(data))  # 인증할 때마다 새로 만들고 한 번만 쓴다
    try:
        write_private(PASS_FILE, {"half": pad.hex(), "at": tok[2]})
    except OSError:
        return ""
    return bytes(a ^ b for a, b in zip(data, pad)).hex()


def join_token(half):
    """화면이 보낸 조각과 파일의 조각을 합친다. 시간이 지났거나 맞지 않으면 None."""
    try:
        d = json.load(open(PASS_FILE, encoding="utf-8"))
        mine, theirs, at = bytes.fromhex(d["half"]), bytes.fromhex(half), float(d["at"])
        if len(mine) != len(theirs) or not 0 <= time.time() - at <= TOKEN_TTL:
            return None
        token, email = json.loads(bytes(a ^ b for a, b in zip(mine, theirs)))
        return (token, email, at) if isinstance(token, str) and isinstance(email, str) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def drop_pass():
    try:
        os.remove(PASS_FILE)
    except OSError:  # 남아도 이 조각만으로는 아무것도 못 하고, 몰이 이미 거절한 토큰이다
        pass


AUTH_ERRORS = {"email_verification_required", "authentication_required", "buyer_token_invalid", "unauthorized"}


PROFILE_FIELDS = ("name", "phone", "email", "postal_code", "address1", "address2")


def clean_profile(d):
    """받는 분 정보를 검사해 정리한다. 틀린 칸 이름 목록을 함께 돌려준다."""
    p = {k: str(d.get(k, "")).strip()[:200] for k in PROFILE_FIELDS}
    p["phone"] = re.sub(r"[\s-]", "", p["phone"])
    p["postal_code"] = re.sub(r"[\s-]", "", p["postal_code"])
    bad = []
    if not p["name"]:
        bad.append("name")
    if not re.fullmatch(r"\d{10,11}", p["phone"]):
        bad.append("phone")
    if not EMAIL.match(p["email"]) or len(p["email"]) > 254:
        bad.append("email")
    if p["postal_code"] and not re.fullmatch(r"\d{5}", p["postal_code"]):
        bad.append("postal_code")
    if not p["address1"]:
        bad.append("address1")
    return p, bad


def load_profile():
    try:
        return json.load(open(PROFILE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_private(path, data):
    """나만 읽는 파일(600)로 쓴다. 이미 있던 파일의 권한도 600으로 맞춘다."""
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"  # 다 쓴 뒤 바꿔 끼운다(동시에 읽는 요청이 반쪽 파일을 보지 않게)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def save_profile(p):
    write_private(PROFILE, p)


# ---------------------------------------------------------------- 혜택 코드(선택)
# 바이코스메틱 주소에 실린 10자 코드. 이메일 인증 요청과 주문의 benefit_code 칸에 그대로 싣는다.
# 꼴은 서버(benefit-code.ts)와 같다: I · L · O · U 를 뺀 영문 · 숫자 9자 + 확인 글자 1자(앞 9자를 32진수로 읽어 37 로 나눈 나머지).
# 코드는 요청 본문으로만 받고(주소에 실으면 접속 로그에 남는다), 오류 글에도 적지 않는다.
BENEFIT_FILE = os.path.join(DATA_DIR, "benefit.json")
BENEFIT_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
BENEFIT_TEXT_MAX = 2000
BENEFIT_HELP = "혜택 코드를 찾지 못했어요. 영문 · 숫자 10자 코드나 받은 주소를 그대로 붙여 주세요. 코드 없이도 그대로 진행돼요."
_TEN = r"(?<![0-9A-Za-z])([0-9A-Za-z]{10})(?![0-9A-Za-z])"
BENEFIT_ADDRESS = re.compile(r"(?:https?://)?((?:[0-9A-Za-z-]+\.)+[A-Za-z]{2,}(?::\d+)?)?([/?][^\s\"'<>]*)")
# 경로의 코드가 쿼리보다, promo 가 옛 이름 c 보다 먼저다(회사 결정 409).
BENEFIT_PLACES = [re.compile(p) for p in (r"^/promo/" + _TEN, r"^/(?:welcome|onboarding)/[^/?#]+/" + _TEN,  # onboarding 은 먼저 나간 옛 주소
                                         
                                          r"^[^#]*[?&]promo=" + _TEN, r"^[^#]*[?&]c=" + _TEN)]


def benefit_shape(code):
    """발급 꼴의 코드인가(알파벳 10자 + 확인 글자)."""
    if not isinstance(code, str) or len(code) != 10 or any(c not in BENEFIT_ALPHABET for c in code):
        return False
    value = 0
    for c in code[:9]:
        value = (value * 32 + BENEFIT_ALPHABET.index(c)) % 37
    return value == BENEFIT_ALPHABET.index(code[9])


def read_benefit_code(raw):
    """붙여 넣은 글에서 혜택 코드를 찾는다(코드만 · 바이코스메틱 주소 · 그 주소가 든 문장). 없으면 빈 글자."""
    if not isinstance(raw, str):
        return ""
    s = unicodedata.normalize("NFKC", raw[:BENEFIT_TEXT_MAX])
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")  # 복사할 때 딸려 온 보이지 않는 글자
    # 1. 코드만: 손으로 옮겨 적을 때 생기는 칸 · 하이픈 · 소문자 · 헷갈리는 글자(I · L → 1, O → 0)를 바로잡는다.
    typed = re.sub(r"[\s-]", "", s).upper().translate(str.maketrans("ILO", "110"))
    if benefit_shape(typed):
        return typed
    # 2. 주소 속 코드: 바이코스메틱 주소(또는 앞을 뺀 경로)만 본다.
    for host, rest in BENEFIT_ADDRESS.findall(s):
        host = host.lower().split(":")[0]
        if host and host != "buy-cosmetic.com" and not host.endswith(".buy-cosmetic.com"):
            continue
        for place in BENEFIT_PLACES:
            m = place.search(rest)
            if m and benefit_shape(m.group(1).upper()):
                return m.group(1).upper()
    # 3. 문장 속에 따로 적힌 코드("혜택 코드: …"). 도메인이 있는 주소는 이미 봤으니 뺀다.
    for word in re.findall(_TEN, BENEFIT_ADDRESS.sub(lambda m: " " if m.group(1) else m.group(0), s)):
        if benefit_shape(word.upper()) and not word.isdigit():  # 문장 속 숫자 10자리는 전화번호 · 주문 번호로 본다
            return word.upper()
    return ""


def load_benefit():
    try:
        d = json.load(open(BENEFIT_FILE, encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    code = _obj(d).get("code")
    return code if benefit_shape(code) else ""


def with_benefit(args, code):
    """혜택 코드가 있으면 도구 인자에 싣는다. 없거나 꼴이 다르면 칸 자체를 보내지 않는다."""
    return {**args, "benefit_code": code} if benefit_shape(code) else args


PROMOTION_RESULTS = ("issued", "already_issued", "ended", "paused", "not_started", "sold_out", "code_expired")
PROMOTION_NAME_MAX = 40


def moment(v):
    """시각 글자를 견줄 수 있는 값으로. 읽지 못하면 None."""
    try:
        d = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return d.timestamp() if d.tzinfo else None


def promotion_result(p):
    """인증 응답의 promotion 에서 화면에 쓸 값만. 모르는 result 나 꼴이 다른 값이면 None(아무것도 보이지 않음)."""
    p = _obj(p)
    name, result = safe_text(p.get("display_name"), PROMOTION_NAME_MAX), p.get("result")
    if not name or not name.isprintable() or not isinstance(result, str) or result not in PROMOTION_RESULTS:
        return None
    if result != "issued":
        return {"name": name, "result": result}
    percent = num(p.get("percent"))
    if percent is None or not 1 <= percent <= 99 or moment(p.get("available_until")) is None:
        return None
    return {"name": name, "result": result, "percent": percent, "available_until": text(p["available_until"], 40)}


def benefit_result(got):
    """인증 결과에서 화면에 보여 줄 것만 고른다: 프로모션 결과(promotion), 발급된 쿠폰(coupons_issued)의 율 · 기한, 화면용 묶음(display).
    아는 칸이 없거나 꼴이 다르면 None(화면은 아무것도 그리지 않는다)."""
    got, out = _obj(got), {}
    rows = got.get("coupons_issued")
    coupons, promotion = [], promotion_result(got.get("promotion"))
    if promotion:
        out["promotion"] = promotion
    twin = promotion if promotion and promotion["result"] == "issued" else None
    for row in rows if isinstance(rows, list) else []:
        percent = num(_obj(row).get("percent"))
        # 프로모션으로 받은 쿠폰은 coupons_issued 에도 실린다. 율과 기한이 같은 한 장은 프로모션 줄이 이미 알렸으니 뺀다.
        if twin and percent == twin["percent"] and moment(_obj(row).get("available_until")) == moment(twin["available_until"]):
            twin = None
            continue
        if percent is not None and 1 <= percent <= 99:
            coupons.append({"percent": percent, "available_until": text(row.get("available_until"), 40)})
    if coupons:
        out["coupons"] = coupons[:5]
    shown = display(got.get("display"))
    if shown:
        out["display"] = shown
    return out or None


@app.get("/api/benefit")
def get_benefit():
    return jsonify(ok=True, code=load_benefit())


@app.post("/api/benefit")
def put_benefit():
    """붙여 넣은 글에서 코드를 읽어 저장한다. 읽지 못하면 앞서 저장한 코드는 그대로 둔다. 바이코스메틱을 부르지 않는다."""
    code = read_benefit_code(_obj(request.get_json(silent=True)).get("text"))
    if not code:
        return jsonify(ok=False, code="benefit_unreadable", detail=BENEFIT_HELP), 400
    try:
        write_private(BENEFIT_FILE, {"code": code})
    except OSError:
        return jsonify(ok=False, code="not_saved", detail="혜택 코드를 저장하지 못했어요. 잠시 뒤 다시 넣어 주세요."), 500
    return jsonify(ok=True, code=code)


@app.post("/api/benefit/clear")
def clear_benefit():
    try:
        os.remove(BENEFIT_FILE)
    except FileNotFoundError:
        pass
    except OSError:
        return jsonify(ok=False, code="not_saved", detail="혜택 코드를 지우지 못했어요. 잠시 뒤 다시 눌러 주세요."), 500
    return jsonify(ok=True, code="")


@app.post("/api/clear")
def clear_all():
    """저장한 것을 한 번에 지운다: 받는 분 정보 · 본 상품과 주문서 기록 · 상품 이름 · 혜택 코드 · 인증 조각. 바이코스메틱을 부르지 않는다."""
    left = []
    for name, path in (("받는 분 정보", PROFILE), ("본 상품", PICKS), ("상품 이름", NAMES_FILE), ("혜택 코드", BENEFIT_FILE), ("인증 정보", PASS_FILE)):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            left.append(name)
    TOKENS.clear()
    if left:
        return jsonify(ok=False, code="not_cleared", detail="지우지 못한 정보가 있어요(" + " · ".join(left) + "). 잠시 뒤 다시 눌러 주세요."), 500
    return jsonify(ok=True)


def fail(e, status=502, **extra):
    if isinstance(e, McpError):
        return jsonify(ok=False, code=e.code, detail=str(e), **extra,
                       fields=e.data.get("fields"), retry_after_seconds=e.data.get("retry_after_seconds")), 422
    return jsonify(ok=False, code="network", detail=f"바이코스메틱에 연결하지 못했어요 ({type(e).__name__})"), status


@app.get("/api/profile")
def get_profile():
    return jsonify(ok=True, profile=load_profile())


@app.post("/api/profile")
def put_profile():
    """받는 분 정보만 내 피클 컴퓨터에 저장한다(인증 메일을 보내지 않고, 바이코스메틱을 부르지 않는다)."""
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(ok=False, code="invalid_body", detail="받는 분 정보를 확인해 주세요"), 400
    wrong = [k for k in PROFILE_FIELDS if k in d and not isinstance(d[k], str)]
    if wrong:
        return jsonify(ok=False, code="invalid_field", fields=wrong, detail="받는 분 정보를 확인해 주세요"), 400
    p, bad = clean_profile(d)
    if bad:
        return jsonify(ok=False, code="invalid_field", fields=bad, detail="받는 분 정보를 확인해 주세요"), 400
    save_profile(p)
    return jsonify(ok=True, profile=p)


@app.post("/api/verify/start")
def verify_start():
    """주문할 때마다 이메일로 8자리 코드를 받는다(바이코스메틱 구매자 토큰은 20분짜리라 저장해 둘 수 없다)."""
    d = request.get_json(silent=True) or {}
    p, bad = clean_profile(d)
    save = d.get("save", True)
    if not isinstance(save, bool):  # "false" 같은 글자를 '저장'으로 읽지 않는다
        bad.append("save")
    if bad:
        return jsonify(ok=False, code="invalid_field", fields=bad, detail="받는 분 정보를 확인해 주세요"), 400
    if save:
        save_profile(p)
    else:
        try:
            os.remove(PROFILE)
        except FileNotFoundError:
            pass
    args = with_benefit({"email": p["email"]}, load_benefit())
    try:
        call_tool("request_email_verification", args)
    except (urllib.error.URLError, OSError, McpError, ValueError, KeyError) as e:
        return fail(e)
    return jsonify(ok=True, email=p["email"], benefit_code=args.get("benefit_code", ""))


@app.post("/api/order")
def order():
    """코드 확인 → 주문서(create_order) → 결제 화면 주소. 결제는 하지 않는다."""
    d = request.get_json(silent=True) or {}
    oid = str(d.get("offer_id", ""))
    if not OFFER_ID.match(oid):
        return jsonify(ok=False, code="invalid_field", fields=["offer_id"]), 400
    p, bad = clean_profile(d.get("profile") or load_profile())
    if bad:
        return jsonify(ok=False, code="invalid_field", fields=bad, detail="받는 분 정보를 확인해 주세요"), 400
    ikey = str(d.get("idempotency_key") or "")[:100]
    if not re.fullmatch(r"[A-Za-z0-9-]{8,100}", ikey):
        ikey = str(uuid.uuid4())
    email = p["email"].lower()
    code = re.sub(r"\D", "", str(d.get("code", "")))
    for k in [k for k, t in TOKENS.items() if time.time() - t[2] > TOKEN_TTL]:
        TOKENS.pop(k, None)  # 다 된 토큰은 메모리에도 남기지 않는다
    tok = TOKENS.get(ikey) or join_token(d.get("pass"))
    seen = {}  # 이번 인증에서 받은 쿠폰 · 프로모션 결과. 주문서가 실패해도 화면에 보여 준다(인증은 이미 끝났다).
    # 코드가 오면 늘 코드로 새로 인증한다. 코드 없이 가는 길은 둘뿐이고 모두 같은 이메일 · 20분 안이다:
    # 같은 주문(같은 키)의 재시도, 그리고 방금 인증한 화면이 조각(pass)을 들고 온 주문.
    if len(code) == 8 or not tok or tok[1] != email or time.time() - tok[2] > TOKEN_TTL:
        if len(code) != 8:
            return jsonify(ok=False, code="code_required", detail="메일로 받은 8자리 코드를 넣어 주세요"), 400
        try:
            got = call_tool("confirm_email_verification", {"email": p["email"], "code": code})
            tok = (str(got["buyer_token"]), email, time.time())
        except (urllib.error.URLError, OSError, McpError, ValueError, KeyError) as e:
            return fail(e)
        TOKENS[ikey] = tok
        half = split_token(tok)
        if half:
            seen["pass"] = {"half": half, "seconds": TOKEN_TTL}
        if benefit_result(got):
            seen["benefit"] = benefit_result(got)
    asked = d.get("request")  # 주문 확인 화면의 "요청한 내용". 사용자가 비웠으면 칸을 보내지 않는다(기준가 주문)
    asked = " ".join("".join(c if c.isprintable() else " " for c in asked).split())[:REQUEST_MAX] if isinstance(asked, str) else None
    query = str(d.get("query", "")).strip()[:100]
    args = {"idempotency_key": ikey, "buyer_token": tok[0],
            "name": p["name"], "phone": p["phone"], "email": p["email"], "address1": p["address1"],
            "items": [{"offer_id": oid, "qty": 1}]}
    for k in ("postal_code", "address2"):
        if p[k]:
            args[k] = p[k]
    if asked:
        args["q_request"] = asked
    elif asked is None and query:
        args["q_request"] = f"피클 미니앱에서 '{query}'(으)로 검색해 이 상품을 골랐습니다."
    try:
        # 저장된 값이 아니라 이 주문의 인증 메일을 청할 때 보낸 코드다(화면이 들고 있다). 그 뒤에 코드를 바꾸거나 지워도
        # 인증과 주문의 코드가 갈리지 않고, 같은 주문 키로 다시 보내도 내용이 같다.
        o = call_tool("create_order", with_benefit(args, d.get("benefit_code")))
    except (urllib.error.URLError, OSError, McpError, ValueError, KeyError) as e:
        if isinstance(e, McpError) and e.code in AUTH_ERRORS:
            TOKENS.pop(ikey, None)
            drop_pass()
            seen.pop("pass", None)
        if not isinstance(e, McpError):  # 답을 못 받았을 뿐 주문은 만들어졌을 수 있다. 실패라고 말해 또 주문하게 하지 않는다.
            return jsonify(ok=False, code="order_unknown", idempotency_key=ikey, **seen), 502
        return fail(e, **seen)
    # 여기부터는 주문이 이미 만들어졌다. 응답 꼴이 달라도 오류를 내지 않는다(0.8.2 까지 total 을 묶음으로 읽다가 만들어진 주문을 실패로 보였다).
    o = _obj(o)
    total = next((v for v in (o.get("total"), _obj(o.get("quote")).get("total_minor")) if isinstance(v, int) and not isinstance(v, bool)), None)
    pay = o.get("payment_url")
    if not (isinstance(pay, str) and pay.startswith(PAY_PREFIX)):
        pay = None
    out = {"order_no": str(o.get("order_no") or ""), "status": o.get("status"), "total": total,
           "payment_due_at": o.get("payment_due_at"), "payment_url": pay,
           "summary": text(_obj(o.get("buyer_summary")).get("text"), 2000), "idempotency_key": args["idempotency_key"]}
    if out["payment_url"]:
        try:
            save_pick({"offer_id": oid, "name": load_names().get(oid, ""), "kind": "payment",
                       "order_no": out["order_no"], "link": out["payment_url"], "pay_until": text(out["payment_due_at"], 40)})
        except OSError:
            pass
    return jsonify(ok=True, order=out, **seen)
