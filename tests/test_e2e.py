import importlib.util
import os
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


def test_backend_environment_does_not_use_saved_recipient_values(monkeypatch):
    runner = load_runner()
    monkeypatch.setenv("MINIAPP_TEST_EMAIL", "secret@example.com")
    source = RUNNER.read_text(encoding="utf-8")
    assert "MINIAPP_TEST_EMAIL" in source
    assert "write_text" not in source.split("def run_theme", 1)[1].split("def write_report", 1)[0]
    assert os.environ["MINIAPP_TEST_EMAIL"] == "secret@example.com"
