"""챗봇의 게임 추천: 장르·가격대·예산·클리어 시간·인기·할인·오래 할 게임.

없는 게임을 지어내지 않도록 AI를 쓰지 않고 DB 조회 결과로만 답한다.
현재가는 게임 카드와 같은 규칙(새 상품 최저가, PC 우선)을 쓴다.
"""

import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    Company,
    Game,
    GameCompany,
    GameGenre,
    GamePlatform,
    GameTag,
    GameTimeToBeat,
    Genre,
    Platform,
    PriceCurrent,
    Tag,
)
from app.services import cards, chat_games, chat_playtime, rankings, ratings, timing

LIMIT = 5
DAY_HOURS = rankings.SHORT_MAX_SEC / 3600  # '하루 안에 깨는': 짧은 게임 기준과 같게
MIN_RATING_COUNT = 50  # 평점 순위에 넣을 최소 평가 수
EXAMPLES = (
    "어떤 게임을 찾으세요? 제가 몇 가지 예시를 들어 드리겠습니다: "
    "인기 게임 5개, 2만원 이하 RPG, 4시간 안에 깨는 게임"
)

# 정렬 기준: 질문(띄어쓰기 제거) 패턴 → 이름
SORT_PATTERNS = {
    "veteran": r"고인물|충성|헤비유저",
    "discount": r"(할인율?|세일폭)(이|가)?(가장|제일)?(높|큰|많)|(가장|제일|많이)할인",
    "rating": r"(평점|평가)(이|가)?(가장|제일)?(높|좋)|갓겜|명작",
    "cheap": r"(?<!비)싼|싸게|저렴|가성비|값싼|비싸지않|안비싼|덜비싼",
    "expensive": r"비싼|고가|프리미엄|값비싼",
}
SORT_LABELS = {
    "veteran": "리뷰어 중 100시간 이상 플레이한 비율이 높은 순",
    "discount": "할인율이 높은 순",
    "rating": f"평점이 높은 순, 평가 {MIN_RATING_COUNT}개 이상",
    "cheap": "가격이 낮은 순, 무료 게임 제외",
    "expensive": "가격이 높은 순",
}
PRICE_BAND = 0.2  # 비슷한 가격대: 기준 게임 현재가의 ±20%

# 질문 속 단어 → IGDB 장르 이름
GENRE_WORDS = {
    # 긴 말을 먼저 본다 ('턴제전략'이 '전략'으로 읽히지 않게). 띄어쓰기는 지우고 비교한다
    "턴제전략": "Turn-based strategy (TBS)",
    "턴제": "Turn-based strategy (TBS)",
    "tbs": "Turn-based strategy (TBS)",
    "실시간전략": "Real Time Strategy (RTS)",
    "rts": "Real Time Strategy (RTS)",
    "포인트앤클릭": "Point-and-click",
    "핵앤슬래시": "Hack and slash/Beat 'em up",
    "핵슬": "Hack and slash/Beat 'em up",
    "벨트스크롤": "Hack and slash/Beat 'em up",
    "카드게임": "Card & Board Game",
    "보드게임": "Card & Board Game",
    "비주얼노벨": "Visual Novel",
    "퀴즈": "Quiz/Trivia",
    "아케이드": "Arcade",
    "택티컬": "Tactical",
    "moba": "MOBA",
    "rpg": "Role-playing (RPG)",
    "롤플레잉": "Role-playing (RPG)",
    "슈팅": "Shooter",
    "전략": "Strategy",
    "퍼즐": "Puzzle",
    "레이싱": "Racing",
    "시뮬": "Simulator",
    "스포츠": "Sport",
    "어드벤처": "Adventure",
    "격투": "Fighting",
    "플랫포머": "Platform",
    "인디": "Indie",
    "액션": "액션",  # IGDB 장르에는 없어 태그로 찾는다 (TAG_GENRES)
    "로그라이크": "로그라이크",
    "리듬": "리듬",  # 장르가 아니라 태그에 있다 (TAG_GENRES)
}


# 질문 속 단어 → game_companies.role
COMPANY_WORDS = {
    "개발사": "developer",
    "제작사": "developer",
    "개발한": "developer",
    "제작한": "developer",
    "만든": "developer",
    "배급사": "publisher",
    "유통사": "publisher",
    "퍼블리셔": "publisher",
}
ROLE_NAMES = {"developer": "개발사", "publisher": "배급사"}


MAX_CLEAR_HOURS = 500  # 이보다 긴 '클리어 시간'은 끝이 없는 게임의 값이라 믿지 않는다
WEEK_HOURS = (10, 40)  # '일주일 동안 즐길 게임': 프로젝트의 '보통' 길이 구간

# 질문 속 단어(띄어쓰기 제거, 소문자) → platforms 코드. 긴 이름(스위치2)을 먼저 본다
PLATFORM_WORDS = {
    "스위치2": "Switch2",
    "switch2": "Switch2",
    "닌텐도스위치2": "Switch2",
    "스위치": "Switch",
    "switch": "Switch",
    "ps5": "PS5",
    "플스5": "PS5",
    "플레이스테이션5": "PS5",
    "ps4": "PS4",
    "플스4": "PS4",
    "플레이스테이션4": "PS4",
    "엑스박스시리즈": "XboxSeries",
    "엑박시리즈": "XboxSeries",
    "xboxseries": "XboxSeries",
    "엑스박스원": "XboxOne",
    "엑박원": "XboxOne",
    "xboxone": "XboxOne",
    "pc게임": "PC",
    "pc용": "PC",
}


def parse_platform(question: str) -> str | None:
    squashed = "".join(question.split()).casefold()
    return next((code for word, code in PLATFORM_WORDS.items() if word in squashed), None)


# 질문 속 단어(띄어쓰기 제거) → IGDB 태그 이름 (AI를 못 쓸 때의 규칙)
TAG_WORDS = {
    "메트로베니아": "metroidvania",
    "소울라이크": "soulslike",
    "로그라이트": "roguelite",
    "오픈월드": "Open world",
    "생존": "Survival",
    "공포": "Horror",
    "샌드박스": "Sandbox",
    "픽셀": "pixel graphics",
}

# 장르가 아니라 IGDB 태그에 있는 분류: 태그 이름 → 질문에서 쓰는 이름
TAG_GENRES = {
    "Action": "액션",
    "roguelike": "로그라이크",
    "music and rhythm": "리듬",
    "rhythm game": "리듬",
    "rhythm": "리듬",
}
# 태그만으로는 부정확해서(리듬 태그에 노벨·액션 게임이 섞임) 이 장르도 함께 있어야 한다
TAG_GENRE_ALSO = {"리듬": "Music"}


@dataclass(frozen=True)
class Request:
    budget: int | None
    budget_strict: bool  # '미만'
    genre: str | None  # 질문에 적은 장르
    similar_genre: bool
    similar_price: bool
    hours: float | None = None  # 이 시간 안에 클리어
    count: int = LIMIT
    popular: bool = False
    on_sale: bool = False
    long_play: bool = False
    company: str | None = None  # 기준 게임과 같은 개발사(developer)·배급사(publisher)
    short: bool = False
    sort: str | None = None  # SORT_PATTERNS의 이름
    online: bool = False  # 친구와 할 온라인 게임
    min_playtime: float | None = None  # 리뷰어 평균 플레이 시간이 이 이상
    keyword: str | None = None  # IGDB 태그 이름 (metroidvania 등)
    min_hours: float | None = None  # 이 시간 이상 걸리는 게임
    upcoming: bool = False  # 다음에 할인할 게임 예상
    platform: str | None = None  # platforms 코드 (Switch2 등)
    free: bool = False  # 0원인 무료 게임
    name_contains: str | None = None  # 게임 이름에 이 글자가 들어감


def parse_budget(question: str) -> tuple[int | None, bool]:
    """'2만원 이하', '1만 5천원 이내', '15,000원 아래' → (원, 미만 여부)."""
    text = re.sub(r"[\s,]", "", question)
    pattern = (
        r"(?:(\d+(?:\.\d+)?)만)?(?:(\d+)천)?(\d+)?원?(이하|이내|미만|아래|안쪽|안으로|밑|까지|으로)"
    )
    # '30시간 이내 2만원 이하'처럼 앞에 금액이 아닌 '이내'가 있어도 뒤의 금액을 찾는다
    for m in re.finditer(pattern, text):
        if m[1] or m[2] or (m[3] and "원" in m[0]):
            won = int(float(m[1] or 0) * 10000) + int(m[2] or 0) * 1000 + int(m[3] or 0)
            return won, m[4] == "미만"
    return None, False


def parse_hours(question: str) -> float | None:
    """'4시간 안에', '10시간 이내', '3시간짜리' → 시간."""
    text = "".join(question.split())
    if re.search(r"하루(안|만|이면|에)", text) and re.search(r"깨|깰|클리어|끝", text):
        return DAY_HOURS
    m = re.search(r"(\d+(?:\.\d+)?)시간(?:안|이내|이하|내|만에|으로|짜리|정도|동안|밖에)", text)
    return float(m[1]) if m else None


def is_popular(question: str) -> bool:
    """'인기 게임', '요즘 핫한', '동접자 많은'. '인기 검색어'는 다른 기능이다."""
    q = "".join(question.split())
    words = ("인기", "핫한", "많이하는")
    crowded = re.search(r"(동접|접속)(자)?(수)?(가)?(가장|제일)?많", q)
    return bool(crowded or any(w in q for w in words)) and "검색" not in q


def parse_sort(question: str) -> str | None:
    q = "".join(question.split())
    return next((name for name, pattern in SORT_PATTERNS.items() if re.search(pattern, q)), None)


def parse_min_playtime(question: str) -> float | None:
    """'평균 플레이타임이 40시간 이상' → 40."""
    q = "".join(question.split())
    m = re.search(r"(\d+)시간(이상|넘)", q)
    return float(m[1]) if m and re.search(r"플레이|플탐", q) else None


def is_ranking(question: str) -> bool:
    """기능 안내보다 추천을 먼저 해야 하는 질문."""
    return bool(
        is_popular(question)
        or parse_sort(question)
        or parse_min_playtime(question) is not None
        or name_term(question)
    )


NAME_CONTAINS = re.compile(
    r"(?:이름|제목|타이틀)(?:에|이)\s*['\"“”‘’]?(?P<term>[^\s'\"“”‘’]+?)['\"“”‘’]?\s*"
    r"(?:이|가|을|를|라는|이라는|란|이란)?\s*(?:들어|포함|있는|붙은|쓰인|써진)"
)


def name_term(question: str) -> str | None:
    """'이름에 배틀이 들어간 게임'처럼 게임 이름에 든 글자를 말하면 그 글자 (분류·장르가 아니다)."""
    m = NAME_CONTAINS.search(question)
    return m["term"] if m and len(m["term"]) >= 2 else None


def is_free(question: str) -> bool:
    """'무료 게임', '공짜로 할 수 있는'. '무료 게임 제외'는 반대 뜻이라 뺀다."""
    q = "".join(question.split()).casefold()
    if re.search(r"(무료|공짜)(게임|로)?(은|는)?(빼|제외|말고|아닌)", q):
        return False
    return any(w in q for w in ("무료", "공짜", "f2p", "freetoplay"))


def parse_count(question: str) -> int:
    """'5개만', '하나' → 보여 줄 개수 (최대 10)."""
    if re.search(r"하나|한\s?개", question):
        return 1
    m = re.search(r"(\d+)\s?(?:개|가지)", question)
    return min(max(int(m[1]), 1), 10) if m else LIMIT


def is_upcoming(question: str) -> bool:
    """'다음에 어떤 게임이 할인할까?'처럼 곧 할인할 게임을 묻는 말."""
    squashed = "".join(question.split())
    sale = any(w in squashed for w in ("할인", "세일"))
    soon = any(w in squashed for w in ("다음에", "곧", "조만간", "앞으로", "이번달", "다음주"))
    guess = any(w in squashed for w in ("할까", "예상", "예측", "올까", "나올"))
    return sale and soon and guess


def parse(question: str, has_game: bool) -> Request | None:
    """추천 질문이 아니면 None (가격·사양 같은 일반 질문)."""
    budget, strict = parse_budget(question)
    similar = any(w in question for w in ("비슷", "같은", "유사", "다른 게임"))
    popular = is_popular(question)
    # "개발사가 어디야?"는 그 게임의 정보 질문이고, 같은·다른 게임을 찾을 때만 추천이다
    role = next((r for w, r in COMPANY_WORDS.items() if w in question), None)
    if not (similar or any(w in question for w in ("다른", "추천", "또 "))):
        role = None
    sort = parse_sort(question)
    min_playtime = parse_min_playtime(question)
    squashed = "".join(question.split())
    keyword = next((t for w, t in TAG_WORDS.items() if w in squashed), None)
    week = re.search(r"일주일|한주|1주일", squashed) is not None
    online = any(w in question for w in ("친구", "같이 할", "멀티"))
    wants = similar or popular or role is not None or "추천" in question
    wants = wants or sort is not None or min_playtime is not None or keyword is not None or week
    hours = parse_hours(question)
    upcoming = is_upcoming(question)
    platform = parse_platform(question)
    free = is_free(question)
    term = name_term(question)
    wants = wants or upcoming or (free and "게임" in question) or term is not None
    # 게임 이름이 있으면 '비슷한' 게임을 찾을 때만 추천이다 ("OO 2만원 이하야?"는 가격 질문)
    if has_game and not (similar or role or term):
        return None
    compact = "".join(question.split())
    on_sale = any(w in compact for w in ("할인중", "할인하는", "세일중", "세일하는"))
    long_play = any(
        w in compact for w in ("오래", "진득", "두고두고", "길게즐", "길게플레이", "길게할")
    )
    short = any(w in compact for w in ("짧게", "짧은"))
    lowered = question.casefold()
    genre = next((g for w, g in GENRE_WORDS.items() if w in "".join(lowered.split())), None)
    filtered = budget is not None or hours is not None or on_sale or long_play or short or free
    # "할인하는 RPG 알려줘"처럼 '게임' 대신 장르를 말하기도 한다
    day = hours == DAY_HOURS and "하루" in question
    named_genre = genre is not None and "게임" in question  # "리듬 게임 소개해줘"
    if not has_game and not (
        wants or day or named_genre or (filtered and ("게임" in question or genre))
    ):
        return None
    price = similar and ("가격" in question or "값" in question)
    return Request(
        budget=budget,
        budget_strict=strict,
        genre=genre,
        # '같은 개발사'의 '같은'은 장르가 비슷하다는 뜻이 아니다
        similar_genre=similar and ("장르" in question or not (price or role)),
        similar_price=price,
        hours=WEEK_HOURS[1] if week and hours is None else hours,
        count=parse_count(question),
        popular=popular,
        on_sale=on_sale,
        long_play=long_play,
        company=role,
        short=short,
        sort=sort,
        online=online,
        min_playtime=min_playtime,
        keyword=keyword,
        min_hours=WEEK_HOURS[0] if week else None,
        upcoming=upcoming,
        platform=platform,
        free=free,
        name_contains=term,
    )


def _genres(db: Session) -> dict[int, set[str]]:
    found: dict[int, set[str]] = {}
    for game_id, name in db.execute(
        select(GameGenre.game_id, Genre.name).join(Genre, Genre.genre_id == GameGenre.genre_id)
    ):
        found.setdefault(game_id, set()).add(name)
    return found


def recommend(db: Session, req: Request, base_id: int | None) -> tuple[str, list[dict]]:
    """(답 문장, 추천 게임 [{game_id, name}])."""
    if req.company and base_id is None:
        return f"어느 게임과 같은 {ROLE_NAMES[req.company]}인지 게임 이름을 알려 주세요.", []
    if (req.similar_genre or req.similar_price) and base_id is None:
        return "어떤 게임과 비슷한 걸 찾는지 게임 이름을 함께 알려 주세요.", []
    if (
        base_id is None
        and req.budget is None
        and req.genre is None
        and req.hours is None
        and not (req.popular or req.on_sale or req.long_play or req.short)
        and not (req.sort or req.online or req.min_playtime is not None)
        and not (req.keyword or req.min_hours is not None or req.upcoming or req.platform)
        and not (req.free or req.name_contains)
    ):
        return EXAMPLES, []

    genres = _genres(db)
    games = {
        g.game_id: g
        for g in db.scalars(
            select(Game).where(Game.parent_game_id.is_(None), Game.version_parent_id.is_(None))
        )
        if g.game_id != base_id
    }
    ids = list(games) + ([base_id] if base_id is not None else [])
    prices = cards.lowest_new_prices(db, ids)
    if req.platform:
        # 그 플랫폼 가격이 있으면 그 값을 보여 준다 (없으면 PC 가격이 남고 PC라고 적힌다)
        prices.update(_platform_prices(db, req.platform))

    conditions: list[str] = []
    base_genres: set[str] = set()
    if req.similar_genre:
        base_genres = genres.get(base_id, set())
        if not base_genres:
            return "이 게임은 장르 정보가 아직 없어 비슷한 게임을 찾을 수 없어요.", []
        ids = [i for i in games if genres.get(i, set()) & base_genres]
        conditions.append(f"장르({', '.join(sorted(base_genres))})가 겹침")
    else:
        ids = list(games)
    if req.company:
        role_name = ROLE_NAMES[req.company]
        rows = db.execute(
            select(GameCompany.game_id, Company.name)
            .join(Company, Company.company_id == GameCompany.company_id)
            .where(GameCompany.role == req.company)
        ).all()
        base_companies = {name for game_id, name in rows if game_id == base_id}
        if not base_companies:
            # 다른 기준으로 대신 추천하지 않는다
            return (
                f"겜누리에 이 게임의 {role_name} 데이터가 없어서 "
                f"같은 {role_name} 게임을 추천해 드릴 수 없어요.",
                [],
            )
        same = {game_id for game_id, name in rows if name in base_companies}
        ids = [i for i in ids if i in same]
        conditions.append(f"{role_name}({', '.join(sorted(base_companies))})가 같음")
    if req.similar_price:
        base = prices.get(base_id)
        if base is None:
            return "이 게임은 가격 정보가 아직 없어 비슷한 가격대를 찾을 수 없어요.", []
        low = round(base.price_krw * (1 - PRICE_BAND))
        high = round(base.price_krw * (1 + PRICE_BAND))
        ids = [i for i in ids if i in prices and low <= prices[i].price_krw <= high]
        conditions.append(f"{low:,}~{high:,}원")
    if req.genre:
        tags = [tag for tag, word in TAG_GENRES.items() if word == req.genre]
        tagged = set(
            db.scalars(
                select(GameTag.game_id)
                .join(Tag, Tag.tag_id == GameTag.tag_id)
                .where(Tag.name.in_(tags))
            )
        )
        also = TAG_GENRE_ALSO.get(req.genre)
        if also:
            ids = [i for i in ids if i in tagged and also in genres.get(i, set())]
        else:
            ids = [i for i in ids if i in tagged or req.genre in genres.get(i, set())]
        conditions.append(f"{req.genre} 장르")
    if req.keyword:
        tag_ids = set(
            db.scalars(select(Tag.tag_id).where(func.lower(Tag.name) == req.keyword.casefold()))
        )
        if not tag_ids:
            return f"겜누리에는 '{req.keyword}' 분류 데이터가 없어서 추천해 드릴 수 없어요.", []
        tagged = set(db.scalars(select(GameTag.game_id).where(GameTag.tag_id.in_(tag_ids))))
        ids = [i for i in ids if i in tagged]
        conditions.append(f"'{req.keyword}' 분류")
    if req.platform:
        on_platform = set(
            db.scalars(select(GamePlatform.game_id).where(GamePlatform.platform == req.platform))
        )
        ids = [i for i in ids if i in on_platform]
        name = db.scalar(select(Platform.display_name).where(Platform.platform == req.platform))
        conditions.append(f"{name or req.platform} 게임")
    if req.budget is not None:
        limit = req.budget - 1 if req.budget_strict else req.budget
        ids = [i for i in ids if i in prices and prices[i].price_krw <= limit]
        conditions.append(f"{req.budget:,}원 {'미만' if req.budget_strict else '이하'}")

    if req.name_contains:
        key = chat_games.squash(req.name_contains)
        ids = [
            i
            for i in ids
            if key in chat_games.squash(games[i].name or "")
            or key in chat_games.squash(games[i].name_ko or "")
        ]
        conditions.append(f"이름에 '{req.name_contains}' 포함")
    if req.free:
        ids = [i for i in ids if i in prices and prices[i].price_krw == 0]
        conditions.append("무료")

    clear_hours = {
        game_id: seconds / 3600
        for game_id, seconds in db.execute(
            select(GameTimeToBeat.game_id, GameTimeToBeat.normally_sec)
        )
        if seconds and seconds / 3600 <= MAX_CLEAR_HOURS
    }
    if req.min_hours is not None:
        ids = [i for i in ids if i in clear_hours and clear_hours[i] >= req.min_hours]
        conditions.append(f"클리어 {req.min_hours:g}시간 이상")
    if req.hours is not None:
        # 클리어 시간을 모르는 게임은 시간 안에 끝난다고 말할 수 없어 뺀다
        ids = [i for i in ids if i in clear_hours and clear_hours[i] <= req.hours]
        conditions.append(f"{req.hours:g}시간 안에 클리어")

    if req.on_sale:
        ids = [i for i in ids if i in prices and (prices[i].discount_pct or 0) > 0]
        conditions.append("할인 중")
    if req.long_play:
        # 프로젝트의 '길게' 구간과 같은 기준 (보통 클리어 시간)
        long_hours = rankings.MEDIUM_MAX_SEC / 3600
        ids = [i for i in ids if clear_hours.get(i, 0) > long_hours]
        conditions.append(f"클리어 {long_hours:g}시간 초과")

    if req.short and req.hours is None:
        # 홈 화면의 '짧게 끝낼 게임'과 같은 기준
        short_hours = rankings.SHORT_MAX_SEC / 3600
        ids = [i for i in ids if i in clear_hours and clear_hours[i] <= short_hours]
        conditions.append(f"클리어 {short_hours:g}시간 이하")

    rank: dict[int, int] = {}
    players: dict[int, int] = {}
    if req.popular:
        # 홈 화면의 인기 게임과 같은 기준 (찜 많은 순, 같으면 동접자 순)
        rank = {i: n for n, i in enumerate(rankings.popularity_order(db))}
        players = rankings.latest_players(db)
        ids = [i for i in ids if i in rank]
        conditions.append("인기")

    if req.online:
        ids = [i for i in ids if games[i].is_online]
        conditions.append("온라인 플레이")
        players = players or rankings.latest_players(db)
    playtime: dict[int, chat_playtime.Playtime] = {}
    if req.sort == "veteran" or req.min_playtime is not None:
        found = chat_playtime.by_game(db)
        if found is None:
            return "지금은 리뷰 데이터를 읽을 수 없어요. 잠시 후 다시 물어봐 주세요.", []
        playtime = found
        ids = [i for i in ids if i in playtime]
    if req.min_playtime is not None:
        ids = [i for i in ids if playtime[i].avg_hours >= req.min_playtime]
        conditions.append(f"리뷰어 평균 플레이 {req.min_playtime:g}시간 이상")
    if req.sort == "cheap":
        ids = [i for i in ids if i in prices and prices[i].price_krw > 0]
    elif req.sort == "expensive":
        ids = [i for i in ids if i in prices]
    elif req.sort == "discount":
        ids = [i for i in ids if i in prices and (prices[i].discount_pct or 0) > 0]
    elif req.sort == "rating":
        ids = [
            i
            for i in ids
            if games[i].rating is not None and (games[i].rating_count or 0) >= MIN_RATING_COUNT
        ]
    if req.sort:
        conditions.append(SORT_LABELS[req.sort])

    if req.upcoming:
        return _upcoming(db, req, ids, games, prices, conditions)

    label = " · ".join(conditions)
    if not ids:
        return f"겜누리에는 조건({label})에 맞는 게임이 아직 없어요.", []
    positive = ratings.positive_ratios(db, ids)

    def by_sort(i: int) -> float:
        if req.sort == "cheap":
            return prices[i].price_krw
        if req.sort == "expensive":
            return -prices[i].price_krw
        if req.sort == "discount":
            return -prices[i].discount_pct
        if req.sort == "rating":
            return -float(games[i].rating)
        if req.sort == "veteran":
            return -playtime[i].veteran_ratio
        # 친구와 할 온라인 게임은 지금 사람이 많은 순
        return -players.get(i, 0) if req.online else 0

    ids.sort(
        key=lambda i: (
            by_sort(i),
            rank.get(i, 0),
            -clear_hours.get(i, 0) if req.long_play else 0,
            -len(genres.get(i, set()) & base_genres),
            -(games[i].rating_count or 0),
            -(positive.get(i) or 0),
            i,
        )
    )
    order = " (평가가 많은 순)" if any(games[i].rating_count for i in ids) else ""
    if req.long_play:
        order = " (클리어 시간이 긴 순)"
    if req.popular:
        order = " (찜·동시 접속자가 많은 순)"
    if req.online:
        order = " (동시 접속자가 많은 순)"
    if req.sort:
        order = ""  # 기준을 조건에 적었다
    lines, items = [f"조건({label})에 맞는 게임이에요.{order}"], []
    for n, i in enumerate(ids[: req.count], 1):
        name, p = cards.game_name(games[i]), prices.get(i)
        if p is None:
            price = "가격 정보 없음"
        else:
            sale = f", {p.discount_pct}% 할인" if p.discount_pct else ""
            price = f"{p.price_krw:,}원 ({p.platform}{sale})"
        if req.hours is not None or req.min_hours is not None or req.long_play or req.short:
            price += f", 클리어 약 {round(clear_hours[i], 1):g}시간"
        if req.sort == "rating":
            price += f", 평점 {float(games[i].rating):.0f}점"
        if req.sort == "veteran":
            price += f", 100시간 이상 {playtime[i].veteran_ratio:.0%}"
        if req.min_playtime is not None:
            price += f", 평균 {playtime[i].avg_hours:.0f}시간"
        if players.get(i):
            price += f", 동시 접속 {players[i]:,}명"
        lines.append(f"{n}. {name} - {price}")
        items.append({"game_id": i, "name": name})
    shown = [prices.get(i) for i in ids[: req.count]]
    if req.platform and any(p is not None and p.platform != req.platform for p in shown):
        lines.append("※ 해당 플랫폼 가격이 없는 게임은 PC 가격을 적었어요.")
    return "\n".join(lines), items


def _platform_prices(db: Session, platform: str) -> dict:
    rows = db.scalars(
        select(PriceCurrent).where(
            PriceCurrent.platform == platform, PriceCurrent.item_condition == "new"
        )
    )
    best: dict = {}
    for r in rows:
        if r.game_id not in best or r.price_krw < best[r.game_id].price_krw:
            best[r.game_id] = r
    return best


UPCOMING_MIN_CONFIDENCE = ("medium", "high")


def _upcoming(
    db: Session,
    req: Request,
    ids: list[int],
    games: dict[int, Game],
    prices: dict,
    conditions: list[str],
) -> tuple[str, list[dict]]:
    """할인 주기(timing.py의 예측)로 곧 할인할 것 같은 게임. 지금 할인 중인 게임은 뺀다."""
    candidates = [i for i in ids if i in prices and (prices[i].discount_pct or 0) == 0]
    found = timing.upcoming_predictions(db, candidates)
    # 근거가 적은 예측(할인 4회 미만)은 말하지 않는다. 다 빠지면 있는 것 중에서 고른다
    sure = {i: v for i, v in found.items() if v[0].confidence in UPCOMING_MIN_CONFIDENCE}
    pool = sure or found
    if not pool:
        return "겜누리에는 할인 주기를 예상할 만큼 가격 이력이 쌓인 게임이 아직 없어요.", []
    order = sorted(
        pool,
        key=lambda i: (
            pool[i][0].next_sale_window.start,
            -(pool[i][0].confidence == "high"),
            -(games[i].rating_count or 0),
            i,
        ),
    )
    lines = ["지금 할인 중이 아닌 게임 중, 할인 주기상 곧 할인할 것 같은 게임이에요."]
    items = []
    for n, i in enumerate(order[: req.count], 1):
        p, w = pool[i][0], pool[i][0].next_sale_window
        when = w.start if w.start == w.end else f"{w.start} ~ {w.end}"
        name = cards.game_name(games[i])
        lines.append(f"{n}. {name} - {when} 예상, 보통 {p.median_discount_pct}% 할인 ({p.basis})")
        items.append({"game_id": i, "name": name})
    lines.append("과거 할인 주기로 계산한 예상이라 실제와 다를 수 있어요.")
    return "\n".join(lines), items
