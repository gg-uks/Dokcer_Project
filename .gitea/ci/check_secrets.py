"""PR 에서 새로 추가된 내용에 비밀 정보(키·토큰·비밀번호)가 섞였는지 본다.

사용: python check_secrets.py <unified diff 파일>
  diff 는 `git diff -U0 <base>...HEAD` 로 만든다. 추가된 줄(+)과 추가된 파일 이름만 본다.

- 찾은 값은 출력하지 않는다. 파일·줄 번호·규칙 이름만 출력한다 (CI 로그에 비밀이 다시 남지 않게).
- 오탐이면 그 줄 끝에 `secret-scan: ignore` 주석을 단다. 사유도 함께 적을 것.
- 규칙을 추가·완화할 때는 저장소 전체(`git diff <빈 트리>..HEAD`)로 먼저 돌려 오탐 수를 확인한다.
- git 기록 전체는 `git log --all -p -U0 --no-color --format= > h.diff` 로 만든 diff 를
  같은 방식으로 검사한다 (secret-history 워크플로가 매일 새벽 이렇게 돈다).
"""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path, PurePosixPath

IGNORE_MARK = "secret-scan: ignore"
ALLOWLIST_FILE = Path(__file__).with_name("secret-allowlist.txt")

# 파일 이름만으로 막는 것 (.gitignore 를 우회해 git add -f 한 경우까지 잡는다)
FORBIDDEN_NAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".secrets", "credentials.json"}
FORBIDDEN_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")
ENV_OK_SUFFIXES = (".example", ".sample", ".template")

# 값 모양이 분명한 키 (오탐이 거의 없는 것)
TOKEN_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("개인 키 블록", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("AWS 액세스 키", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API 키", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Slack 토큰", re.compile(r"\bxox[abprs]-[0-9A-Za-z-]{10,}")),
    ("Slack 웹훅", re.compile(r"hooks\.slack\.com/services/T[0-9A-Z]+/B[0-9A-Z]+/[0-9A-Za-z]+")),
    ("GitHub 토큰", re.compile(r"\b(?:gh[pousr]_[0-9A-Za-z]{36,}|github_pat_[0-9A-Za-z_]{40,})")),
    ("AI API 키 (sk-…)", re.compile(r"\bsk-[0-9A-Za-z_-]{32,}")),
    ("JWT", re.compile(r"\beyJ[0-9A-Za-z_-]{10,}\.eyJ[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}")),
    ("Discord 웹훅", re.compile(r"discord(?:app)?\.com/api/webhooks/\d+/[0-9A-Za-z_-]{20,}")),
    ("Telegram 봇 토큰", re.compile(r"\b\d{8,10}:AA[0-9A-Za-z_-]{33}\b")),
]

# 값 자리를 뽑아 자리표시자인지 한 번 더 거르는 것: URL 에 박힌 비밀번호 · 인증 헤더
VALUE_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "URL 에 비밀번호가 들어 있음",
        re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@'\"]+:(?P<v>[^/\s@'\"]{4,})@"),
    ),
    (
        "인증 헤더에 값이 직접 들어 있음",
        re.compile(r"(?i)\b(?:bearer|basic|token)\s+(?P<v>[A-Za-z0-9._~+/=-]{20,})"),
    ),
]

# 이름에 단서가 없어도 무작위로 보이는 긴 문자열 (엔트로피). 해시·체크섬 등은 아래에서 거른다
CANDIDATE_RE = re.compile(r"[A-Za-z0-9+/_=-]{32,}")
ENTROPY_MIN = 4.3
NOT_SECRET_HINTS = (
    "sha1",
    "sha256",
    "sha512",
    "integrity",
    "digest",
    "checksum",
    "base64",
    "data:image",
)
SKIP_ENTROPY_SUFFIXES = (".lock", ".ipynb", ".svg", ".min.js", ".map", ".csv", "package-lock.json")

# 이름이 비밀스러운 변수(password · token · api_key …)에 값을 직접 넣은 줄
ASSIGN_RE = re.compile(
    r"""(?ix)
    [\w.-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)[\w.-]*
    ["']?\s*[:=]\s*
    ["']?(?P<value>[^\s"'#,;)]{8,})
    """
)
# 값이 이런 모양이면 실제 비밀이 아니라 자리표시자·참조다
PLACEHOLDER_START = (
    "$",
    "{",
    "<",
    "%",
    "[",
    "(",
    "@",
    "/",
    "./",
    "http",
    "os.",
    "settings.",
    "self.",
)
PLACEHOLDER_WORDS = (
    "example",
    "changeme",
    "change-me",
    "your",
    "xxx",
    "***",
    "...",
    "placeholder",
    "dummy",
    "fake",
    "test",
    "abcd",
    "1234",
    "sample",
    "none",
    "null",
    "true",
    "false",
    "secret_key",
    "password",
    "token",
    "env",
    "file",
    "path",
)
# 이 경로는 문서·시험 자료라 assignment 규칙은 건너뛴다 (토큰 모양 규칙은 그대로 적용)
NAME_RE = re.compile(r"[A-Za-z]+(?:_[A-Za-z0-9]+)+")  # snake_case · UPPER_SNAKE 이름
LOOSE_DIRS = ("docs/", "tests/", "test/", "analysis/")


def is_placeholder(value: str) -> bool:
    v = value.lower()
    if v.startswith(PLACEHOLDER_START):
        return True
    if any(w in v for w in PLACEHOLDER_WORDS):
        return True
    # 코드 식 (settings.x · os.getenv(...)) 이나 변수 이름 (client_secret · HARBOR_USER)
    if any(c in value for c in ".([") or ("_" in value and NAME_RE.fullmatch(value)):
        return True
    # 같은 글자 반복(aaaaaaaa)이나 영문자뿐인 한 단어는 대개 설명용 이름이다
    return len(set(v)) <= 2 or value.isalpha()


def entropy(s: str) -> float:
    counts = {c: s.count(c) for c in set(s)}
    return -sum(n / len(s) * math.log2(n / len(s)) for n in counts.values())


def looks_random(s: str) -> bool:
    classes = (
        any(c.islower() for c in s),
        any(c.isupper() for c in s),
        any(c.isdigit() for c in s),
    )
    return all(classes) and entropy(s) >= ENTROPY_MIN


def check_path(path: str) -> str | None:
    p = PurePosixPath(path)
    name = p.name
    if name.endswith(ENV_OK_SUFFIXES):
        return None
    if name == ".env" or name.startswith(".env.") or name.endswith(".env"):
        return "환경 변수 파일 (.env)"
    if name in FORBIDDEN_NAMES or name.endswith(FORBIDDEN_SUFFIXES):
        return "키·인증서 파일"
    return None


def load_allowlist(path: Path = ALLOWLIST_FILE) -> set[str]:
    if not path.exists():
        return set()
    lines = (ln.split("#", 1)[0].strip() for ln in path.read_text(encoding="utf-8").splitlines())
    return {ln for ln in lines if ln}


def scan(diff: str, allow: frozenset[str] | set[str] = frozenset()) -> list[str]:
    problems: list[str] = []
    path = ""
    lineno = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            path = "" if target == "/dev/null" else target.removeprefix("b/")
            if path in allow:
                path = ""  # 허용 목록의 파일: 이 파일의 추가 내용은 보지 않는다
            if path:
                why = check_path(path)
                if why:
                    problems.append(f"{path}: {why} 가 추가됨")
            continue
        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            lineno = int(m.group(1)) - 1 if m else 0
            continue
        if not raw.startswith("+") or raw.startswith("+++"):
            continue
        lineno += 1
        line = raw[1:]
        if not path or IGNORE_MARK in line:
            continue
        for rule, pat in TOKEN_RULES:
            if pat.search(line):
                problems.append(f"{path}:{lineno}: {rule}")
        for rule, pat in VALUE_RULES:
            if any(not is_placeholder(m.group("v")) for m in pat.finditer(line)):
                problems.append(f"{path}:{lineno}: {rule}")
        lowered = line.lower()
        if not path.endswith(SKIP_ENTROPY_SUFFIXES) and not any(
            h in lowered for h in NOT_SECRET_HINTS
        ):
            for m in CANDIDATE_RE.finditer(line):
                s = m.group(0)
                if "/" not in s and looks_random(s):
                    problems.append(f"{path}:{lineno}: 무작위로 보이는 긴 문자열 (키·토큰 의심)")
                    break
        if (
            not path.startswith(LOOSE_DIRS)
            and "/tests/" not in path
            and not path.endswith(ENV_OK_SUFFIXES)
        ):
            for m in ASSIGN_RE.finditer(line):
                if not is_placeholder(m.group("value")):
                    problems.append(f"{path}:{lineno}: 비밀 변수에 값이 직접 들어 있음")
                    break
    return problems


def main() -> int:
    if len(sys.argv) != 2:
        print("사용: check_secrets.py <diff 파일>")
        return 2
    with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
        problems = scan(f.read(), load_allowlist())
    for p in problems:
        print(f"비밀 정보 의심: {p}")
    if problems:
        print(
            f"\n{len(problems)}건. 진짜 비밀이면 커밋에서 지우고 키를 폐기·재발급할 것 "
            f"(git 기록에는 남는다). 오탐이면 그 줄에 '{IGNORE_MARK}' 주석을 단다."
        )
        return 1
    print("비밀 정보로 의심되는 추가 내용 없음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
