"""Buy Cosmetic 피클 미니앱 백엔드.

화면이 /api/search · /api/offer 를 부르면 buy-cosmetic.com 공개 MCP(search_offers · get_offer)를 대신 불러 결과를 줄여서 돌려준다.
v2(0.4)부터 주문서까지 만든다: 이메일 인증 코드 → create_order → 결제 화면 주소. 결제(pay_order)는 부르지 않고, 카드 값은 받지 않는다.
받는 분 정보(profile.json)는 이 컴퓨터에만 저장하고, 구매자 토큰은 메모리에만 둔다(최대 20분).
표준 라이브러리와 Flask 만 쓴다.
"""

import json
import os
import re
import urllib.error
import time
import urllib.request
import uuid

from flask import Flask, jsonify, request, send_from_directory

MCP_URL = "https://buy-cosmetic.com/api/mcp"
SITE = "https://buy-cosmetic.com"
UA = "buy-cosmetic-pickle-miniapp/0.6"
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


def slim(o):
    tiers = (o.get("discount") or {}).get("tiers") or []
    std = next((t for t in tiers if t.get("tier") == "standard"), None)
    item = {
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

    for field, keys in (("ranks", ("oliveyoung", "coupang")), ("rating", ("score", "count")),
                        ("volume", ("total", "unit")), ("unit_price", ("per", "discounted_minor"))):
        value = o.get(field)
        if isinstance(value, dict):
            item[field] = {k: value[k] for k in keys if value.get(k) is not None}
        elif field == "volume" and isinstance(value, str):
            item[field] = value
    sources = [dict((k, row[k]) for k in ("source", "price_minor", "checked_at") if k in row)
               for row in o.get("source_prices") or [] if isinstance(row, dict) and row.get("source") in ("oliveyoung", "coupang")
               and row.get("available") is not False]
    if sources:
        item["source_prices"] = sources
    return item


@app.get("/api/search-options")
def search_options():
    try:
        for tool in rpc("tools/list", {}).get("tools", []):
            if tool.get("name") == "search_offers":
                lists = tool["inputSchema"]["properties"].get("list", {})
                return jsonify(coupang="coupang" in lists.get("enum", []))
    except (OSError, ValueError, KeyError, RuntimeError):
        # 도구 계약을 확인하지 못하면 선택 기능인 쿠팡 순위를 숨긴다.
        pass
    return jsonify(coupang=False)


@app.get("/")
def index():
    return send_from_directory(app.root_path, "index.html")


@app.get("/api/search")
def search():
    q = (request.args.get("q") or "").strip()[:200]
    if not q:
        return jsonify(ok=False, detail="찾을 낱말을 넣어 주세요"), 400
    try:
        args = {"q": q}
        if request.args.get("list") == "coupang":
            args["list"] = "coupang"
        data = call_tool("search_offers", args)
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
        req = urllib.request.Request(u, headers={"User-Agent": ua()})
        with urllib.request.urlopen(req, timeout=10) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read(IMG_MAX + 1)
    except (urllib.error.URLError, TimeoutError):
        return jsonify(ok=False, error="이미지를 받지 못했어요"), 502
    if not ctype.startswith("image/") or len(data) > IMG_MAX:
        return jsonify(ok=False, error="이미지가 아니거나 너무 커요"), 502
    return data, 200, {"Content-Type": ctype, "Cache-Control": "public, max-age=3600"}


DATA_DIR = os.environ.get("MINIAPP_DATA_DIR", app.root_path)
PICKS = os.path.join(DATA_DIR, "picks.json")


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


# ---------------------------------------------------------------- 계약 확인(몰이 바뀌어도 이 판이 아직 맞나)

# 이 판이 부르는 도구와 보내는 인자. 바이코스메틱 MCP 의 tools/list 와 맞대어 본다.
# 도구가 사라졌거나, 우리가 보내는 인자가 없어졌거나, 우리가 안 보내는 인자가 새로 '필수'가 되면 이 판은 낡았다.
CONTRACT = {
    "search_offers": ("q",),
    "get_offer": ("offer_id",),
    "request_email_verification": ("email",),
    "confirm_email_verification": ("email", "code"),
    "create_order": ("idempotency_key", "buyer_token", "name", "phone", "email", "address1",
                     "items", "postal_code", "address2", "q_request"),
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
        required = set(by[name].get("required") or [])
        for a in sent:
            if a not in props:
                problems.append(f"{name}: 보내는 인자 {a} 없어짐")
        for a in sorted(required - set(sent)):
            problems.append(f"{name}: 새 필수 인자 {a}")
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
AUTH_ERRORS = {"email_verification_required", "authentication_required", "buyer_token_invalid", "unauthorized"}


def clean_profile(d):
    """받는 분 정보를 검사해 정리한다. 틀린 칸 이름 목록을 함께 돌려준다."""
    p = {k: str(d.get(k, "")).strip()[:200] for k in ("name", "phone", "email", "postal_code", "address1", "address2")}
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
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def save_profile(p):
    write_private(PROFILE, p)


def remember(item):
    try:
        old = json.load(open(PICKS, encoding="utf-8"))
    except (OSError, ValueError):
        old = []
    write_private(PICKS, ([item] + old)[:5])


def fail(e, status=502):
    if isinstance(e, McpError):
        return jsonify(ok=False, code=e.code, detail=str(e),
                       fields=e.data.get("fields"), retry_after_seconds=e.data.get("retry_after_seconds")), 422
    return jsonify(ok=False, code="network", detail=f"바이코스메틱에 연결하지 못했어요 ({type(e).__name__})"), status


@app.get("/api/profile")
def get_profile():
    return jsonify(ok=True, profile=load_profile())


@app.post("/api/verify/start")
def verify_start():
    """주문할 때마다 이메일로 8자리 코드를 받는다(바이코스메틱 구매자 토큰은 20분짜리라 저장해 둘 수 없다)."""
    d = request.get_json(silent=True) or {}
    p, bad = clean_profile(d)
    if bad:
        return jsonify(ok=False, code="invalid_field", fields=bad, detail="받는 분 정보를 확인해 주세요"), 400
    if d.get("save", True):
        save_profile(p)
    else:
        try:
            os.remove(PROFILE)
        except FileNotFoundError:
            pass
    try:
        call_tool("request_email_verification", {"email": p["email"]})
    except (urllib.error.URLError, OSError, McpError, ValueError, KeyError) as e:
        return fail(e)
    return jsonify(ok=True, email=p["email"])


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
    tok = TOKENS.get(ikey)
    # 코드가 오면 늘 코드로 새로 인증한다. 코드 없이 쓰는 토큰은 같은 주문(같은 키 · 같은 이메일)의 재시도뿐이다.
    if len(code) == 8 or not tok or tok[1] != email or time.time() - tok[2] > TOKEN_TTL:
        if len(code) != 8:
            return jsonify(ok=False, code="code_required", detail="메일로 받은 8자리 코드를 넣어 주세요"), 400
        try:
            got = call_tool("confirm_email_verification", {"email": p["email"], "code": code})
            tok = (str(got["buyer_token"]), email, time.time())
        except (urllib.error.URLError, OSError, McpError, ValueError, KeyError) as e:
            return fail(e)
        TOKENS[ikey] = tok
    query = str(d.get("query", "")).strip()[:100]
    args = {"idempotency_key": ikey, "buyer_token": tok[0],
            "name": p["name"], "phone": p["phone"], "email": p["email"], "address1": p["address1"],
            "items": [{"offer_id": oid, "qty": 1}]}
    for k in ("postal_code", "address2"):
        if p[k]:
            args[k] = p[k]
    if query:
        args["q_request"] = f"피클 미니앱에서 '{query}'(으)로 검색해 이 상품을 골랐습니다."
    try:
        o = call_tool("create_order", args)
    except (urllib.error.URLError, OSError, McpError, ValueError, KeyError) as e:
        if isinstance(e, McpError) and e.code in AUTH_ERRORS:
            TOKENS.pop(ikey, None)
        return fail(e)
    total = (o.get("total") or {}).get("amount_minor")
    if total is None:
        total = (o.get("quote") or {}).get("total_minor")
    if not isinstance(total, int) or isinstance(total, bool):
        total = None
    pay = o.get("payment_url")
    if not (isinstance(pay, str) and pay.startswith(PAY_PREFIX)):
        pay = None
    out = {"order_no": str(o.get("order_no") or ""), "status": o.get("status"), "total": total,
           "payment_due_at": o.get("payment_due_at"), "payment_url": pay,
           "summary": (o.get("buyer_summary") or {}).get("text"), "idempotency_key": args["idempotency_key"]}
    if out["payment_url"]:
        remember({"offer_id": oid, "name": str(d.get("name", ""))[:200], "kind": "payment",
                  "order_no": out["order_no"], "link": out["payment_url"]})
    return jsonify(ok=True, order=out)
