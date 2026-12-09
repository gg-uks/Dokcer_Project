import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

from app.api import (
    auth,
    chat,
    events,
    games,
    health,
    me,
    prices,
    profile,
    reviews,
    search,
    stats,
    timing,
)
from app.clients import kafka
from app.core.config import get_backend_settings
from app.core.errors import register_error_handlers

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if get_backend_settings().auth_fake_user:
        log.warning(
            "AUTH_FAKE_USER가 켜져 있습니다. 로그인 없이 가짜 사용자로 동작합니다 (개발용)."
        )
    yield
    kafka.close()  # 아직 안 나간 clickstream 메시지를 보낸다


# 도메인 → 라우터. 순서는 모놀리스 시절 include 순서와 같다
# (경로가 겹치는 /api/games/... 의 우선순위 유지).
# 한 코드베이스에서 SERVICE_DOMAINS 로 맡을 도메인만 켜서 서비스별로 따로 배포한다
# (deploy/README.md 9장).
ROUTERS_BY_DOMAIN: dict[str, list] = {
    "user": [auth.router, me.router, profile.router],  # 로그인 · 내 정보 · 찜 · 알림 · 추천
    "price": [prices.router, timing.router],  # 가격 · 이력 · 최저가 · 할인 · 구매 타이밍
    "game": [games.router, chat.router],  # 게임 목록 · 상세 · 장르/태그 · 동접 · 사양 판정
    "review": [reviews.router],  # 리뷰 · AI 리뷰 요약
    "event": [events.router, search.router, stats.router],  # 클릭스트림 · 실시간 검색어 · API 순위
}


def selected_domains(value: str) -> list[str]:
    """SERVICE_DOMAINS 값을 도메인 목록으로.

    모르는 이름이 있으면 바로 실패한다 (오타로 빈 서비스가 뜨지 않게).
    """
    if value.strip().lower() in ("", "all"):
        return list(ROUTERS_BY_DOMAIN)
    names = [d.strip().lower() for d in value.split(",") if d.strip()]
    unknown = sorted(set(names) - set(ROUTERS_BY_DOMAIN))
    if unknown:
        known = list(ROUTERS_BY_DOMAIN)
        raise ValueError(f"SERVICE_DOMAINS 에 모르는 도메인: {unknown} (가능: {known})")
    return [d for d in ROUTERS_BY_DOMAIN if d in names]


def create_app(domains: list[str] | None = None) -> FastAPI:
    """domains 의 라우터만 붙인 앱. /api/health 와 /metrics 는 항상 있다 (헬스체크 · Prometheus)."""
    domains = domains if domains is not None else list(ROUTERS_BY_DOMAIN)
    suffix = "" if len(domains) == len(ROUTERS_BY_DOMAIN) else f" ({', '.join(domains)})"
    application = FastAPI(title=f"겜누리 API{suffix}", lifespan=lifespan)
    register_error_handlers(application)
    application.include_router(health.router)
    for domain in domains:
        for router in ROUTERS_BY_DOMAIN[domain]:
            application.include_router(router)
    # /metrics — Prometheus가 수집한다 (⑩ API 순위).
    Instrumentator().instrument(application).expose(application, include_in_schema=False)
    return application


app = create_app(selected_domains(get_backend_settings().service_domains))
