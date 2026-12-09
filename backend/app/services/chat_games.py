"""AI가 말한 게임 이름 후보를 DB의 게임과 맞춰 본다. 하나로 정해지지 않으면 후보를 돌려준다."""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Game, GameAlias
from app.services import cards

MAX_CHOICES = 5
MIN_PARTIAL_LEN = 3  # 이보다 짧은 이름은 다른 이름의 일부로 보지 않는다
SIMILAR_RATIO = 0.75  # 글자가 이만큼 닮으면 '혹시 이 게임인가요?' 후보


def squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


@dataclass
class Match:
    game_id: int | None = None  # 하나로 정해졌을 때
    choices: list[int] = field(default_factory=list)  # 여럿이거나 닮은 게임
    unsure: bool = False  # True면 choices는 '닮은 게임'이라 사용자가 확인해야 한다


def find(db: Session, names: list[str]) -> Match:
    wanted = [w for w in (squash(n) for n in names) if len(w) >= 2]
    rows = [
        *db.execute(select(Game.game_id, Game.name)),
        *db.execute(select(Game.game_id, Game.name_ko)),
        *db.execute(select(GameAlias.game_id, GameAlias.alias)),
    ]
    exact: set[int] = set()
    partial: set[int] = set()
    similar: set[int] = set()
    for game_id, name in rows:
        key = squash(name) if name else ""
        if len(key) < 2:
            continue
        for w in wanted:
            if key == w:
                exact.add(game_id)
            elif len(w) >= MIN_PARTIAL_LEN and w in key:
                partial.add(game_id)
            elif len(w) >= MIN_PARTIAL_LEN + 1 and (
                SequenceMatcher(None, key, w).ratio() >= SIMILAR_RATIO
            ):
                similar.add(game_id)
    for tier, unsure in (
        (exact, False),
        (partial - exact, False),
        (similar - exact - partial, True),
    ):
        if len(tier) == 1 and not unsure:
            return Match(game_id=next(iter(tier)))
        if tier:
            return Match(choices=_popular_first(db, tier)[:MAX_CHOICES], unsure=unsure)
    return Match()


def _popular_first(db: Session, ids: set[int]) -> list[int]:
    rows = db.execute(select(Game.game_id, Game.rating_count).where(Game.game_id.in_(ids)))
    counts = {row[0]: row[1] for row in rows}
    return sorted(ids, key=lambda i: (-(counts.get(i) or 0), i))


def label(db: Session, game_id: int) -> str:
    game = db.get(Game, game_id)
    return cards.game_name(game) if game else str(game_id)
