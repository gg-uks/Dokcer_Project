"""챗봇 질문 해석: AI가 뽑은 뜻으로 게임을 찾고, 헷갈리면 후보를 보여 준다."""

import pytest
from app.core.config import BackendSettings
from app.db.models import Game, GameAlias
from app.services import chat, chat_intent
from sqlalchemy.orm import Session

from tests.conftest import NOW, seed

KEY = BackendSettings(gemini_api_key="k", ai_model="m")


class FakeValkey(dict):
    def set(self, key, value, ex=None):
        self[key] = value

    def incr(self, key):
        self[key] = int(self.get(key, 0)) + 1
        return self[key]

    def expire(self, key, seconds):
        pass


@pytest.fixture
def ai(env, monkeypatch):
    """질문 해석 결과와 AI 답을 정해 두고, 어떤 질문이 AI로 갔는지 기록한다."""
    store, state = FakeValkey(), {"intent": None, "asked": []}
    monkeypatch.setattr(chat, "get_valkey", lambda: store)
    monkeypatch.setattr("app.services.prices.get_valkey", lambda: store)
    monkeypatch.setattr(chat, "_interpret", lambda q, s, c="": state["intent"])
    monkeypatch.setattr(
        chat, "_ask_ai", lambda q, d, s, c="": state["asked"].append(d["name"]) or "답"
    )
    with seed(env[1]) as s:
        s.add_all(
            Game(game_id=i, name=name, name_ko=ko, updated_at=NOW, rating_count=count)
            for i, name, ko, count in (
                (21, "Slay the Spire", "슬레이 더 스파이어", 900),
                (22, "Slay the Spire II", None, 300),
                (31, "Baldur's Gate: Enhanced Edition", None, 10),
                (32, "Baldur's Gate II: Enhanced Edition", None, 20),
                (33, "Baldur's Gate III", "발더스 게이트 3", 500),
            )
        )
        s.add(GameAlias(game_id=33, alias="BG3", source="igdb", reviewed=0))
    with Session(env[1]) as db:
        yield db, state


def _intent(kind, games=(), **conditions):
    return chat_intent.Intent(kind=kind, games=list(games), conditions=conditions)


def test_nickname_is_resolved_by_official_name(ai) -> None:
    db, state = ai
    state["intent"] = _intent("game", ["슬더스", "Slay the Spire", "슬레이 더 스파이어"])
    out = chat.ask(db, "지금 슬더스 평점 어때?", KEY)
    assert (out.game_id, out.source) == (21, "ai")  # 'Slay the Spire II'와 헷갈리지 않는다
    assert state["asked"] == ["슬레이 더 스파이어"]


def test_ambiguous_game_shows_choices(ai) -> None:
    db, state = ai
    state["intent"] = _intent("game", ["Baldur's Gate"])
    out = chat.ask(db, "Baldur's Gate 할인율 알려줘", KEY)
    assert out.source == "choose"
    assert [g["game_id"] for g in out.items] == [33, 32, 31]  # 평가가 많은 순
    assert chat.CHOOSE_MARK in out.reply
    assert state["asked"] == []  # 고르기 전에는 AI로 답하지 않는다


def test_choose_by_number_and_by_name(ai) -> None:
    db, state = ai
    state["intent"] = _intent("game", ["Baldur's Gate"])
    first = "Baldur's Gate 할인율 알려줘"
    asked = chat.ask(db, first, KEY)
    history = [chat.Turn("user", first), chat.Turn("assistant", asked.reply)]
    by_number = chat.ask(db, "1번", KEY, history)  # 1번이 가장 평가가 많은 BG3
    by_name = chat.ask(db, "발더스 게이트 3", KEY, history)
    assert (by_number.game_id, by_name.game_id) == (33, 33)
    assert by_name.source == "cache"  # 같은 질문·같은 게임이면 저장한 답
    assert state["asked"] == ["발더스 게이트 3"]


def test_unknown_game_is_not_guessed(ai) -> None:
    db, state = ai
    state["intent"] = _intent("game", ["Grand Theft Auto V", "GTA 5"])
    out = chat.ask(db, "GTA 5 얼마야?", KEY)
    assert (out.source, out.game_id) == ("none", None)
    assert "찾지 못했어요" in out.reply
    assert state["asked"] == []


def test_similar_spelling_asks_to_confirm(ai) -> None:
    db, state = ai
    state["intent"] = _intent("game", ["Slay the Spyre"])
    out = chat.ask(db, "Slay the Spyre 얼마야", KEY)
    assert out.source == "choose"
    assert "비슷한 게임" in out.reply


def test_recommend_uses_ai_conditions(ai) -> None:
    db, state = ai
    state["intent"] = _intent("recommend", [], sort="cheap", count=2)
    out = chat.ask(db, "싼 거 두 개만", KEY)
    assert out.source == "db"
    assert "가격이 낮은 순" in out.reply or "게임이 아직 없어요" in out.reply


def test_recommend_without_game_asks_for_name(ai) -> None:
    db, state = ai
    state["intent"] = _intent("recommend", [], similar="price")
    out = chat.ask(db, "비슷한 가격대 게임", KEY)
    assert "게임 이름을" in out.reply


def test_guide_and_other(ai) -> None:
    db, state = ai
    state["intent"] = _intent("guide")
    assert "겜누리의 기능" in chat.ask(db, "뭘 할 수 있어?", KEY).reply
    state["intent"] = _intent("other")
    assert chat.ask(db, "안녕", KEY).source == "none"


def test_falls_back_to_rules_when_interpretation_fails(ai) -> None:
    db, state = ai
    state["intent"] = None
    out = chat.ask(db, "Slay the Spire II 얼마야", KEY)
    assert (out.game_id, out.source) == (22, "ai")


def test_parse_rejects_bad_json() -> None:
    assert chat_intent.parse("not a dict") is None
    assert chat_intent.parse({"kind": "weird"}) is None
    intent = chat_intent.parse({"kind": "game", "games": ["a", 3, " "], "conditions": "x"})
    assert (intent.games, intent.conditions) == (["a"], {})


def test_to_request_ignores_unknown_values() -> None:
    req = chat_intent.to_request(
        {"budget_krw": "많이", "genre": "없는장르", "sort": "weird", "count": 99, "hours": -1},
        has_game=False,
    )
    assert (req.budget, req.genre, req.sort, req.count, req.hours) == (None, None, None, 10, None)
    same = chat_intent.to_request({"company": "developer"}, has_game=True)
    assert same.company == "developer" and not same.similar_genre


def test_follow_up_uses_last_game(ai) -> None:
    db, state = ai
    history = [chat.Turn("user", "슬더스 가격"), chat.Turn("assistant", "얼마예요", 21)]
    # 해석이 게임을 못 풀어도 앞에서 말한 게임으로 답한다
    state["intent"] = _intent("game")
    out = chat.ask(db, "그럼 사양은?", KEY, history)
    assert (out.game_id, out.source) == (21, "ai")


def test_context_has_history_and_last_game(ai) -> None:
    db, _ = ai
    text = chat._context(db, [chat.Turn("user", "슬더스 <가격>"), chat.Turn("assistant", "x", 21)])
    assert "사용자: 슬더스  가격 " in text
    assert "<last_game>슬레이 더 스파이어</last_game>" in text
    assert chat._context(db, []) == ""


def test_follow_up_without_ai_uses_last_game(env, monkeypatch) -> None:
    monkeypatch.setattr(chat, "get_valkey", lambda: FakeValkey())
    monkeypatch.setattr("app.services.prices.get_valkey", lambda: FakeValkey())
    history = [chat.Turn("user", "엘든 링 가격"), chat.Turn("assistant", "x", 119133)]
    with Session(env[1]) as db:
        out = chat.ask(db, "그럼 사양은?", BackendSettings(), history)
    assert out.game_id == 119133
