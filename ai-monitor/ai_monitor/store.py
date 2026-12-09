"""작은 JSON 저장소 — 장애 기록 · 배포 기록 · 파이프라인 기준값을 재시작해도 잃지 않게.

AI_MONITOR_DATA_DIR(기본 /state) 아래 <이름>.json 으로 저장한다.
폴더에 쓸 수 없으면 메모리에만 두고 계속 동작한다 (저장 실패가 감시를 멈추지 않게).
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ai_monitor.config import get_settings

_cache: dict[str, Any] = {}


def _path(name: str) -> Path:
    return Path(get_settings().ai_monitor_data_dir) / f"{name}.json"


def load(name: str, default: Any) -> Any:  # noqa: ANN401 — 저장 형태는 이름마다 다르다
    if name not in _cache:
        try:
            _cache[name] = json.loads(_path(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache[name] = default
    return _cache[name]


def save(name: str, value: Any) -> None:  # noqa: ANN401
    _cache[name] = value
    path = _path(name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 쓰다가 죽어도 파일이 깨지지 않게: 임시 파일에 쓰고 바꿔치기
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{name}.")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError as e:
        print(f"[store] {name} 저장 실패 (메모리에만 보관): {e}")


def write_text(relative: str, text: str) -> str | None:
    """보고서 같은 글 파일. 저장한 경로를 돌려준다."""
    path = Path(get_settings().ai_monitor_data_dir) / relative
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)
    except OSError as e:
        print(f"[store] {relative} 저장 실패: {e}")
        return None
