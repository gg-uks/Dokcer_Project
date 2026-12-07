"""MSA 배포용 도메인 선택 (SERVICE_DOMAINS)."""

import re
from pathlib import Path

import pytest
from app.main import ROUTERS_BY_DOMAIN, create_app, selected_domains


def _paths(app) -> set[str]:
    # 이 FastAPI 버전은 include_router 를 지연 펼침하므로 app.routes 대신 OpenAPI 경로로 본다
    return set(app.openapi()["paths"])


def test_all_is_monolith() -> None:
    assert selected_domains("all") == list(ROUTERS_BY_DOMAIN)
    assert selected_domains("") == list(ROUTERS_BY_DOMAIN)


def test_order_follows_registry_not_input() -> None:
    assert selected_domains("event, user") == ["user", "event"]


def test_unknown_domain_fails_fast() -> None:
    with pytest.raises(ValueError, match="모르는 도메인"):
        selected_domains("user,prise")


def test_price_service_has_only_price_routes() -> None:
    paths = _paths(create_app(["price"]))
    assert "/api/games/{game_id}/prices" in paths
    assert "/api/games/{game_id}/timing" in paths
    assert "/api/health" in paths
    assert not any(p.startswith("/api/auth") for p in paths)
    assert "/api/games" not in paths


def test_every_route_belongs_to_exactly_one_domain() -> None:
    whole = _paths(create_app()) - {"/api/health"}
    seen: list[str] = []
    for d in ROUTERS_BY_DOMAIN:
        seen += [p for p in _paths(create_app([d])) if p in whole]
    # 도메인으로 나눠도 빠지거나 두 서비스에 겹치는 API 가 없다
    # (같은 경로 · 다른 메서드는 한 라우터 안에 있다)
    assert sorted(set(seen)) == sorted(whole)
    assert len(seen) == len(set(seen))


# ---------- 게이트웨이(nginx map) ↔ 라우터 일치 ----------
NGINX_CONF = Path(__file__).resolve().parents[2] / "deploy/config/nginx/default.conf"


def _nginx_route(uri: str) -> str:
    block = NGINX_CONF.read_text().split("map $uri $api_svc {", 1)[1].split("}", 1)[0]
    default = None
    for line in block.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) != 2:
            continue
        pattern, target = parts[0], parts[1].rstrip(";")
        if pattern == "default":
            default = target
        elif pattern.startswith("~") and re.search(pattern[1:], uri):
            return target.removesuffix("-svc")
    assert default is not None
    return default.removesuffix("-svc")


@pytest.mark.skipif(not NGINX_CONF.exists(), reason="deploy/ 없음")
def test_nginx_sends_every_path_to_its_domain() -> None:
    for d in ROUTERS_BY_DOMAIN:
        for path in _paths(create_app([d])) - {"/api/health"}:
            uri = re.sub(r"\{[^}]+\}", "123", path)
            assert _nginx_route(uri) == d, f"{uri} → {_nginx_route(uri)} (라우터는 {d})"
