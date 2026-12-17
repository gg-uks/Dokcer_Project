"""부하 테스트 (요구사항 #4, WM4-11). 로그인 없이 쓰는 공개 API만 건다.

실행 (부하 생성기는 서비스와 다른 PC에서):
    locust -f scripts/load/locustfile.py --host http://<프론트 주소>:<포트>
    # 화면 없이: locust -f ... --host ... --headless -u 100 -r 10 -t 10m --csv out/run1

환경 변수 (모두 선택)
    LOAD_STAGES=1        10 → 50 → 100 → 200 → 400명을 단계별로 올린다 (docs/load-test-plan.md 시나리오 B).
                         켜면 -u, -r, -t 는 무시된다. 단계 길이는 LOAD_STAGE_SECONDS (기본 600초).
    LOAD_STAGE_USERS     단계별 사용자 수를 쉼표로 직접 정한다 (기본 10,50,100,200,400).
                         예: 5,50,100,200,400,800 · LOAD_STAGE_SECONDS=120 → 6단계 12분.
    LOAD_CHAT_USERS=N    챗봇 질문만 하는 사용자 클래스를 켠다 (가중치 N). 기본은 꺼짐.
                         챗봇은 실제 Gemini 키와 분당 호출 한도를 쓰므로 소량만 켠다.

game_id 는 시작할 때 서버의 인기·할인 목록에서 받아 온다. 못 받으면 FALLBACK_GAME_IDS 를 쓴다.
"""

import os
import random
import uuid
from datetime import UTC, datetime

import requests
from locust import HttpUser, LoadTestShape, between, events, task

FALLBACK_GAME_IDS = [119133, 1942, 1020, 7346]  # 서버에서 목록을 못 받을 때만 쓴다
QUERIES = ["엘든", "젤다", "사이버펑크", "몬헌", "발더스", "위쳐", "스타", "마리오"]
CHAT_QUESTIONS = [
    "엘든 링 지금 사도 돼?",
    "위쳐3 사양 알려줘",
    "요즘 할인하는 RPG 추천해줘",
    "친구랑 같이 할만한 게임 있어?",
]
# 게임 목록을 돌려주는 공개 API. 여기서 game_id 를 모은다
SEED_PATHS = [
    "/api/games/popular",
    "/api/games/deals",
    "/api/games/short",
    "/api/games/players/top",
]

game_ids: list[int] = list(FALLBACK_GAME_IDS)


@events.test_start.add_listener
def load_game_ids(environment, **_kwargs) -> None:
    """실제 데이터의 game_id 를 모은다. 이 요청은 통계에 넣지 않는다."""
    if not environment.host:
        return
    found: list[int] = []
    for path in SEED_PATHS:
        try:
            body = requests.get(environment.host + path, timeout=10).json()
        except (requests.RequestException, ValueError):
            continue
        found += [c["game_id"] for c in body.get("items", []) if "game_id" in c]
    if found:
        game_ids[:] = sorted(set(found))
    print(f"[load] game_id {len(game_ids)}개 사용 ({'서버 목록' if found else '기본값'})")


class Visitor(HttpUser):
    """로그인하지 않은 방문자. 요청 비율은 화면 흐름(홈 → 검색 → 상세)을 따른다."""

    wait_time = between(1, 3)

    def on_start(self) -> None:
        self.session_id = str(uuid.uuid4())  # 클릭스트림용 익명 ID (로그인 세션과 무관)

    @task(3)
    def home(self) -> None:
        for path in ("/api/games/popular", "/api/games/deals", "/api/search/trending"):
            self.client.get(path)

    @task(4)
    def search(self) -> None:
        q = random.choice(QUERIES)
        self.client.get("/api/games/autocomplete", params={"q": q}, name="/api/games/autocomplete")
        self.client.get("/api/games", params={"q": q, "size": 20}, name="/api/games?q")
        self.client.post(
            "/api/events",
            json={
                "type": "search",
                "query": q,
                "session_id": self.session_id,
                "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            name="/api/events",
        )

    @task(2)
    def browse_list(self) -> None:
        sort = random.choice(["price", "discount", "popular", "rating"])
        self.client.get("/api/games", params={"sort": sort, "size": 20}, name="/api/games?sort")

    @task(8)
    def game_detail(self) -> None:
        """상세 화면 하나를 열 때 화면이 부르는 API 를 같은 game_id 로 연달아 부른다."""
        gid = random.choice(game_ids)
        base = f"/api/games/{gid}"
        for suffix, name in [
            ("", "/api/games/{id}"),
            ("/prices", "/api/games/{id}/prices"),
            ("/history?days=180&platform=PC&item_condition=new", "/api/games/{id}/history"),
            ("/lowest", "/api/games/{id}/lowest"),
            ("/timing", "/api/games/{id}/timing"),
            ("/prediction", "/api/games/{id}/prediction"),
            ("/reviews?size=10", "/api/games/{id}/reviews"),
            ("/reviews/summary", "/api/games/{id}/reviews/summary"),
            ("/requirements", "/api/games/{id}/requirements"),
        ]:
            self.client.get(base + suffix, name=name)


if int(os.getenv("LOAD_CHAT_USERS", "0")) > 0:

    class ChatUser(HttpUser):
        """챗봇 질문. 같은 질문은 24시간 캐시되므로 AI 가 아닌 캐시 부하를 재는 비중이 크다."""

        weight = int(os.getenv("LOAD_CHAT_USERS", "0"))
        wait_time = between(5, 15)

        @task
        def ask(self) -> None:
            with self.client.post(
                "/api/chat",
                json={"message": random.choice(CHAT_QUESTIONS), "history": []},
                name="/api/chat",
                catch_response=True,
            ) as res:
                # 분당 AI 호출 한도(429 RATE_LIMITED)는 서버가 정한 정상 응답이다
                if res.status_code in (200, 429):
                    res.success()


if os.getenv("LOAD_STAGES") == "1":
    STAGE_USERS = [int(n) for n in os.getenv("LOAD_STAGE_USERS", "10,50,100,200,400").split(",")]
    STAGE_SECONDS = int(os.getenv("LOAD_STAGE_SECONDS", "600"))

    class StepLoad(LoadTestShape):
        """동시 사용자를 단계별로 올린다. 단계마다 STAGE_SECONDS 동안 유지한다."""

        def tick(self) -> tuple[int, float] | None:
            stage = int(self.get_run_time() // STAGE_SECONDS)
            if stage >= len(STAGE_USERS):
                return None
            return STAGE_USERS[stage], 10
