"""Valkey 키 규칙과 TTL. 키 이름·TTL은 여기 한 곳에서만 정한다 (backend/CLAUDE.md 기준).

TTL 값 중 '제안'은 팀장이 확정하기 전의 임시 값이다.
"""

# ---------- 키 ----------
SESSION_COOKIE_NAME = "gamenuri_session"  # 제안: 세션 쿠키 이름


def session_key(session_id: str) -> str:
    """세션. 값은 user_id 문자열 (로그인 구현자와 맞출 인터페이스)."""
    return f"session:{session_id}"


def price_cache_key(game_id: int) -> str:
    return f"cache:prices:{game_id}"


def trending_cache_key() -> str:
    """실시간 검색어 결과 캐시 (ES 호출을 줄인다)."""
    return "cache:search:trending"


def alert_sent_key(alert_id: int, price_krw: int) -> str:
    """같은 알림을 같은 가격으로 두 번 보내지 않기 위한 중복 방지 키."""
    return f"alert_sent:{alert_id}:{price_krw}"


def spec_check_key(game_id: int, spec_hash: str) -> str:
    """사양 적합도 AI 판정 결과 캐시 (⑥)."""
    return f"spec_check:{game_id}:{spec_hash}"


def chat_key(game_id: int, question_hash: str) -> str:
    """챗봇 답 캐시."""
    return f"chat:{game_id}:{question_hash}"


def chat_rate_key(minute: int) -> str:
    """챗봇 AI 호출 수 (분 단위)."""
    return f"chat_rate:{minute}"


# ---------- TTL (초) ----------
# 정하는 원칙 두 가지
#  1) 시간이 지나면 내용이 낡는 키 → 원본이 갱신되는 주기에 맞춘다.
#  2) 입력이 바뀌면 키 자체가 달라지는 키(hash 에 입력이 들어 있음) → 낡을 수 없다.
#     이때 TTL 은 쓰지 않는 키를 치우는 청소용이다 (값이 수 KB 라 길게 둬도 부담이 없다).

# 확정: 가격 캐시 10분 (backend/CLAUDE.md). 부하 테스트로 효과를 확인할 예정
PRICE_CACHE_TTL_SECONDS = 10 * 60

# 집계 구간(10분)의 1/10 이하라 낡음이 안 보인다. 접속자마다 같은 집계를 다시 돌리지 않는다
TRENDING_CACHE_TTL_SECONDS = 60

# 로그인 유지 하루. 방치된 세션·탈취된 쿠키의 유효 기간을 줄인다.
# 프런트가 refresh 를 부르지 않으면 로그인한 지 24시간 뒤에 만료된다
SESSION_TTL_SECONDS = 24 * 60 * 60

# 제거 예정: 중복 방지는 alert_logs(DB)가 한다
ALERT_SENT_TTL_SECONDS = 24 * 60 * 60

# hash(내 사양·게임 사양·모델·프롬프트 버전)가 입력을 가려서 입력이 바뀌면 새로 판정한다.
# 같은 입력이라도 AI 답은 달라질 수 있으므로, 이상한 답이 일주일 안에 스스로 사라지게 한다
SPEC_CHECK_TTL_SECONDS = 7 * 24 * 60 * 60

# 챗봇 답: 키에 가격 수집 시각이 들어 있고 가격은 6시간마다 수집된다.
# 그보다 오래 둬도 다시 쓰이지 않는다
CHAT_TTL_SECONDS = 6 * 60 * 60

# 챗봇 질문 해석: 입력(질문·모델·버전)이 바뀌면 키가 달라진다.
# 사양 판정과 같은 이유로 잘못 해석한 결과가 일주일 안에 사라지게 한다
CHAT_INTENT_TTL_SECONDS = 7 * 24 * 60 * 60


def chat_intent_key(question_hash: str) -> str:
    """챗봇 질문 해석 결과(AI가 뽑은 뜻) 저장 키"""
    return f"chat_intent:{question_hash}"
