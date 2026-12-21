"""Playwright smoke runner for the pickle mini-app, without requiring pickle."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import tempfile
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
APP_DIR = ROOT / "mini-app"
DEFAULT_ARTIFACT_ROOT = ROOT / ".e2e-out"


@dataclass
class RunLog:
    started: float = field(default_factory=time.monotonic)
    steps: list[dict[str, Any]] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    failed_stage: str | None = None

    def step(self, name: str, ok: bool, detail: str = "", elapsed: float = 0.0) -> None:
        self.steps.append({"name": name, "ok": ok, "detail": detail, "elapsed": round(elapsed, 3)})
        if not ok and self.failed_stage is None:
            self.failed_stage = name


def choose_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_backend(port: int, data_dir: str) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["MINIAPP_UA_SUFFIX"] = "e2e"
    env["MINIAPP_DATA_DIR"] = data_dir
    command = [sys.executable, "-m", "flask", "--app", "app", "run",
               "--host", "127.0.0.1", "--port", str(port)]
    return subprocess.Popen(command, cwd=APP_DIR, env=env, text=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def wait_for_backend(port: int, process: subprocess.Popen[str], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("백엔드가 시작 전에 종료됐어요")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError("백엔드가 준비되지 않았어요")


def stop_backend(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def text_contains(page: Any, text: str) -> bool:
    return page.get_by_text(text, exact=False).count() > 0


WRITE_PATHS = ("/api/verify/", "/api/order")


def block_writes(page: Any, hits: list[str]) -> None:
    """기본 실행: 인증 메일 · 주문서를 만드는 백엔드 경로를 브라우저에서 끊고 부른 주소를 hits 에 적는다."""
    def handle(route: Any) -> None:
        hits.append(route.request.url)
        route.abort()
    for path in WRITE_PATHS:
        page.route(f"**{path}**", handle)


def read_mail_code() -> str:
    """실행 중 도착한 메일을 확인한 사람이 현재 코드를 입력한다."""
    if not sys.stdin.isatty():
        reason = "이번 인증 메일의 코드를 입력할 터미널이 없어 멈춰요"
        print(reason, file=sys.stderr)
        raise RuntimeError(reason)
    code = getpass.getpass("이번 인증 메일의 8자리 코드 (없으면 Enter): ").strip()
    if not re.fullmatch(r"[0-9]{8}", code):
        reason = "이번 인증 메일의 8자리 코드를 받지 못해 멈춰요"
        print(reason, file=sys.stderr)
        raise RuntimeError(reason)
    return code


def run_theme(browser: Any, base_url: str, color_scheme: str, out_dir: Path,
              order: bool, log: RunLog) -> None:
    probe = browser.new_page()
    try:
        user_agent = str(probe.evaluate("navigator.userAgent")) + " e2e"
    finally:
        probe.close()
    context = browser.new_context(user_agent=user_agent, viewport={"width": 390, "height": 844},
                                  has_touch=True, is_mobile=True, color_scheme=color_scheme)
    page = context.new_page()
    page.add_init_script("""const openWindow = window.open.bind(window);
        window.open = (url, ...args) => {
            const target = new URL(url, location.href);
            target.searchParams.set('utm_source', 'pickle-e2e');
            return openWindow(target.href, ...args);
        };""")
    page_errors: list[str] = []
    page.on("console", lambda message: page_errors.append(message.text) if message.type == "error" else None)
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    prefix = color_scheme
    write_hits: list[str] = []
    if not order:
        block_writes(page, write_hits)

    step_number = 0

    def timed(name: str, action: Any) -> None:
        nonlocal step_number
        step_number += 1
        started = time.monotonic()
        try:
            detail = action() or ""
            page.screenshot(path=str(out_dir / f"{prefix}-{step_number:02d}.png"), full_page=True)
            log.step(f"{prefix}: {name}", True, str(detail), time.monotonic() - started)
        except Exception as exc:  # noqa: BLE001 - report the failing browser stage
            page.screenshot(path=str(out_dir / f"{prefix}-{step_number:02d}-failure.png"), full_page=True)
            log.step(f"{prefix}: {name}", False, f"{type(exc).__name__}: {exc}", time.monotonic() - started)

    try:
        timed("A 첫 화면", lambda: (page.goto(base_url, wait_until="networkidle"),
                                    all(text_contains(page, item) for item in ("주문서까지만", "카드 정보를", "buy-cosmetic.com")))[1]
             or (_ for _ in ()).throw(AssertionError("신뢰 문장이 모두 보이지 않아요")))

        def search() -> str:
            page.locator("#q").fill("선크림")
            page.locator("#f").get_by_role("button", name="찾기").click()
            page.locator("#list li").first.wait_for(state="visible", timeout=15000)
            photo = page.locator("#list img[src*='api/img']").first
            photo.scroll_into_view_if_needed(timeout=15000)
            page.wait_for_function("img => img.complete", arg=photo.element_handle(), timeout=15000)
            if not photo.evaluate("img => img.naturalWidth > 0"):
                raise AssertionError("상품 사진을 불러오지 못했어요")
            if not text_contains(page, "원"):
                raise AssertionError("가격이 보이지 않아요")
            return f"결과 {page.locator('#list li').count()}개"
        timed("B 검색", search)

        def choose() -> str:
            page.locator("#list .buy").first.click()
            page.locator("#order").wait_for(state="visible")
            if not text_contains(page, "주문서 만들기"):
                raise AssertionError("주문서 화면이 열리지 않아요")
            comparison = page.locator("#list li").get_by_text(
                re.compile(r"(올영|쿠팡) [\d,]+(원|위)|10ml당|★ [\d.]")
            ).count() > 0
            return "비교 값 표시" if comparison else "비교 값 없음"
        timed("C 상품 선택", choose)

        def links() -> str:
            page.locator("#order").locator("button", has_text="닫기").click()
            page.locator("#list .go").first.click()
            page.locator("#list .open").first.wait_for(state="visible")
            buttons = page.locator("#list .open").first.get_by_role("button")
            if buttons.count() != 2:
                raise AssertionError("링크 대비책 버튼이 없어요")
            buttons.nth(0).click()
            return "주소 복사·이 화면에서 열기 버튼 확인"
        timed("D 링크 대비책", links)

        def order_form() -> str:
            page.locator("#list .buy").first.click()
            page.locator("#order").wait_for(state="visible")
            if page.locator("#o_email").count() != 1 or page.locator("#o_address1").count() != 1:
                raise AssertionError("정보 입력 폼이 보이지 않아요")
            page.locator("#o_save").uncheck()
            if not order:
                return "기본 실행은 정보 입력 폼에서 중단"
            profile = {
                "name": os.environ.get("MINIAPP_TEST_NAME", ""),
                "phone": os.environ.get("MINIAPP_TEST_PHONE", ""),
                "email": os.environ.get("MINIAPP_TEST_EMAIL", ""),
                "postal_code": os.environ.get("MINIAPP_TEST_POSTAL_CODE", ""),
                "address1": os.environ.get("MINIAPP_TEST_ADDRESS1", ""),
                "address2": os.environ.get("MINIAPP_TEST_ADDRESS2", ""),
            }
            if not all(profile[k] for k in ("name", "email", "phone", "address1")):
                raise RuntimeError("--order에는 MINIAPP_TEST_* 입력 환경 변수가 필요해요")
            for key, value in profile.items():
                page.locator(f"#o_{key}").fill(value)
            page.get_by_role("button", name="인증 코드 받기").click()
            page.locator("#o_code").wait_for(state="visible")
            page.locator("#o_code").fill(read_mail_code())
            page.get_by_role("button", name="주문서 만들기").click()
            page.locator("#order .done").wait_for(state="visible", timeout=15000)
            return "--order 인증·주문서 생성까지 실행"
        timed("E 주문 화면", order_form)
        if write_hits:
            log.step(f"{prefix}: 쓰기 경로 막힘", False, f"기본 실행에서 쓰기 경로를 불렀어요: {len(write_hits)}번", 0)

        page.screenshot(path=str(out_dir / f"{prefix}-final.png"), full_page=True)
    finally:
        log.console_errors.extend(f"{prefix}: {error}" for error in page_errors)
        context.close()


def write_report(path: Path, port: int, log: RunLog, process: subprocess.Popen[str]) -> None:
    lines = ["# 미니앱 E2E 실행 보고서", "", f"- 실행 시간: {datetime.now().astimezone().isoformat(timespec='seconds')}",
             f"- 포트: {port}", f"- 백엔드 PID: {process.pid}",
             f"- 총 걸린 시간: {time.monotonic() - log.started:.3f}초", f"- 실패 단계: {log.failed_stage or '없음'}", "",
             "## 단계"]
    lines.extend(f"- [{'통과' if s['ok'] else '실패'}] {s['name']} · {s['elapsed']}초 · {s['detail']}" for s in log.steps)
    lines.extend(["", "## 콘솔 오류"])
    lines.extend([f"- {error}" for error in log.console_errors] or ["- 없음"])
    lines.extend(["", "## 운영 경계", "- 기본 실행은 인증 코드 요청과 주문 도구를 호출하지 않고 정보 입력 폼에서 멈춤", "- `--order` 실행은 환경 변수의 값을 화면에만 사용하며 보고서에 저장하지 않음"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order", action="store_true", help="환경 변수의 시험 정보로 인증·주문 단계까지 실행")
    parser.add_argument("--artifact-root", type=Path, default=DEFAULT_ARTIFACT_ROOT)
    args = parser.parse_args(argv)
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H%M%S")
    out_dir = args.artifact_root / stamp
    out_dir.mkdir(parents=True, exist_ok=False)
    log = RunLog()
    port = choose_port()
    with tempfile.TemporaryDirectory() as data_dir:
        process = start_backend(port, data_dir)
        try:
            wait_for_backend(port, process)
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                try:
                    for scheme in (("light",) if args.order else ("light", "dark")):
                        run_theme(browser, f"http://127.0.0.1:{port}/", scheme, out_dir, args.order, log)
                finally:
                    browser.close()
        except Exception as exc:  # noqa: BLE001 - make startup failures reviewable
            log.step("시작/실행", False, f"{type(exc).__name__}: {exc}")
        finally:
            stop_backend(process)
            write_report(out_dir / "report.md", port, log, process)
    return 1 if log.failed_stage or log.console_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
