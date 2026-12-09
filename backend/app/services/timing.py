"""구매 타이밍(#15)과 할인 예측(#16). price_history는 읽기만 한다.

판정 규칙은 docs/contracts/timing_rules.md(analysis 담당, A1)가 확정되기 전의 **임시 값**이다
(프런트 목업 `router.js`의 규칙과 같다). 규칙을 바꿀 때는 아래 상수만 고친다.

기준 이력: PC·새 상품(item_condition='new') 이력.
price_history에는 '그날 가격이 바뀌었거나 수집된 스토어'의 행만 있다. 그래서 날짜마다 스토어별
마지막 가격을 이어서 채운(forward fill) 뒤 그날의 최저가 한 줄만 쓴다. 이렇게 해야 현재가·
할인 구간·주기·역대 최저가가 같은 기준(모든 스토어의 그 시점 가격)이 된다.
PC 이력이 없거나(콘솔 전용 등) 이력 일수가 MIN_HISTORY_DAYS 미만이면 insufficient_data다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from statistics import median, quantiles
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PriceHistory
from app.schemas.timing import DateWindow, IntRange, PredictionOut, TimingOut
from app.services import games

# ---------- 임시 규칙 (analysis 확정 후 교체) ----------
TIMING_PLATFORM = "PC"
SALE_MIN_PCT = 10  # 이 할인율 이상인 날이 이어진 구간 = 할인(세일) 1회
NEAR_LOW_RATIO = 1.05  # 역대 최저가의 105% 이하면 '근처' (같은 값 포함)
LOW_DIP_MIN_PCT = 10  # 역대 최저가가 이력 최고가보다 이 비율 이상 낮으면 '내려간 가격'으로 본다
NEUTRAL_MIN_PCT = 10  # neutral: 이 할인율 이상 (그보다 낮으면 wait)
MIN_HISTORY_DAYS = 3  # 이력이 이 일수 미만이면 insufficient_data
WINDOW_DAYS = 730  # 할인 횟수·주기 계산 기간 (최근 2년)
FALLBACK_NEXT_DAYS = 14  # 예상 기간이 모두 지났으면 오늘 ~ 이만큼 뒤
QUARTILE_MIN_VALUES = 3  # 값이 이보다 적으면 25~75% 대신 최소~최대
CONFIDENCE_HIGH_MIN_SALES = 8
CONFIDENCE_MEDIUM_MIN_SALES = 4


@dataclass(frozen=True)
class Day:
    day: date
    price_krw: int
    discount_pct: int  # 없으면 0


@dataclass(frozen=True)
class Sale:
    start: date
    max_pct: int


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC).replace(tzinfo=None)  # DB는 UTC naive


def daily_series(db: Session, game_id: int) -> tuple[list[Day], bool]:
    """(날짜 오름차순 일별 최저가, PC·새 상품 외 다른 이력이 있는지).

    날짜는 PC·새 상품 행이 하나라도 있는 날만 센다(이력 일수 기준은 그대로).
    각 날짜의 가격은 스토어(+에디션)별 '그 날짜까지의 마지막 행'들 중 최저가다.
    """
    rows = db.scalars(
        select(PriceHistory)
        .where(PriceHistory.game_id == game_id)
        .order_by(PriceHistory.collected_at, PriceHistory.id)
    ).all()
    return _daily_series(rows)


def _daily_series(rows: Sequence[PriceHistory]) -> tuple[list[Day], bool]:
    has_other = False
    by_day: dict[date, dict[tuple[str, str], PriceHistory]] = {}
    for r in rows:
        if r.platform != TIMING_PLATFORM or r.item_condition != "new":
            has_other = True
            continue
        # 같은 날 같은 스토어·에디션 행이 여러 건이면 마지막(가장 늦게 수집된) 행을 쓴다.
        by_day.setdefault(r.collected_at.date(), {})[(r.store, r.edition)] = r

    days: list[Day] = []
    latest: dict[tuple[str, str], PriceHistory] = {}  # 스토어·에디션별 마지막 행
    for d in sorted(by_day):
        latest.update(by_day[d])
        best = min(latest.values(), key=lambda r: (r.price_krw, r.store, r.edition))
        days.append(Day(d, best.price_krw, best.discount_pct or 0))
    return days, has_other


def sale_events(days: list[Day]) -> list[Sale]:
    """할인율이 SALE_MIN_PCT 이상인 날이 이어진 구간마다 한 건."""
    events: list[Sale] = []
    start: date | None = None
    top = 0
    for d in days:
        if d.discount_pct >= SALE_MIN_PCT:
            if start is None:
                start, top = d.day, d.discount_pct
            else:
                top = max(top, d.discount_pct)
        elif start is not None:
            events.append(Sale(start, top))
            start = None
    if start is not None:
        events.append(Sale(start, top))
    return events


def _recent(days: list[Day], now: datetime) -> list[Day]:
    since = (now - timedelta(days=WINDOW_DAYS)).date()
    return [d for d in days if d.day >= since]


def _confidence(sales: int) -> Literal["high", "medium", "low"]:
    if sales >= CONFIDENCE_HIGH_MIN_SALES:
        return "high"
    if sales >= CONFIDENCE_MEDIUM_MIN_SALES:
        return "medium"
    return "low"


def _insufficient_prediction(game_id: int, basis: str) -> PredictionOut:
    return PredictionOut(
        game_id=game_id,
        median_sale_interval_days=None,
        sale_interval_days_range=None,
        next_sale_window=None,
        median_discount_pct=None,
        discount_pct_range=None,
        confidence="insufficient_data",
        basis=basis,
    )


def _round(value: float) -> int:
    return int(value + 0.5)  # 0 이상의 값만 쓴다 (round()는 .5를 짝수로 보낸다)


def _median_and_range(values: list[int]) -> tuple[int, IntRange]:
    """중앙값과 범위(25~75% 구간, 값이 적으면 최소~최대)."""
    if len(values) < QUARTILE_MIN_VALUES:
        low, high = min(values), max(values)
    else:
        low, _, high = quantiles(values, n=4, method="inclusive")
    return _round(median(values)), IntRange(low=_round(low), high=_round(high))


def _next_window(last_start: date, interval: IntRange, today: date) -> DateWindow:
    start = last_start + timedelta(days=interval.low)
    end = last_start + timedelta(days=interval.high)
    if end < today:  # 예상 기간이 모두 지났으면 곧 올 것으로 본다
        start, end = today, today + timedelta(days=FALLBACK_NEXT_DAYS)
    start = max(start, today)
    return DateWindow(start=start.isoformat(), end=end.isoformat())


def _predict(game_id: int, days: list[Day], now: datetime) -> PredictionOut:
    if len(days) < MIN_HISTORY_DAYS:
        return _insufficient_prediction(game_id, "가격 이력이 부족해요")
    events = sale_events(_recent(days, now))
    if len(events) < 2:  # 간격을 구하려면 최소 2회가 필요하다
        return _insufficient_prediction(
            game_id, "최근 2년 할인이 2회 미만이라 주기를 구할 수 없어요"
        )
    gaps = [(b.start - a.start).days for a, b in zip(events, events[1:], strict=False)]
    interval, interval_range = _median_and_range(gaps)
    discount, discount_range = _median_and_range([e.max_pct for e in events])
    return PredictionOut(
        game_id=game_id,
        median_sale_interval_days=interval,
        sale_interval_days_range=interval_range,
        next_sale_window=_next_window(events[-1].start, interval_range, now.date()),
        median_discount_pct=discount,
        discount_pct_range=discount_range,
        confidence=_confidence(len(events)),
        basis=f"최근 2년 할인 {len(events)}회 기준",
    )


def get_prediction(db: Session, game_id: int, now: datetime | None = None) -> PredictionOut:
    games.ensure_exists(db, game_id)
    days, _ = daily_series(db, game_id)
    return _predict(game_id, days, _now(now))


def upcoming_predictions(
    db: Session, game_ids: Sequence[int], now: datetime | None = None
) -> dict[int, tuple[PredictionOut, int]]:
    """여러 게임의 다음 할인 예측을 한 번의 조회로 구한다. {game_id: (예측, 현재 할인율)}.

    예측할 수 없는 게임(이력 부족)은 넣지 않는다.
    """
    now = _now(now)
    by_game: dict[int, list[PriceHistory]] = {}
    rows = db.scalars(
        select(PriceHistory)
        .where(PriceHistory.game_id.in_(list(game_ids)))
        .order_by(PriceHistory.collected_at, PriceHistory.id)
    )
    for r in rows:
        by_game.setdefault(r.game_id, []).append(r)
    found: dict[int, tuple[PredictionOut, int]] = {}
    for game_id, game_rows in by_game.items():
        days, _ = _daily_series(game_rows)
        prediction = _predict(game_id, days, now)
        if prediction.next_sale_window is not None:
            found[game_id] = (prediction, days[-1].discount_pct)
    return found


def get_timing(db: Session, game_id: int, now: datetime | None = None) -> TimingOut:
    games.ensure_exists(db, game_id)
    now = _now(now)
    days, has_other = daily_series(db, game_id)
    if len(days) < MIN_HISTORY_DAYS:
        reason = (
            "콘솔은 가격 이력이 짧아 아직 판단하기 어려워요."
            if not days and has_other
            else "가격 이력이 부족해 아직 판단하기 어려워요."
        )
        return TimingOut(
            game_id=game_id,
            verdict="insufficient_data",
            reason=reason,
            current_krw=None,
            lowest_krw=None,
            lowest_date=None,
            vs_lowest_pct=None,
            sale_count_2y=None,
        )

    current = days[-1]
    low = min(days, key=lambda d: (d.price_krw, d.day))  # 역대(전체 이력) 최저가, 동점은 이른 날짜
    near_low = current.price_krw <= low.price_krw * NEAR_LOW_RATIO
    # 최저가가 '내려간 가격'일 때만 사라고 한다. 가격이 한 번도 안 변한 게임은
    # 현재가=최저가=정가라서 근처 여부만 보면 정가에도 buy_now가 된다.
    # 스토어가 할인율을 주지 않는 행(다나와 등)은 discount_pct가 비어 있으므로,
    # 할인율(≥10%) 또는 이력에서 가격이 실제로 내려간 흔적(최고가 대비)을 본다.
    highest = max(d.price_krw for d in days)
    dipped = low.price_krw <= highest * (1 - LOW_DIP_MIN_PCT / 100)
    on_sale = current.discount_pct >= NEUTRAL_MIN_PCT or dipped
    # 최저가가 0원이면 비율을 구할 수 없다(0으로 나눔). 계속 무료면 0%, 무료였다가 유료면 None.
    if low.price_krw > 0:
        vs_lowest_pct: int | None = round((current.price_krw / low.price_krw - 1) * 100)
    else:
        vs_lowest_pct = 0 if current.price_krw == 0 else None

    verdict: Literal["buy_now", "neutral", "wait"]
    if current.price_krw == 0:
        verdict, reason = "buy_now", "무료예요. 지금 받아 두면 돼요."
    elif near_low and on_sale:
        same = current.price_krw == low.price_krw
        verdict = "buy_now"
        reason = (
            "역대 최저가와 같은 가격이에요. 지금 사도 손해가 적어요."
            if same
            else "역대 최저가에 가까운 가격이에요. 지금 사도 손해가 적어요."
        )
    elif current.discount_pct >= NEUTRAL_MIN_PCT:
        verdict = "neutral"
        reason = (
            f"할인 중이지만 역대 최저가({low.price_krw:,}원)보다는 높아요. "
            "급하지 않다면 더 기다려도 좋아요."
        )
    else:
        verdict, reason = "wait", "정가에 가까워요."
        predicted = _predict(game_id, days, now)
        window = predicted.next_sale_window
        if window is not None:
            when = (
                f"{window.start} 전후로"
                if window.start == window.end
                else f"{window.start} ~ {window.end} 사이로"
            )
            reason += f" 다음 할인은 {when} 예상돼요."

    return TimingOut(
        game_id=game_id,
        verdict=verdict,
        reason=reason,
        current_krw=current.price_krw,
        lowest_krw=low.price_krw,
        lowest_date=low.day.isoformat(),
        vs_lowest_pct=vs_lowest_pct,
        sale_count_2y=len(sale_events(_recent(days, now))),
    )
