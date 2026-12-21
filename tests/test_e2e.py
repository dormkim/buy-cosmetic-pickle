import importlib.util
from unittest.mock import Mock
import sys
from pathlib import Path


RUNNER = Path(__file__).resolve().parent / "e2e" / "run_e2e.py"


def load_runner():
    spec = importlib.util.spec_from_file_location("e2e_runner", RUNNER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_report_has_steps_errors_and_order_boundary(tmp_path):
    runner = load_runner()
    log = runner.RunLog()
    log.step("light: E 주문 화면", True, "기본 실행은 정보 입력 폼에서 중단", 0.125)
    process = type("Process", (), {"pid": 1234})()
    report = tmp_path / "report.md"

    runner.write_report(report, 43123, log, process)

    text = report.read_text(encoding="utf-8")
    assert "기본 실행은 정보 입력 폼에서 중단" in text
    assert "인증 코드 요청과 주문 도구를 호출하지 않고" in text
    assert "환경 변수의 값을" in text
    assert "1234" in text


def test_stop_backend_only_terminates_the_process_it_receives():
    runner = load_runner()

    class FakeProcess:
        def __init__(self):
            self.terminated = False
            self.killed = False

        def poll(self):
            return None if not self.terminated else 0

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            return 0

        def kill(self):
            self.killed = True

    process = FakeProcess()
    runner.stop_backend(process)
    assert process.terminated is True
    assert process.killed is False


def test_default_theme_installs_write_guard_before_navigation(tmp_path):
    runner = load_runner()
    browser = Mock()
    page = browser.new_context.return_value.new_page.return_value
    installed = []

    def navigate(*args, **kwargs):
        installed.extend(page.route.call_args_list)

    page.goto.side_effect = navigate
    runner.run_theme(browser, "http://localhost/", "light", tmp_path, False, runner.RunLog())
    assert {call.args[0] for call in installed} == {"**/api/verify/**", "**/api/order**"}
    for call in installed:
        route = Mock()
        call.args[1](route)
        route.abort.assert_called_once_with()


def test_default_run_blocks_verify_and_order_paths():
    runner = load_runner()

    class Route:
        def __init__(self, url):
            self.request = type("Req", (), {"url": url})()
            self.aborted = False

        def abort(self):
            self.aborted = True

    class Page:
        def __init__(self):
            self.handlers = {}

        def route(self, pattern, handler):
            self.handlers[pattern] = handler

    page, hits = Page(), []
    runner.block_writes(page, hits)
    assert set(page.handlers) == {"**/api/verify/**", "**/api/order**"}
    route = Route("http://127.0.0.1:1/api/verify/start")
    page.handlers["**/api/verify/**"](route)
    assert route.aborted and hits == ["http://127.0.0.1:1/api/verify/start"]


def test_mcp_url_is_fixed_to_buy_cosmetic():
    source = (RUNNER.parents[2] / "mini-app" / "app.py").read_text(encoding="utf-8")
    assert 'MCP_URL = "https://buy-cosmetic.com/api/mcp"' in source
    assert "MINIAPP_MCP_URL" not in source
