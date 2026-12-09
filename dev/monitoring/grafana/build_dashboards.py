# ruff: noqa: E501 — PromQL · 대시보드 설명 문자열은 잘라 쓰면 오히려 읽기 어렵다
"""겜누리 Grafana 대시보드 4개를 JSON 으로 만든다 (대시보드 = 코드, PR 로 리뷰).

    python dev/monitoring/grafana/build_dashboards.py     # dashboards/*.json 다시 생성

Grafana 화면에서 고친 내용은 재시작하면 이 JSON 으로 되돌아간다 (provisioning).
화면에서 바꾸고 싶은 게 생기면 이 파일을 고치고 다시 실행한다.

  01 겜누리 전체 현황        서비스 상태 · 요청 · 응답 시간 · 5xx · 4대 리소스 · 울리는 경보
  02 데이터 파이프라인       수집(raw.*) → Kafka → 정제(refined.*) → Connect → DB
  03 노드 · 컨테이너         노드별 CPU/메모리/디스크/네트워크 · 컨테이너 순위 · OOM
  04 AI 모니터링             경보 · AI 호출 · 자동 감시 · Slack 조치
"""

import json
from pathlib import Path

OUT = Path(__file__).parent / "dashboards"
DS = {"type": "prometheus", "uid": "prometheus"}
USER_REQ = 'job="backend",handler!~"/metrics|/health.*"'
NODE = 'job="node"'
FS = 'fstype!~"tmpfs|overlay|squashfs|nsfs",mountpoint=~"/|/var/lib/docker|/BACKUP.*"'
NIC = 'device!~"lo|veth.*|docker.*|br-.*|vxlan.*"'
CT = 'job="cadvisor",name!=""'
SVC = "container_label_com_docker_swarm_service_name,container_label_com_docker_compose_service"
# 컨테이너 이름(svc 라벨): swarm 서비스 이름을 넣고, compose 서비스 이름이 있으면 그걸로 덮는다
CT_NAME = (
    'label_replace(label_replace({q}, "svc", "$1", "container_label_com_docker_swarm_service_name", "(.+)"), '
    '"svc", "$1", "container_label_com_docker_compose_service", "(.+)")'
)


class Board:
    def __init__(self, uid: str, title: str, description: str, tags: list[str]) -> None:
        self.uid, self.title, self.description, self.tags = uid, title, description, tags
        self.panels: list[dict] = []
        self.variables: list[dict] = []
        self.y = 0
        self.x = 0
        self.row_h = 0
        self.next_id = 1

    # ── 배치: 한 줄(24칸)에 왼쪽부터 채운다 ──
    def _place(self, w: int, h: int) -> dict:
        if self.x + w > 24:
            self.y += self.row_h
            self.x, self.row_h = 0, 0
        pos = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        return pos

    def newline(self) -> None:
        if self.x:
            self.y += self.row_h
            self.x, self.row_h = 0, 0

    def _add(self, panel: dict, w: int, h: int) -> dict:
        panel.update(id=self.next_id, gridPos=self._place(w, h), datasource=DS)
        self.next_id += 1
        self.panels.append(panel)
        return panel

    def row(self, title: str) -> None:
        self.newline()
        self.panels.append(
            {
                "type": "row",
                "title": title,
                "id": self.next_id,
                "collapsed": False,
                "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1},
                "panels": [],
            }
        )
        self.next_id += 1
        self.y += 1

    def text(self, md: str, w: int = 24, h: int = 3) -> None:
        self._add(
            {"type": "text", "title": "", "options": {"mode": "markdown", "content": md}}, w, h
        )

    def stat(
        self,
        title: str,
        expr: str,
        unit: str = "short",
        thresholds: list[tuple[float | None, str]] | None = None,
        w: int = 4,
        h: int = 4,
        desc: str = "",
        decimals: int | None = None,
        mappings: list[dict] | None = None,
    ) -> None:
        steps = [{"value": v, "color": c} for v, c in (thresholds or [(None, "green")])]
        defaults: dict = {
            "unit": unit,
            "thresholds": {"mode": "absolute", "steps": steps},
            "color": {"mode": "thresholds"},
            "mappings": mappings or [],
            "noValue": "측정 안 함",
        }
        if decimals is not None:
            defaults["decimals"] = decimals
        self._add(
            {
                "type": "stat",
                "title": title,
                "description": desc,
                "targets": [{"refId": "A", "expr": expr, "instant": True}],
                "fieldConfig": {"defaults": defaults, "overrides": []},
                "options": {
                    "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    "colorMode": "background",
                    "graphMode": "none",
                    "textMode": "value_and_name" if "{{" in expr else "auto",
                },
            },
            w,
            h,
        )

    def series(
        self,
        title: str,
        targets: list[tuple[str, str]],
        unit: str = "short",
        w: int = 12,
        h: int = 8,
        desc: str = "",
        thresholds: list[tuple[float | None, str]] | None = None,
        stack: bool = False,
        bars: bool = False,
    ) -> None:
        defaults: dict = {
            "unit": unit,
            "custom": {
                "drawStyle": "bars" if bars else "line",
                "lineWidth": 2,
                "fillOpacity": 60 if bars else 10,
                "showPoints": "never",
                "stacking": {"mode": "normal" if stack else "none"},
                "spanNulls": True,
            },
            "noValue": "측정 안 함",
        }
        if thresholds:
            defaults["thresholds"] = {
                "mode": "absolute",
                "steps": [{"value": v, "color": c} for v, c in thresholds],
            }
            defaults["custom"]["thresholdsStyle"] = {"mode": "dashed"}
        self._add(
            {
                "type": "timeseries",
                "title": title,
                "description": desc,
                "targets": [
                    {"refId": chr(65 + i), "expr": e, "legendFormat": legend}
                    for i, (e, legend) in enumerate(targets)
                ],
                "fieldConfig": {"defaults": defaults, "overrides": []},
                "options": {
                    "legend": {
                        "displayMode": "table",
                        "placement": "right",
                        "calcs": ["lastNotNull", "max"],
                    },
                    "tooltip": {"mode": "multi", "sort": "desc"},
                },
            },
            w,
            h,
        )

    def bars(
        self,
        title: str,
        expr: str,
        legend: str,
        unit: str = "short",
        w: int = 12,
        h: int = 8,
        desc: str = "",
        thresholds: list[tuple[float | None, str]] | None = None,
    ) -> None:
        steps = [{"value": v, "color": c} for v, c in (thresholds or [(None, "blue")])]
        self._add(
            {
                "type": "bargauge",
                "title": title,
                "description": desc,
                "targets": [{"refId": "A", "expr": expr, "legendFormat": legend, "instant": True}],
                "fieldConfig": {
                    "defaults": {
                        "unit": unit,
                        "thresholds": {"mode": "absolute", "steps": steps},
                        "color": {"mode": "thresholds"},
                        "noValue": "측정 안 함",
                    },
                    "overrides": [],
                },
                "options": {
                    "orientation": "horizontal",
                    "displayMode": "gradient",
                    "showUnfilled": True,
                    "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                },
            },
            w,
            h,
        )

    def table(
        self,
        title: str,
        expr: str,
        columns: dict[str, str],
        w: int = 12,
        h: int = 8,
        desc: str = "",
        value_name: str = "값",
        unit: str = "short",
    ) -> None:
        """columns: {라벨 이름: 화면 이름}. 나머지 라벨은 숨긴다."""
        rename = {**columns, "Value": value_name}
        self._add(
            {
                "type": "table",
                "title": title,
                "description": desc,
                "targets": [{"refId": "A", "expr": expr, "instant": True, "format": "table"}],
                "transformations": [
                    {
                        "id": "organize",
                        "options": {
                            "excludeByName": {"Time": True, "__name__": True},
                            "includeByName": {k: True for k in rename},
                            "renameByName": rename,
                        },
                    }
                ],
                "fieldConfig": {"defaults": {"unit": unit, "noValue": "없음"}, "overrides": []},
                "options": {"showHeader": True, "footer": {"show": False}},
            },
            w,
            h,
        )

    def var(self, name: str, label: str, query: str, include_all: bool = True) -> None:
        self.variables.append(
            {
                "name": name,
                "label": label,
                "type": "query",
                "datasource": DS,
                "query": {"query": query, "refId": "v"},
                "definition": query,
                "refresh": 2,
                "includeAll": include_all,
                "multi": True,
                "allValue": ".*",
                "current": {"selected": True, "text": "All", "value": "$__all"},
                "sort": 1,
            }
        )

    def json(self) -> dict:
        return {
            "uid": self.uid,
            "title": self.title,
            "description": self.description,
            "tags": ["gamenuri", *self.tags],
            "timezone": "browser",
            "refresh": "30s",
            "time": {"from": "now-3h", "to": "now"},
            "schemaVersion": 39,
            "editable": True,
            "graphTooltip": 1,
            "panels": self.panels,
            "templating": {"list": self.variables},
            "links": [
                {"title": t, "type": "link", "url": f"/d/{u}", "icon": "dashboard"}
                for u, t in LINKS
                if u != self.uid
            ],
            "annotations": {"list": []},
        }


LINKS = [
    ("gamenuri-overview", "01 전체 현황"),
    ("gamenuri-pipeline", "02 데이터 파이프라인"),
    ("gamenuri-nodes", "03 노드 · 컨테이너"),
    ("gamenuri-ai", "04 AI 모니터링"),
]
RED = [(None, "green"), (0.8, "orange"), (0.9, "red")]
CPU_T = [(None, "green"), (0.75, "orange"), (0.9, "red")]


# ── 01 전체 현황 ─────────────────────────────────────────────────────


def overview() -> Board:
    b = Board(
        "gamenuri-overview",
        "01 겜누리 전체 현황",
        "서비스가 살아 있는지 · 빠른지 · 오류가 없는지, 그리고 서버 자원에 여유가 있는지 한눈에.",
        ["overview"],
    )
    b.text(
        "**보는 순서** ① 위 숫자가 모두 초록이면 정상 → ② 빨강/주황이 있으면 아래 그래프에서 *언제부터* "
        "*어느 서비스*인지 확인 → ③ 자세한 원인은 **02 파이프라인 · 03 노드·컨테이너**, 대응 기록은 **04 AI 모니터링**. "
        "개발 환경은 api 1개가 서비스 5개 이름을 모두 받아서 요청 수가 5배로 보일 수 있다.",
        h=2,
    )
    b.row("서비스 상태 (지금)")
    b.stat(
        "살아 있는 백엔드",
        'count(up{job="backend"} == 1)',
        thresholds=[(None, "red"), (1, "orange"), (5, "green")],
        desc="백엔드 5개(user · game · price · review · event) 중 응답하는 수",
    )
    b.stat(
        "초당 요청",
        f"sum(rate(http_requests_total{{{USER_REQ}}}[5m]))",
        "reqps",
        decimals=1,
        desc="Prometheus 수집 · 상태 확인 요청은 뺀 사용자 요청",
    )
    b.stat(
        "p95 응답 시간",
        'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{job="backend"}[5m])))',
        "s",
        thresholds=[(None, "green"), (0.5, "orange"), (1.5, "red")],
        desc="요청 100개 중 95개가 이 시간 안에 끝남. 1.5초를 넘으면 BackendSlow 경보",
    )
    b.stat(
        "5xx 비율",
        f'(sum(rate(http_requests_total{{{USER_REQ},status=~"5.."}}[5m])) or vector(0)) '
        f"/ sum(rate(http_requests_total{{{USER_REQ}}}[5m]))",
        "percentunit",
        thresholds=[(None, "green"), (0.01, "orange"), (0.05, "red")],
        desc="서버 오류 비율. 5%를 넘으면 BackendHigh5xx 경보",
    )
    b.stat(
        "울리는 경보",
        'count(ALERTS{alertstate="firing"}) or vector(0)',
        thresholds=[(None, "green"), (1, "red")],
        desc="지금 firing 중인 Prometheus 경보 수",
    )
    b.stat(
        "내려간 수집 대상",
        "count(up == 0) or vector(0)",
        thresholds=[(None, "green"), (1, "red")],
        desc="Prometheus 가 지표를 못 가져오는 대상 수 (Status → Targets)",
    )
    b.row("서버 자원 (노드 중 가장 높은 값)")
    b.stat(
        "CPU",
        f'max(1 - avg by (instance) (rate(node_cpu_seconds_total{{{NODE},mode="idle"}}[5m])))',
        "percentunit",
        CPU_T,
        w=6,
        decimals=0,
    )
    b.stat(
        "메모리",
        f"max(1 - node_memory_MemAvailable_bytes{{{NODE}}} / node_memory_MemTotal_bytes{{{NODE}}})",
        "percentunit",
        RED,
        w=6,
        decimals=0,
    )
    b.stat(
        "디스크",
        f"max(1 - node_filesystem_avail_bytes{{{NODE},{FS}}} / node_filesystem_size_bytes{{{NODE},{FS}}})",
        "percentunit",
        RED,
        w=6,
        decimals=0,
    )
    b.stat(
        "네트워크 오류 · 드롭",
        f"sum(rate(node_network_receive_errs_total{{{NODE},{NIC}}}[5m]) + rate(node_network_transmit_errs_total{{{NODE},{NIC}}}[5m]) "
        f"+ rate(node_network_receive_drop_total{{{NODE},{NIC}}}[5m]))",
        "pps",
        [(None, "green"), (0.1, "orange"), (10, "red")],
        w=6,
        decimals=1,
    )
    b.row("추이")
    b.series(
        "서비스별 초당 요청",
        [(f"sum by (service) (rate(http_requests_total{{{USER_REQ}}}[5m]))", "{{service}}")],
        "reqps",
        w=8,
    )
    b.series(
        "서비스별 p95 응답 시간",
        [
            (
                'histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket{job="backend"}[5m])))',
                "{{service}}",
            )
        ],
        "s",
        w=8,
        thresholds=[(None, "green"), (1.5, "red")],
    )
    b.series(
        "서비스별 5xx 비율",
        [
            (
                f'sum by (service) (rate(http_requests_total{{{USER_REQ},status=~"5.."}}[5m])) '
                f"/ sum by (service) (rate(http_requests_total{{{USER_REQ}}}[5m]))",
                "{{service}}",
            )
        ],
        "percentunit",
        w=8,
        thresholds=[(None, "green"), (0.05, "red")],
    )
    b.row("무엇이 · 어디서")
    b.bars(
        "많이 쓰인 API (최근 1시간)",
        f"topk(10, sum by (handler) (increase(http_requests_total{{{USER_REQ}}}[1h])))",
        "{{handler}}",
        desc="⑩ API 사용 순위와 같은 값",
    )
    b.table(
        "울리는 경보",
        'ALERTS{alertstate="firing"}',
        {"alertname": "경보", "severity": "심각도", "service": "서비스", "instance": "대상"},
        desc="해결되면 사라진다. 자세한 판단은 Slack #ai-모니터링",
    )
    b.table(
        "수집 대상 상태",
        "up",
        {"job": "종류", "instance": "대상", "service": "서비스"},
        w=24,
        h=7,
        value_name="상태 (1=정상, 0=내려감)",
    )
    return b


# ── 02 데이터 파이프라인 ─────────────────────────────────────────────


def pipeline() -> Board:
    b = Board(
        "gamenuri-pipeline",
        "02 데이터 파이프라인",
        "수집 → Kafka → 정제 → 저장. 데이터가 어디서 와서 어디로 가는지, 어디서 막혔는지.",
        ["pipeline"],
    )
    b.text(
        "```\n수집기(collector) ─raw.*─▶ Kafka ─▶ 정제(refiner) ─refined.*─▶ Kafka ─▶ Kafka Connect ─▶ MariaDB · MongoDB ─(Monstache)─▶ Elasticsearch\n```\n"
        "**읽는 법** 위에서 아래로 흐름 순서. *들어온 양*이 줄었는데 *밀린 메시지*가 늘면 뒤 단계가 막힌 것. "
        "개발 환경에는 kafka · connect exporter 가 없어 '측정 안 함'으로 보일 수 있다.",
        h=4,
    )
    b.row("지금 상태")
    b.stat(
        "Kafka 브로커",
        "kafka_brokers",
        thresholds=[(None, "red"), (2, "orange"), (3, "green")],
        desc="살아 있는 브로커 수 (운영 3)",
    )
    b.stat(
        "1시간 수집 (raw.*)",
        'sum(increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[1h]))',
        decimals=0,
        desc="수집기가 Kafka 에 보낸 원본 메시지 수",
    )
    b.stat(
        "1시간 정제 (refined.*)",
        'sum(increase(kafka_topic_partition_current_offset{topic=~"refined\\\\..+",topic!="refined.unmatched"}[1h]))',
        decimals=0,
        desc="정제 프로그램이 내보낸 메시지 수",
    )
    b.stat(
        "1시간 매칭 실패",
        'sum(increase(kafka_topic_partition_current_offset{topic="refined.unmatched"}[1h])) or vector(0)',
        thresholds=[(None, "green"), (50, "orange"), (500, "red")],
        decimals=0,
        desc="게임 ID 를 못 찾은 메시지 (refined.unmatched)",
    )
    b.stat(
        "밀린 메시지 (최대)",
        "max(kafka_consumergroup_lag_sum) or vector(0)",
        thresholds=[(None, "green"), (10000, "orange"), (100000, "red")],
        decimals=0,
        desc="아직 처리 못 한 메시지가 가장 많은 consumer 그룹의 수",
    )
    b.stat(
        "Connect 실패 작업",
        "sum(kafka_connect_task_failed) or vector(0)",
        thresholds=[(None, "green"), (1, "red")],
        desc="DB 에 저장하는 커넥터 중 실패한 작업 수",
    )
    b.row("① 수집 → Kafka")
    b.series(
        "토픽별 들어온 메시지 (5분당)",
        [
            (
                'sum by (topic) (increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[5m]))',
                "{{topic}}",
            )
        ],
        w=12,
        bars=True,
        stack=True,
        desc="수집기별 배치 시간에 막대가 솟는다. 평소 솟던 시간에 비어 있으면 수집기 확인",
    )
    b.series(
        "어제 같은 시간과 비교 (raw.* 1시간)",
        [
            (
                'sum(increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[1h]))',
                "오늘",
            ),
            (
                'sum(increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[1h] offset 1d))',
                "어제",
            ),
        ],
        w=12,
        desc="ai-monitor ③ 파이프라인 점검과 같은 기준 (어제의 20% 아래면 급감)",
    )
    b.row("② 정제")
    b.series(
        "raw 들어옴 vs refined 나감 (5분당)",
        [
            (
                'sum(increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[5m]))',
                "raw (들어옴)",
            ),
            (
                'sum(increase(kafka_topic_partition_current_offset{topic=~"refined\\\\..+",topic!="refined.unmatched"}[5m]))',
                "refined (나감)",
            ),
            (
                'sum(increase(kafka_topic_partition_current_offset{topic="refined.unmatched"}[5m]))',
                "매칭 실패",
            ),
        ],
        w=12,
        desc="raw 는 있는데 refined 가 0 이면 정제 멈춤",
    )
    b.series(
        "consumer 그룹별 밀린 메시지",
        [("sum by (consumergroup) (kafka_consumergroup_lag_sum)", "{{consumergroup}}")],
        w=12,
        thresholds=[(None, "green"), (10000, "orange")],
        desc="refiner = 정제, connect-* = DB 저장 커넥터",
    )
    b.row("③ 저장")
    b.series(
        "커넥터별 실패 작업",
        [("sum by (connector) (kafka_connect_task_failed)", "{{connector}}")],
        w=12,
        desc="0 이 아니면 Slack 경보에서 '실패 작업 재시작' 버튼",
    )
    b.series(
        "저장소 상태",
        [
            ("mysql_up", "MariaDB {{instance}}"),
            ("count(mongodb_rs_members_health == 1)", "MongoDB 정상 멤버 수"),
        ],
        w=12,
    )
    return b


# ── 03 노드 · 컨테이너 ───────────────────────────────────────────────


def nodes() -> Board:
    b = Board(
        "gamenuri-nodes",
        "03 노드 · 컨테이너",
        "서버(노드)별 CPU · 메모리 · 디스크 · 네트워크와 컨테이너별 사용량. 무엇이 자원을 먹는지.",
        ["nodes", "containers"],
    )
    b.var("node", "노드", f"label_values(node_uname_info{{{NODE}}}, instance)")
    n = f'{NODE},instance=~"$node"'
    b.row("4대 리소스 (노드별)")
    b.series(
        "CPU 사용률",
        [
            (
                f'1 - avg by (instance) (rate(node_cpu_seconds_total{{{n},mode="idle"}}[5m]))',
                "{{instance}}",
            )
        ],
        "percentunit",
        thresholds=CPU_T,
    )
    b.series(
        "메모리 사용률",
        [
            (
                f"1 - node_memory_MemAvailable_bytes{{{n}}} / node_memory_MemTotal_bytes{{{n}}}",
                "{{instance}}",
            )
        ],
        "percentunit",
        thresholds=RED,
    )
    b.series(
        "디스크 사용률",
        [
            (
                f"1 - node_filesystem_avail_bytes{{{n},{FS}}} / node_filesystem_size_bytes{{{n},{FS}}}",
                "{{instance}} {{mountpoint}}",
            )
        ],
        "percentunit",
        thresholds=RED,
    )
    b.series(
        "네트워크 처리량 · 오류",
        [
            (
                f"sum by (instance) (rate(node_network_receive_bytes_total{{{n},{NIC}}}[5m]))",
                "{{instance}} 받음",
            ),
            (
                f"sum by (instance) (rate(node_network_transmit_bytes_total{{{n},{NIC}}}[5m]))",
                "{{instance}} 보냄",
            ),
            (
                f"sum by (instance) (rate(node_network_receive_errs_total{{{n},{NIC}}}[5m]) "
                f"+ rate(node_network_receive_drop_total{{{n},{NIC}}}[5m]))",
                "{{instance}} 오류·드롭",
            ),
        ],
        "Bps",
    )
    b.table(
        "디스크가 가득 찰 때까지 (지난 6시간 추세)",
        f"(node_filesystem_avail_bytes{{{n},{FS}}} / clamp_min(-deriv(node_filesystem_avail_bytes{{{n},{FS}}}[6h]), 1e-9)) "
        f"/ 86400 < 30",
        {"instance": "노드", "mountpoint": "위치"},
        w=12,
        h=6,
        value_name="남은 일수",
        desc="30일 안에 가득 찰 곳만 보인다. 비어 있으면 여유 있음",
    )
    b.stat(
        "가동 시간 (가장 짧은 노드)",
        f"min(time() - node_boot_time_seconds{{{n}}})",
        "s",
        w=6,
        h=6,
        desc="최근에 재부팅된 노드가 있는지",
    )
    b.stat("노드 수", f"count(node_uname_info{{{n}}})", w=6, h=6)
    b.row("컨테이너")
    b.bars(
        "메모리 많이 쓰는 컨테이너",
        "topk(10, "
        + CT_NAME.format(q=f"sum by ({SVC}) (container_memory_working_set_bytes{{{CT}}})")
        + ")",
        "{{svc}}",
        "bytes",
        h=9,
    )
    b.bars(
        "CPU 많이 쓰는 컨테이너",
        "topk(10, "
        + CT_NAME.format(q=f"sum by ({SVC}) (rate(container_cpu_usage_seconds_total{{{CT}}}[5m]))")
        + ")",
        "{{svc}}",
        "short",
        h=9,
        desc="단위: 코어 (1 = CPU 1개를 꽉 씀)",
    )
    b.bars(
        "메모리 한도 대비 사용률",
        "topk(10, "
        + CT_NAME.format(
            q=f"sum by ({SVC}) (container_memory_working_set_bytes{{{CT}}}) "
            f"/ sum by ({SVC}) (container_spec_memory_limit_bytes{{{CT}}} > 0)"
        )
        + ")",
        "{{svc}}",
        "percentunit",
        h=9,
        thresholds=[(None, "green"), (0.8, "orange"), (0.9, "red")],
        desc="한도(limit)를 정한 컨테이너만. 90%를 넘으면 OOM 직전",
    )
    b.table(
        "최근 1시간 OOM (메모리 한도 초과로 재시작)",
        CT_NAME.format(q=f"sum by ({SVC}) (increase(container_oom_events_total{{{CT}}}[1h])) > 0"),
        {"svc": "컨테이너"},
        h=9,
        value_name="횟수",
    )
    b.series(
        "컨테이너 메모리 추이 (상위 5)",
        [
            (
                "topk(5, "
                + CT_NAME.format(q=f"sum by ({SVC}) (container_memory_working_set_bytes{{{CT}}})")
                + ")",
                "{{svc}}",
            )
        ],
        "bytes",
        w=24,
    )
    return b


# ── 04 AI 모니터링 ───────────────────────────────────────────────────


def ai() -> Board:
    b = Board(
        "gamenuri-ai",
        "04 AI 모니터링",
        "ai-monitor 가 무엇을 감지하고 · AI 를 몇 번 불렀고 · 사람이 Slack 에서 무엇을 조치했는지.",
        ["ai-monitor"],
    )
    b.text(
        "**흐름** Prometheus 경보 · 자동 감시(60초) → ai-monitor → AI 해석 → Slack #ai-모니터링 → 사람이 체크박스로 조치 → 복구 → 📝 장애 보고서.  "
        "숫자는 선택한 기간(오른쪽 위) 동안의 합계. ai-monitor 를 재시작하면 카운터가 0부터 다시 센다(increase 가 보정).",
        h=2,
    )
    m = 'job="ai-monitor"'
    b.row("선택한 기간 동안")

    def total(name: str) -> str:
        return f"sum(increase(ai_monitor_{name}_total{{{m}}}[$__range])) or vector(0)"

    b.stat("받은 경보", total("alerts"), decimals=0, desc="Alertmanager → /alerts")
    b.stat(
        "자동 감시 알림",
        total("watch_alerts"),
        decimals=0,
        desc="60초 점검에서 이상을 찾아 보낸 알림",
    )
    b.stat("정상 복구", total("watch_recovered"), decimals=0, thresholds=[(None, "green")])
    b.stat("AI 호출", total("ai_calls"), decimals=0, thresholds=[(None, "blue")])
    b.stat(
        "AI 실패",
        total("ai_fail"),
        decimals=0,
        thresholds=[(None, "green"), (1, "orange")],
        desc="429/503 등. 실패해도 규칙만으로 알림은 간다",
    )
    b.stat(
        "Slack 전송 실패", total("slack_fail"), decimals=0, thresholds=[(None, "green"), (1, "red")]
    )
    b.stat(
        "조치 실행",
        total("actions_run"),
        decimals=0,
        thresholds=[(None, "blue")],
        w=8,
        desc="Slack 체크박스로 실행한 재시작 · 디스크 정리 · 커넥터 재시작",
    )
    b.stat(
        "조치 실패",
        total("actions_fail"),
        decimals=0,
        thresholds=[(None, "green"), (1, "red")],
        w=8,
    )
    b.stat(
        "거부된 조치",
        total("actions_denied"),
        decimals=0,
        thresholds=[(None, "green"), (1, "orange")],
        w=8,
        desc="권한 없는 사람이 누름 · 허용 목록 밖",
    )
    b.row("추이 (1시간 단위)")
    b.series(
        "감지",
        [
            (f"sum(increase(ai_monitor_alerts_total{{{m}}}[1h]))", "받은 경보"),
            (f"sum(increase(ai_monitor_watch_alerts_total{{{m}}}[1h]))", "자동 감시 알림"),
            (f"sum(increase(ai_monitor_watch_recovered_total{{{m}}}[1h]))", "정상 복구"),
        ],
        bars=True,
    )
    b.series(
        "AI · 조치",
        [
            (f"sum(increase(ai_monitor_ai_calls_total{{{m}}}[1h]))", "AI 호출"),
            (f"sum(increase(ai_monitor_ai_fail_total{{{m}}}[1h]))", "AI 실패"),
            (f"sum(increase(ai_monitor_actions_run_total{{{m}}}[1h]))", "조치 실행"),
        ],
        bars=True,
    )
    b.row("ai-monitor 자체 상태")
    b.stat(
        "ai-monitor",
        f"up{{{m}}}",
        thresholds=[(None, "red"), (1, "green")],
        w=6,
        mappings=[{"type": "value", "options": {"0": {"text": "멈춤"}, "1": {"text": "동작 중"}}}],
    )
    b.stat(
        "Alertmanager → ai-monitor 전달 실패 (1시간)",
        'sum(increase(alertmanager_notifications_failed_total{integration="webhook"}[1h])) or vector(0)',
        thresholds=[(None, "green"), (1, "red")],
        w=9,
        decimals=0,
    )
    b.stat(
        "자동 감시 점검 횟수 (1시간)",
        f"sum(increase(ai_monitor_watch_runs_total{{{m}}}[1h])) or vector(0)",
        w=9,
        decimals=0,
        desc="WATCH_INTERVAL_SEC=60 이면 약 60. 0 이면 감시가 멈춘 것",
    )
    b.table(
        "지금 울리는 경보",
        'ALERTS{alertstate="firing"}',
        {"alertname": "경보", "severity": "심각도", "service": "서비스", "connector": "커넥터"},
        w=24,
        h=6,
    )
    return b


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for i, build in enumerate((overview, pipeline, nodes, ai), 1):
        board = build()
        path = OUT / f"0{i}-{board.uid.removeprefix('gamenuri-')}.json"
        path.write_text(
            json.dumps(board.json(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print(f"{path.name}: 패널 {sum(p['type'] != 'row' for p in board.panels)}개")


if __name__ == "__main__":
    main()
