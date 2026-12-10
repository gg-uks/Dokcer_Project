"""저장소의 쉘(.sh) · YAML · JSON 파일이 문법적으로 읽히는지 검사한다 (CI 의 syntax-check 잡).

- .sh        : `bash -n` (실행하지 않고 문법만 본다)
- .yml/.yaml : PyYAML 로 읽어 본다 (여러 문서가 든 파일도 허용)
- .json      : json 모듈로 읽어 본다

오류가 있는 파일을 모두 모아 출력하고, 하나라도 있으면 종료 코드 1 로 끝난다.
사용: python .gitea/ci/check_syntax.py [검사할 폴더, 기본 현재 폴더]
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

# 검사하지 않는 폴더 (의존성 · 빌드 결과 · 버전 관리 내부)
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "__pycache__"}


def iter_files(root: Path) -> list[Path]:
    """검사 대상 파일을 이름순으로 모은다."""
    found: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or SKIP_DIRS & set(path.relative_to(root).parts):
            continue
        if path.suffix in {".sh", ".yml", ".yaml", ".json"}:
            found.append(path)
    return found


def check_one(path: Path) -> str | None:
    """문제가 있으면 한 줄 설명을, 없으면 None 을 돌려준다."""
    try:
        if path.suffix == ".sh":
            result = subprocess.run(
                ["bash", "-n", str(path)], capture_output=True, text=True, check=False
            )
            if result.returncode:
                return result.stderr.strip() or "bash -n 실패"
            return None
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".json":
            json.loads(text)
        else:
            list(yaml.safe_load_all(text))
    except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as exc:
        return str(exc).strip().splitlines()[0] if str(exc).strip() else repr(exc)
    return None


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    files = iter_files(root)
    bad = 0
    for path in files:
        problem = check_one(path)
        if problem:
            bad += 1
            print(f"문법 오류: {path.relative_to(root).as_posix()}: {problem}")
    print(f"검사 {len(files)}개 중 오류 {bad}개")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
