"""시험이 앱 폴더에 파일을 남기지 않게, 저장 폴더를 시험마다 임시 폴더로 둔다."""
import pytest


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MINIAPP_DATA_DIR", str(tmp_path))
