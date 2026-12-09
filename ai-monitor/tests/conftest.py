import pytest
from ai_monitor import store
from ai_monitor.config import get_settings


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    """테스트마다 빈 저장소 (장애 기록 · 배포 기록이 섞이지 않게) · AI 키 없음."""
    monkeypatch.setenv("AI_MONITOR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    store._cache.clear()
    get_settings.cache_clear()
    yield
    store._cache.clear()
    get_settings.cache_clear()
