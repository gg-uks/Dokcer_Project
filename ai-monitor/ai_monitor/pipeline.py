"""③ 데이터 파이프라인 이상 탐지 — "데이터가 제대로 흐르고 있는가"를 수집 → 정제 → 저장 순서로 본다.

  수집  raw.* 토픽에 들어온 메시지 수 (1시간)  vs  어제 같은 시간   → 급감 · 멈춤
  정제  raw 는 들어오는데 refined.* 가 0     → 정제 멈춤
        refined.unmatched (게임 매칭 실패) 급증
  저장  price_history 에 들어온 가격이 직전 값의 10% 미만 · 3배 초과 · 0원  → 가격 이상값
        (MariaDB 읽기 전용 복제본에서 SELECT 만)
  판단  규칙으로 찾고, AI 가 "수집기 문제 / 실제 세일 / 정제 문제"를 해석한다.
        같은 이상은 6시간 안에 다시 알리지 않는다.

수집기 · 정제 코드는 고치지 않는다 (kafka-exporter 지표와 DB 만 읽는다).
"""

import asyncio
import time
from dataclasses import dataclass, field

import httpx

from ai_monitor import actions, llm, prom, store
from ai_monitor.actions import Proposal
from ai_monitor.config import get_settings

OFFSET = "kafka_topic_partition_current_offset"
RAW_Q = f'sum by (topic) (increase({OFFSET}{{topic=~"raw\\\\..+"}}[1h]))'
RAW_Y_Q = f'sum by (topic) (increase({OFFSET}{{topic=~"raw\\\\..+"}}[1h] offset 1d))'
REFINED_Q = f'sum(increase({OFFSET}{{topic=~"refined\\\\..+",topic!="refined.unmatched"}}[1h]))'
UNMATCHED_Q = f'sum(increase({OFFSET}{{topic="refined.unmatched"}}[1h]))'
UNMATCHED_Y_Q = f'sum(increase({OFFSET}{{topic="refined.unmatched"}}[1h] offset 1d))'

# 토픽 → 그 토픽을 만드는 수집기 서비스 (조치 버튼용, 허용 목록에 있는 것만 버튼이 된다)
COLLECTORS = {
    "raw.price": ["collector-itad-price", "collector-itad-history"],
    "raw.console": ["collector-danawa"],
    "raw.steam": [
        "collector-steam-details",
        "collector-steam-players",
        "collector-steam-review-summary",
        "collector-steam-reviews",
    ],
    "raw.igdb": ["collector-igdb"],
}
STAGE = {"collect": "수집", "refine": "정제", "store": "저장"}

PRICE_SQL = """
SELECT t.game_id, COALESCE(g.name_ko, g.name) AS name, t.store, t.platform,
       t.price_krw, t.prev_krw, t.regular_krw, t.discount_pct, t.collected_at
FROM (
  SELECT game_id, store, edition, platform, item_condition, price_krw, regular_krw,
         discount_pct, collected_at,
         LAG(price_krw) OVER (PARTITION BY game_id, store, edition, platform, item_condition
                              ORDER BY collected_at) AS prev_krw
  FROM price_history
  WHERE collected_at >= UTC_TIMESTAMP() - INTERVAL 2 DAY
) t
LEFT JOIN games g ON g.game_id = t.game_id
WHERE t.collected_at >= UTC_TIMESTAMP() - INTERVAL %s MINUTE
  AND t.prev_krw > 0
  AND (t.price_krw <= 0 OR t.price_krw < t.prev_krw * 0.1 OR t.price_krw > t.prev_krw * 3)
ORDER BY t.collected_at DESC
LIMIT 15
"""


@dataclass
class Anomaly:
    key: str  # 중복 알림 방지용
    stage: str  # collect | refine | store
    level: str  # warn | crit
    text: str
    proposals: list[Proposal] = field(default_factory=list)


async def _q(client: httpx.AsyncClient, query: str) -> list[dict] | None:
    try:
        return await prom.instant(client, query)
    except Exception:  # noqa: BLE001
        return None


def _by_topic(result: list[dict] | None) -> dict[str, float]:
    return {r["metric"].get("topic", "?"): float(r["value"][1]) for r in result or []}


def _one(result: list[dict] | None) -> float | None:
    return float(result[0]["value"][1]) if result else None


def _collector_buttons(topic: str) -> list[Proposal]:
    names = COLLECTORS.get(topic, []) + ["collector"]  # dev 는 collector 하나
    return [Proposal("restart", n) for n in names if n in actions.services()]


async def kafka_checks() -> list[Anomaly]:
    ratio = get_settings().pipeline_drop_ratio
    async with httpx.AsyncClient() as client:
        raw, raw_y, refined, unm, unm_y = await asyncio.gather(
            *(_q(client, q) for q in (RAW_Q, RAW_Y_Q, REFINED_Q, UNMATCHED_Q, UNMATCHED_Y_Q))
        )
    if raw is None:  # Prometheus 또는 kafka-exporter 없음
        return []
    now, yday = _by_topic(raw), _by_topic(raw_y)
    out: list[Anomaly] = []
    for topic, before in yday.items():
        cur = now.get(topic, 0.0)
        if before < 10:  # 어제도 거의 없던 시간대는 비교하지 않는다 (배치 수집 시간표)
            continue
        if cur == 0:
            out.append(
                Anomaly(
                    f"collect-stop:{topic}",
                    "collect",
                    "crit",
                    f"{topic} 수집 멈춤 — 최근 1시간 0건 (어제 같은 시간 {before:.0f}건)",
                    _collector_buttons(topic),
                )
            )
        elif cur < before * ratio:
            out.append(
                Anomaly(
                    f"collect-drop:{topic}",
                    "collect",
                    "warn",
                    f"{topic} 수집량 급감 — 최근 1시간 {cur:.0f}건 (어제 {before:.0f}건의 "
                    f"{cur / before:.0%})",
                    _collector_buttons(topic),
                )
            )
    raw_total, ref_total = sum(now.values()), _one(refined)
    if raw_total >= 10 and ref_total == 0:
        buttons = [Proposal("restart", "refiner")]
        out.append(
            Anomaly(
                "refine-stop",
                "refine",
                "crit",
                f"정제 멈춤 — raw 는 1시간에 {raw_total:.0f}건 들어오는데 refined.* 는 0건",
                [p for p in buttons if actions.validate(p)],
            )
        )
    u, uy = _one(unm), _one(unm_y) or 0.0
    if u is not None and u >= 50 and u > max(uy, 1) * 3:
        out.append(
            Anomaly(
                "refine-unmatched",
                "refine",
                "warn",
                f"게임 매칭 실패 급증 — refined.unmatched 1시간 {u:.0f}건 (어제 {uy:.0f}건)",
            )
        )
    return out


def _price_rows() -> list[dict]:
    import pymysql

    s = get_settings()
    conn = pymysql.connect(
        host=s.mariadb_read_host,
        port=s.mariadb_port,
        user=s.mariadb_user,
        password=s.mariadb_password,
        database=s.mariadb_db,
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        read_timeout=20,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute(PRICE_SQL, (max(get_settings().pipeline_check_min, 30),))
            return list(cur.fetchall())
    finally:
        conn.close()


async def price_checks() -> list[Anomaly]:
    if not get_settings().pipeline_price_check:
        return []
    try:
        rows = await asyncio.to_thread(_price_rows)
    except Exception as e:  # noqa: BLE001 — DB 를 못 읽으면 이 점검만 건너뛴다
        print(f"[pipeline] 가격 점검 건너뜀 {type(e).__name__}: {str(e)[:120]}")
        return []
    out = []
    for r in rows:
        prev, cur = int(r["prev_krw"]), int(r["price_krw"])
        change = "0원" if cur <= 0 else f"{cur / prev:.0%}"
        regular = f" · 정가 {r['regular_krw']:,}원" if r.get("regular_krw") else ""
        disc = f" · 할인율 {r['discount_pct']}%" if r.get("discount_pct") is not None else ""
        out.append(
            Anomaly(
                f"price:{r['game_id']}:{r['store']}:{r['platform']}:{cur}",
                "store",
                "warn",
                f"가격 이상값 — {r.get('name') or r['game_id']} ({r['store']}/{r['platform']}) "
                f"{prev:,}원 → {cur:,}원 (직전의 {change}){regular}{disc}",
            )
        )
    return out


async def check() -> list[Anomaly]:
    found = await asyncio.gather(kafka_checks(), price_checks())
    return [a for group in found for a in group]


def new_only(found: list[Anomaly], hours: int = 6) -> list[Anomaly]:
    """6시간 안에 이미 알린 이상은 뺀다."""
    seen: dict[str, float] = store.load("pipeline_seen", {})
    now = time.time()
    fresh = [a for a in found if now - seen.get(a.key, 0) > hours * 3600]
    for a in fresh:
        seen[a.key] = now
    store.save("pipeline_seen", {k: v for k, v in seen.items() if now - v < 7 * 86400})
    return fresh


PROMPT = """{header}
데이터 파이프라인(수집 → Kafka raw.* → 정제 → refined.* → DB)에서 아래 이상이 발견됐다.
각 항목이 '수집기 문제', '정제 문제', '실제 변화(세일 · 이벤트 등 정상)', '확인 필요'
중 무엇인지 판단한다.
가격 이상값은 정가 · 할인율이 함께 바뀌었으면 실제 세일일 가능성이 높다. 정가는 그대로인데 가격만
크게 바뀌었거나 0원이면 수집 · 환율 · 파싱 문제를 의심한다.
반드시 다음 JSON 하나만 출력한다:
{{"summary": "전체 판단 한두 문장",
  "items": [{{"no": 번호, "judgement": "수집기 문제|정제 문제|실제 변화|확인 필요",
             "reason": "근거 한 문장", "action": "사람이 할 일 한 문장"}}]}}

[이상 목록]
{items}
"""


async def interpret(found: list[Anomaly]) -> dict | None:
    items = "\n".join(f"{n}. [{STAGE[a.stage]}] {a.text}" for n, a in enumerate(found, 1))
    return await llm.ask(PROMPT.format(header=llm.header(), items=items), "items")


def render(found: list[Anomaly], ai: dict | None) -> tuple[str, list[dict]]:
    """(text, blocks)"""
    icon = "🔴" if any(a.level == "crit" for a in found) else "🟡"
    title = f"{icon} 데이터 파이프라인 이상 {len(found)}건"
    judged = {int(i.get("no", 0)): i for i in (ai or {}).get("items", []) if isinstance(i, dict)}
    stages = {a.stage for a in found}
    chain = "  →  ".join(
        f"{'🔴' if s in stages else '🟢'} {STAGE[s]}" for s in ("collect", "refine", "store")
    )
    lines = []
    for n, a in enumerate(found, 1):
        line = f"{'🔴' if a.level == 'crit' else '🟡'} *[{STAGE[a.stage]}]* {a.text}"
        if j := judged.get(n):
            line += f"\n      ↳ AI: *{j.get('judgement', '')}* — {j.get('reason', '')}"
            if j.get("action"):
                line += f" / {j['action']}"
        lines.append(line)
    body = "\n".join(lines)
    summary = (ai or {}).get("summary") or "AI 해석 없음 — 규칙으로 찾은 항목입니다."
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": title}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*데이터 흐름*\n{chain}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*판단* {summary}"[:2900]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": body[:2900]}},
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "기준: 어제 같은 시간 대비 수집량 · raw→refined 흐름 · 직전 가격 대비 "
                    "10% 미만/3배 초과/0원 · 같은 이상은 6시간에 한 번",
                }
            ],
        },
    ]
    return f"*{title}*\n{chain}\n{summary}\n{body}", blocks


async def loop() -> None:
    minutes = get_settings().pipeline_check_min
    if minutes <= 0:
        return
    await asyncio.sleep(90)
    from ai_monitor.main import send  # 순환 import 방지

    while True:
        try:
            fresh = new_only(await check())
            if fresh:
                ai = await interpret(fresh)
                text, blocks = render(fresh, ai)
                proposals = [p for a in fresh for p in a.proposals]
                await send(text, list(dict.fromkeys(proposals))[:5], blocks=blocks)
                print(f"[pipeline] 이상 {len(fresh)}건 알림")
        except Exception as e:  # noqa: BLE001
            print(f"[pipeline] 점검 실패 {type(e).__name__}: {e}")
        await asyncio.sleep(minutes * 60)
