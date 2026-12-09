"""챗봇의 '고인물'·플레이 시간 질문: Steam 리뷰어의 플레이 시간을 게임별로 모은다(ES).

리뷰를 쓴 사람 기준이라 전체 구매자와는 다를 수 있다. 읽기만 한다.
"""

import logging
from dataclasses import dataclass

from elasticsearch import ApiError, TransportError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.es import get_es
from app.db.models import GameStoreId

log = logging.getLogger(__name__)

VETERAN_MINUTES = 100 * 60  # '고인물': 리뷰를 쓸 때까지 100시간 이상 플레이
MIN_REVIEWS = 50  # 리뷰가 이보다 적으면 비율이 크게 흔들려 뺀다


@dataclass(frozen=True)
class Playtime:
    reviews: int
    avg_hours: float
    veteran_ratio: float  # 0~1


def by_game(db: Session) -> dict[int, Playtime] | None:
    """game_id → 리뷰어 플레이 시간. ES를 읽지 못하면 None."""
    try:
        result = get_es().search(
            index="reviews",
            size=0,
            query={"exists": {"field": "playtime_at_review"}},
            aggs={
                "apps": {
                    "terms": {"field": "steam_appid", "size": 5000},
                    "aggs": {
                        "avg": {"avg": {"field": "playtime_at_review"}},
                        "veterans": {
                            "filter": {"range": {"playtime_at_review": {"gte": VETERAN_MINUTES}}}
                        },
                    },
                }
            },
        )
    except (ApiError, TransportError) as exc:
        log.warning("챗봇 플레이 시간 조회 실패: %s", type(exc).__name__)
        return None
    games = {
        external_id: game_id
        for game_id, external_id in db.execute(
            select(GameStoreId.game_id, GameStoreId.external_id).where(GameStoreId.store == "steam")
        )
    }
    found: dict[int, Playtime] = {}
    for b in result["aggregations"]["apps"]["buckets"]:
        game_id, count = games.get(str(b["key"])), b["doc_count"]
        # 앱이 여러 개인 게임은 리뷰가 가장 많은 것을 쓴다 (buckets는 많은 순)
        if game_id is None or game_id in found or count < MIN_REVIEWS:
            continue
        found[game_id] = Playtime(count, b["avg"]["value"] / 60, b["veterans"]["doc_count"] / count)
    return found
