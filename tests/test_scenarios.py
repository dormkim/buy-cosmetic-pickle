"""시나리오 행렬(scripts/scenarios.py)을 가짜 몰로 돌려 상태 판정을 본다(네트워크 없음)."""
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("scn", ROOT / "scripts" / "scenarios.py")
scn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scn)
TOOLS = json.loads((ROOT / "tests" / "fixtures" / "mcp_tools_20261222.json").read_text(encoding="utf-8"))
OFFER = {"offer_id": "A1-001", "name": "세럼", "available": True, "prices": {"list": 20000},
         "discount": {"tiers": [{"tier": "standard", "percent": 10, "unit_price_minor": 18000}]}}


def app_with(offers_for, offer_extra=None):
    m = scn.load_app()

    def fake(name, args):
        if name == "search_offers":
            return {"ok": True, "offers": offers_for(args.get("q", ""))}
        if name == "get_offer":
            return {**OFFER, **(offer_extra or {})}
        raise AssertionError(name)

    m.call_tool = fake
    m.list_tools = lambda: TOOLS
    return m


def by_id(res):
    return {r["id"]: r["status"] for r in res}


def test_placeholder_words_come_from_screen():
    assert scn.placeholder_words()[:2] == ["선크림", "토리든"]


def test_all_good_shop():
    st = by_id(scn.run(app_with(lambda q: [] if "zzqx" in q else [OFFER])))
    assert st["C1"] == "pass" and st["S1"] == "pass" and st["O1"] == "pass"
    assert st["M1"] == "pending" and st["P1"] == "skip"
    assert "fail" not in st.values()


def test_empty_example_word_is_warn_not_fail():
    st = by_id(scn.run(app_with(lambda q: [] if q in ("수분크림",) or "zzqx" in q else [OFFER])))
    assert st["S3"] == "warn" and "fail" not in st.values()


def test_compare_fields_on_shop_but_not_in_miniapp_is_fail():
    extra = {"ranks": {}, "source_prices": {}, "unit_price": {}, "rating": {}}
    st = by_id(scn.run(app_with(lambda q: [OFFER], extra)))
    assert st["M1"] == "fail"


def test_missing_price_is_fail():
    bad = {**OFFER, "prices": {}}
    st = by_id(scn.run(app_with(lambda q: [bad])))
    assert st["S1"] == "fail"


def test_contract_unknown_is_skip_not_fail():
    m = app_with(lambda q: [OFFER])

    def boom():
        raise OSError("down")

    m.list_tools = boom
    st = by_id(scn.run(m))
    assert st["C1"] == "skip" and "fail" not in st.values()


def test_missing_discount_is_fail():
    st = by_id(scn.run(app_with(lambda q: [OFFER], {"discount": {}})))
    assert st["O2"] == "fail"


def test_tools_list_is_fetched_once_and_failure_stays_consistent():
    m = app_with(lambda q: [OFFER])
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("down")
        return TOOLS

    m.list_tools = flaky
    m = scn.pin_tools(m)
    st = by_id(scn.run(m))
    assert len(calls) == 1 and st["C1"] == "skip"


def test_unavailable_offer_without_discount_is_not_judged():
    st = by_id(scn.run(app_with(lambda q: [OFFER], {"available": False, "discount": {}})))
    assert st["O2"] == "skip"


def test_get_offer_failure_does_not_break_the_matrix():
    m = app_with(lambda q: [OFFER])
    real = m.call_tool
    n = {"get_offer": 0}

    def flaky(name, args):
        if name == "get_offer":
            n["get_offer"] += 1
            if n["get_offer"] == 2:  # 화면용 첫 호출은 되고, 비교값 확인 호출만 끊김
                raise OSError("reset")
        return real(name, args)

    m.call_tool = flaky
    st = by_id(scn.run(m))
    assert st["M1"] == "skip" and st["O2"] == "pass" and st["P1"] == "skip"


def test_missing_available_field_without_discount_is_fail():
    no_av = {k: v for k, v in OFFER.items() if k != "available"}
    m = app_with(lambda q: [OFFER])
    real = m.call_tool
    m.call_tool = lambda n, a: {**no_av, "discount": {}} if n == "get_offer" else real(n, a)
    assert by_id(scn.run(m))["O2"] == "fail"
