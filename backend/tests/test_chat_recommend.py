"""챗봇 추천: 장르·가격대·예산. AI를 부르지 않는다."""

from datetime import timedelta

import pytest
from app.db.models import (
    Company,
    GameCompany,
    GameGenre,
    GamePlatform,
    GameTag,
    GameTimeToBeat,
    Genre,
    Platform,
    PlayerCount,
    PriceCurrent,
    PriceHistory,
    Tag,
)
from app.services import chat, chat_playtime, chat_recommend
from sqlalchemy.orm import Session

from tests.conftest import NOW, seed


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("2만원 이하 게임 추천", (20000, False)),
        ("1만 5천원 이내", (15000, False)),
        ("15,000원 아래 게임", (15000, False)),
        ("5천원 미만", (5000, True)),
        ("Fallout 4 알려줘", (None, False)),
    ],
)
def test_parse_budget(question, expected) -> None:
    assert chat_recommend.parse_budget(question) == expected


def test_price_question_is_not_a_recommendation() -> None:
    assert chat_recommend.parse("Elden Ring 2만원 이하야?", has_game=True) is None


@pytest.fixture
def db(env):
    with seed(env[1]) as s:
        s.add(Genre(genre_id=12, name="Role-playing (RPG)"))
        s.add_all(GameGenre(game_id=i, genre_id=12) for i in (119133, 5))
        s.add_all(
            PriceCurrent(
                game_id=i,
                store="steam",
                edition="digital",
                platform="PC",
                item_condition="new",
                price_krw=price,
                discount_pct=10 if i == 119133 else None,
                collected_at=NOW,
            )
            for i, price in ((119133, 47900), (5, 15000), (7, 45000))
        )
        s.add_all(
            GameTimeToBeat(game_id=i, normally_sec=hours * 3600, updated_at=NOW)
            for i, hours in ((119133, 60), (5, 4), (7, 3))
        )
        s.add_all(
            PlayerCount(game_id=i, player_count=n, collected_at=NOW)
            for i, n in ((119133, 100), (5, 300), (7, 200))
        )
    with Session(env[1]) as session:
        yield session


@pytest.mark.parametrize(
    ("question", "ids"),
    [
        ("Elden Ring 비슷한 장르 게임 추천", [5]),
        ("Elden Ring 비슷한 가격대 게임 추천", [7]),
        ("2만원 이하 게임 추천", [5]),
        ("2만원 이하 RPG 추천", [5]),
        ("1만원 이하 게임 추천", []),
        ("비슷한 게임 추천", []),
        (
            "난 할인 중인 게임 하나만 사서 진득하게 플레이하고 싶은데, "
            "한 번 사면 오래 플레이할 수 있는 게임이 있을까?",
            [119133],
        ),
        ("오래 할 수 있는 게임", [119133]),
        ("지금 인기 많은 게임 5개만 추천해줘", [5, 7, 119133]),
        ("동접자 많은 게임 2개", [5, 7]),
        ("요즘 인기 RPG 하나", [5]),
        ("직장인인데 휴일이 생겨서 4시간 안에 클리어할 수 있는 게임 추천해줘", [5, 7]),
        ("4시간 안에 깨는 게임 하나만 추천", [5]),
        ("2시간 이내 게임", []),
        ("짧게 끝낼 수 있는 게임 추천해줘", [5, 7]),
        ("요즘 할인하는 RPG 알려줘", [119133]),
        ("100시간 이내 2만원 이하 게임 추천", [5]),
    ],
)
def test_recommend(db, question, ids) -> None:
    out = chat.ask(db, question)
    assert out.source == "db"
    assert [g["game_id"] for g in out.items] == ids


@pytest.mark.parametrize(
    ("question", "title", "link"),
    [
        ("스팀 계정 연동해서 추천받을 수 있어?", "플레이 성향 맞춤 추천", "/me"),
        ("내가 좋아하는 게임 추천해줘", "플레이 성향 맞춤 추천", "/me"),
        ("어떤 기능이 있어?", "겜누리의 기능", None),
    ],
)
def test_feature_guide(db, question, title, link) -> None:
    out = chat.ask(db, question)
    assert title in out.reply
    assert out.link == link


@pytest.mark.parametrize(
    "question",
    [
        "Elden Ring이랑 같은 개발사 게임 중에 지금 할인 중인 게임 있어?",
        "Elden Ring 만든 회사의 다른 게임 있어?",
        "Elden Ring 같은 제작사 게임 추천",
    ],
)
def test_no_company_data(db, question) -> None:
    out = chat.ask(db, question)
    assert "개발사 데이터가 없어서" in out.reply
    assert out.items == []


def test_same_developer(db, env) -> None:
    with seed(env[1]) as s:
        s.add(Company(company_id=1, name="FromSoftware"))
        # 7번은 장르가 안 겹쳐도 개발사가 같으면 나온다
        s.add_all(GameCompany(game_id=i, company_id=1, role="developer") for i in (119133, 7))
    out = chat.ask(db, "Elden Ring 같은 개발사 게임 있어?")
    assert [g["game_id"] for g in out.items] == [7]


def test_developer_question_is_not_a_recommendation() -> None:
    assert chat_recommend.parse("Elden Ring 개발사가 어디야?", has_game=True) is None
    assert chat_recommend.parse("Elden Ring 누가 만든 게임이야?", has_game=True) is None


def test_action_comes_from_tags(db, env) -> None:
    with seed(env[1]) as s:
        s.add(Tag(tag_id=1, name="Action", source="igdb_theme"))
        s.add(GameTag(game_id=7, tag_id=1))
    out = chat.ask(db, "액션 게임 추천")
    assert [g["game_id"] for g in out.items] == [7]


@pytest.mark.parametrize(
    ("question", "ids"),
    [
        ("싼 게임 추천해줘", [5, 7, 119133]),
        ("비싼 게임 추천해줘", [119133, 7, 5]),
        ("너무 비싸지 않은 게임 추천해줘", [5, 7, 119133]),
        ("저렴한 게임 추천해줘", [5, 7, 119133]),
        ("현재 할인율이 가장 높은 게임은?", [119133]),
        ("하루 안에 깰 수 있는 게임 있나?", [5, 7]),
    ],
)
def test_sorted(db, question, ids) -> None:
    assert [g["game_id"] for g in chat.ask(db, question).items] == ids


def test_online_with_friends_is_not_the_feature_guide(db) -> None:
    out = chat.ask(db, "친구들이랑 하려는데 동접자가 많은 게임 추천해줘")
    assert "온라인 플레이" in out.reply


@pytest.mark.parametrize(
    ("question", "ids"),
    [
        ("고인물 많은 게임 추천해줘", [7, 5]),
        ("충성 유저가 많은 게임 추천해줘", [7, 5]),
        ("사람들의 평균 플레이타임이 40시간 이상인 게임이 있나?", [7]),
    ],
)
def test_playtime(db, monkeypatch, question, ids) -> None:
    found = {5: chat_playtime.Playtime(100, 20, 0.1), 7: chat_playtime.Playtime(100, 90, 0.6)}
    monkeypatch.setattr(chat_playtime, "by_game", lambda _db: found)
    assert [g["game_id"] for g in chat.ask(db, question).items] == ids


def test_follow_up_game_name(db) -> None:
    first = "XYZ랑 비슷한 가격 게임 추천해줘"
    history = [("user", first), ("assistant", chat.ask(db, first).reply)]
    out = chat.ask(db, "Elden Ring", history=history)
    assert [g["game_id"] for g in out.items] == [7]


def test_week_means_ten_to_forty_hours(db, env) -> None:
    with seed(env[1]) as s:
        s.merge(GameTimeToBeat(game_id=5, normally_sec=20 * 3600, updated_at=NOW))
        s.merge(GameTimeToBeat(game_id=7, normally_sec=34733 * 3600, updated_at=NOW))  # 끝없는 게임
    out = chat.ask(db, "일주일 동안 즐길 게임 추천해줘")
    assert [g["game_id"] for g in out.items] == [5], out.reply


def test_keyword_tag(db, env) -> None:
    with seed(env[1]) as s:
        s.add(Tag(tag_id=9, name="metroidvania", source="igdb_keyword"))
        s.add(GameTag(game_id=5, tag_id=9))
    assert [g["game_id"] for g in chat.ask(db, "메트로베니아 게임 몇개만 추천해줘").items] == [5]
    req = chat_recommend.Request(None, False, None, False, False, keyword="not-a-tag")
    answer, items = chat_recommend.recommend(db, req, None)
    assert "분류 데이터가 없어서" in answer and items == []


def test_upcoming_sales_from_cycle(db, env) -> None:
    def row(game_id: int, days_ago: int, price: int, pct: int) -> PriceHistory:
        return PriceHistory(
            game_id=game_id,
            store="steam",
            edition="digital",
            platform="PC",
            item_condition="new",
            price_krw=price,
            discount_pct=pct,
            collected_at=NOW - timedelta(days=days_ago),
        )

    with seed(env[1]) as s:
        # 게임 5: 60일 주기로 4번 할인, 지금은 정가 → 예상 대상
        for ago in (240, 180, 120, 60):
            s.add(row(5, ago, 500, 50))
            s.add(row(5, ago - 5, 1000, 0))
        s.add(row(5, 1, 1000, 0))
        # 게임 7: 지금 할인 중 → 제외
        s.add(row(7, 3, 500, 50))
    out = chat.ask(db, "다음에 어떤 게임이 할인할까? 2개만 예상해서 알려줘")
    assert [g["game_id"] for g in out.items] == [5], out.reply
    assert "예상" in out.reply


def test_platform_filter(db, env) -> None:
    with seed(env[1]) as s:
        s.add(Platform(platform="Switch2", display_name="Nintendo Switch 2"))
        s.add(GamePlatform(game_id=5, platform="Switch2"))
    out = chat.ask(db, "스위치 2에서 평점 높은 게임 추천해줘")
    assert chat_recommend.parse_platform("스위치 2 게임") == "Switch2"
    assert chat_recommend.parse_platform("닌텐도 스위치 게임") == "Switch"
    assert chat_recommend.parse_platform("PS5 게임") == "PS5"
    assert "분류 데이터가 없어서" not in out.reply
    assert all(g["game_id"] == 5 for g in out.items), out.reply
