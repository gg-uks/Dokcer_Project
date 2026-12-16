# ruff: noqa: E501 — PromQL · 대시보드 설명 문자열은 잘라 쓰면 오히려 읽기 어렵다
"""겜누리 Grafana 대시보드 4개를 JSON 으로 만든다 (대시보드 = 코드, PR 로 리뷰).

    python deploy/config/grafana/build_dashboards.py     # dashboards/*.json 다시 생성

운영(stack config)과 개발(dev compose)이 같은 JSON 을 쓴다.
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
LOKI = {"type": "loki", "uid": "loki"}
INFINITY = {"type": "yesoreyeram-infinity-datasource", "uid": "infinity"}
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
        self.refresh = "10s"  # 기본 새로고침 (관제 현황판은 5s)
        self.ds = DS  # 다음 패널의 데이터 출처 (로그 패널은 LOKI)
        self.at: tuple[int, int, int, int] | None = (
            None  # 다음 패널 위치를 직접 정할 때 (x, y, w, h)
        )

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
        if self.at:
            x, y, w, h = self.at
            pos = {"x": x, "y": y, "w": w, "h": h}
            self.at = None
        else:
            pos = self._place(w, h)
        panel.update(id=self.next_id, gridPos=pos, datasource=self.ds)
        for t in panel.get("targets", []):
            t.setdefault("datasource", self.ds)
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
        text_mode: str = "",
    ) -> None:
        steps = [{"value": v, "color": c} for v, c in (thresholds or [(None, "green")])]
        no_data = {  # 데이터가 없으면 회색 '측정 안 함' (빨강이면 장애처럼 보인다)
            "type": "special",
            "options": {"match": "null", "result": {"text": "측정 안 함", "color": "#56606E"}},
        }
        defaults: dict = {
            "unit": unit,
            "thresholds": {"mode": "absolute", "steps": steps},
            "color": {"mode": "thresholds"},
            "mappings": [*(mappings or []), no_data],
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
                    "textMode": text_mode or ("value_and_name" if "{{" in expr else "auto"),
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
        mappings: list[dict] | None = None,
    ) -> None:
        """columns: {라벨 이름: 화면 이름}. 나머지 라벨은 숨긴다. mappings: 값 → 글자 · 색."""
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
                "fieldConfig": {
                    "defaults": {
                        "unit": unit,
                        "noValue": "없음",
                        "mappings": mappings or [],
                        **(
                            {"custom": {"cellOptions": {"type": "color-background"}}}
                            if mappings
                            else {}
                        ),
                    },
                    "overrides": [],
                },
                "options": {"showHeader": True, "footer": {"show": False}},
            },
            w,
            h,
        )

    def logs(self, title: str, expr: str, w: int = 24, h: int = 10, desc: str = "") -> None:
        self._add(
            {
                "type": "logs",
                "title": title,
                "description": desc,
                "targets": [{"refId": "A", "expr": expr, "queryType": "range"}],
                "options": {
                    "showTime": True,
                    "showLabels": False,
                    "showCommonLabels": False,
                    "wrapLogMessage": True,
                    "prettifyLogMessage": False,
                    "enableLogDetails": True,
                    "dedupStrategy": "none",
                    "sortOrder": "Descending",
                },
            },
            w,
            h,
        )

    def pie(
        self,
        title: str,
        targets: list[tuple[str, str]],
        w: int = 6,
        h: int = 9,
        desc: str = "",
        colors: dict[str, str] | None = None,
    ) -> None:
        overrides = [
            {
                "matcher": {"id": "byName", "options": name},
                "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}],
            }
            for name, c in (colors or {}).items()
        ]
        self._add(
            {
                "type": "piechart",
                "title": title,
                "description": desc,
                "targets": [
                    {"refId": chr(65 + i), "expr": e, "legendFormat": legend, "instant": True}
                    for i, (e, legend) in enumerate(targets)
                ],
                "fieldConfig": {
                    "defaults": {"unit": "short", "noValue": "0"},
                    "overrides": overrides,
                },
                "options": {
                    "pieType": "donut",
                    "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    "legend": {"displayMode": "list", "placement": "bottom", "values": ["value"]},
                    "displayLabels": ["value"],
                },
            },
            w,
            h,
        )

    def group_bars(
        self,
        title: str,
        targets: list[tuple[str, str]],
        key: str,
        w: int = 6,
        h: int = 9,
        desc: str = "",
        colors: dict[str, str] | None = None,
    ) -> None:
        """그룹별 묶음 막대 (instant 표 여러 개를 key 로 합쳐서)."""
        names = [n for _, n in targets]
        overrides = [
            {
                "matcher": {"id": "byName", "options": name},
                "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}],
            }
            for name, c in (colors or {}).items()
        ]
        self._add(
            {
                "type": "barchart",
                "title": title,
                "description": desc,
                "targets": [
                    {"refId": chr(65 + i), "expr": e, "instant": True, "format": "table"}
                    for i, (e, _) in enumerate(targets)
                ],
                "transformations": [
                    {"id": "joinByField", "options": {"byField": key, "mode": "outer"}},
                    {
                        "id": "organize",
                        "options": {
                            "excludeByName": {
                                "Time": True,
                                "Time 1": True,
                                "Time 2": True,
                                "Time 3": True,
                            },
                            "renameByName": {
                                (f"Value #{chr(65 + i)}" if len(names) > 1 else "Value"): n
                                for i, n in enumerate(names)
                            },
                        },
                    },
                ],
                "fieldConfig": {
                    "defaults": {"unit": "short", "custom": {"fillOpacity": 85, "lineWidth": 0}},
                    "overrides": overrides,
                },
                "options": {
                    "xField": key,
                    "orientation": "vertical",
                    "groupWidth": 0.7,
                    "barWidth": 0.9,
                    "showValue": "auto",
                    "legend": {"displayMode": "list", "placement": "bottom"},
                },
            },
            w,
            h,
        )

    def clock(self, w: int = 8, h: int = 5) -> None:
        self._add(
            {
                "type": "grafana-clock-panel",
                "title": "",
                "options": {
                    "mode": "time",
                    "clockType": "24 hour",
                    "timezone": "Asia/Seoul",
                    "fontMono": True,
                    "timeSettings": {"fontSize": "56px", "fontWeight": "bold"},
                    "dateSettings": {
                        "showDate": True,
                        "dateFormat": "YYYY.MM.DD dddd",
                        "locale": "ko",
                        "fontSize": "18px",
                        "fontWeight": "normal",
                    },
                    "bgColor": "",
                },
            },
            w,
            h,
        )

    def json_table(
        self,
        title: str,
        url: str,
        columns: list[tuple[str, str]],
        w: int = 8,
        h: int = 11,
        desc: str = "",
        mappings: dict[str, list[dict]] | None = None,
        widths: dict[str, int] | None = None,
    ) -> None:
        """Infinity 데이터 출처로 ai-monitor JSON API 를 표로."""
        overrides = [
            {
                "matcher": {"id": "byName", "options": col},
                "properties": [
                    {"id": "mappings", "value": m},
                    {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                ],
            }
            for col, m in (mappings or {}).items()
        ]
        ds, self.ds = self.ds, INFINITY
        self._add(
            {
                "type": "table",
                "title": title,
                "description": desc,
                "targets": [
                    {
                        "refId": "A",
                        "type": "json",
                        "source": "url",
                        "format": "table",
                        "parser": "backend",
                        "url": url,
                        "url_options": {"method": "GET", "data": ""},
                        "root_selector": "",
                        "columns": [
                            {"selector": sel, "text": text, "type": "string"}
                            for sel, text in columns
                        ],
                    }
                ],
                # Infinity 는 열 순서를 보장하지 않아서 정해 준다
                "transformations": [
                    {
                        "id": "organize",
                        "options": {
                            "indexByName": {text: i for i, (_, text) in enumerate(columns)}
                        },
                    }
                ],
                "fieldConfig": {
                    "defaults": {"noValue": "기록 없음"},
                    "overrides": overrides
                    + [
                        {
                            "matcher": {"id": "byName", "options": text},
                            "properties": [{"id": "custom.width", "value": width}],
                        }
                        for text, width in (widths or {}).items()
                    ],
                },
                "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
            },
            w,
            h,
        )
        self.ds = ds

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

    def loki_var(self, name: str, label: str, loki_label: str) -> None:
        self.variables.append(
            {
                "name": name,
                "label": label,
                "type": "query",
                "datasource": LOKI,
                "query": {"label": loki_label, "refId": "v", "stream": "", "type": 1},
                "refresh": 2,
                "includeAll": True,
                "multi": True,
                "allValue": ".+",
                "current": {"selected": True, "text": "All", "value": "$__all"},
                "sort": 1,
            }
        )

    def textbox(self, name: str, label: str) -> None:
        self.variables.append(
            {"name": name, "label": label, "type": "textbox", "query": "", "current": {"value": ""}}
        )

    def json(self) -> dict:
        return {
            "uid": self.uid,
            "title": self.title,
            "description": self.description,
            "tags": ["gamenuri", *self.tags],
            "timezone": "browser",
            "refresh": self.refresh,
            "timepicker": {"refresh_intervals": ["1s", "2s", "5s", "10s", "30s", "1m", "5m"]},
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
            "annotations": {"list": DEPLOY_MARKS},
        }


LINKS = [
    ("gamenuri-noc", "00 관제 현황판"),
    ("gamenuri-overview", "01 전체 현황"),
    ("gamenuri-pipeline", "02 데이터 파이프라인"),
    ("gamenuri-nodes", "03 노드 · 컨테이너"),
    ("gamenuri-ai", "04 AI 모니터링"),
    ("gamenuri-logs", "05 로그 · 에러"),
    ("gamenuri-web", "06 웹 접속 로그"),
    ("gamenuri-db", "07 데이터베이스"),
    ("gamenuri-slo", "08 서비스 수준 (SLO)"),
]
# 모든 대시보드 그래프에 세로선: 앱 컨테이너가 새로 시작(배포 · 재시작)한 때 · POST /deploys 로 기록한 배포
APP_RE = ".*(api|svc|frontend|gateway|refiner|collector|connect).*"
DEPLOY_MARKS = [
    {
        "name": "배포 · 재시작",
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "enable": True,
        "iconColor": "#5794F2",
        "expr": f'max by (name, image) (container_start_time_seconds{{name=~"{APP_RE}"}}) * 1000',
        "useValueForTime": True,
        "step": "1m",
        "titleFormat": "{{name}} 시작",
        "textFormat": "이미지 {{image}} — 새 이미지면 배포, 같으면 재시작",
    },
    {
        "name": "배포 기록",
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "enable": True,
        "iconColor": "#F2CC0C",
        "expr": "max by (service, version) (ai_monitor_deploy_timestamp_seconds) * 1000",
        "useValueForTime": True,
        "step": "1m",
        "titleFormat": "{{service}} 배포",
        "textFormat": "버전 {{version}} (POST /deploys)",
    },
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
        'count(ALERTS{alertname!="Watchdog",alertstate="firing"}) or vector(0)',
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
        'ALERTS{alertname!="Watchdog",alertstate="firing"}',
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
    b.row("사용자 입구 — 밖에서 본 HTTPS (게이트웨이 HAProxy)")
    b.stat(
        "입구 응답",
        'min(probe_success{job="blackbox-https"})',
        mappings=[{"type": "value", "options": {"0": {"text": "실패"}, "1": {"text": "정상"}}}],
        thresholds=[(None, "red"), (1, "green")],
        desc="게이트웨이 2대에 도메인 이름으로 HTTPS 접속해 본 결과 (blackbox-exporter). 하나라도 실패면 실패",
        w=6,
    )
    b.stat(
        "인증서 남은 날",
        'min(probe_ssl_earliest_cert_expiry{job="blackbox-https"} - time()) / 86400',
        unit="d",
        decimals=0,
        thresholds=[(None, "red"), (3, "orange"), (14, "green")],
        desc="14일 미만 경고 · 3일 미만 위험 (certbot 갱신 후 HAProxy pem 교체)",
        w=6,
    )
    b.series(
        "입구 응답 시간",
        [('probe_duration_seconds{job="blackbox-https"}', "{{instance}}")],
        "s",
        w=12,
        h=4,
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
    b.row("수집기별 — 토픽에 새 데이터가 들어오고 있나")
    b.table(
        "raw 토픽 최근 24시간 유입 (메시지 수)",
        'sum by (topic) (increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[24h]))',
        {"topic": "토픽"},
        value_name="24시간 유입",
        desc="0 이면 그 토픽을 채우는 수집기가 멈춘 것 (26시간 0 이면 RawTopicNoData 경보). "
        "raw.price_history 는 주 1회(일요일)라 평일엔 0 이 정상",
        w=8,
    )
    b.series(
        "raw 토픽별 유입 (1시간)",
        [
            (
                'sum by (topic) (increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[1h]))',
                "{{topic}}",
            )
        ],
        bars=True,
        stack=True,
        w=16,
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
    b.row("서비스 복제 수 — 떠 있어야 할 개수 vs 실행 중 (Swarm)")
    b.table(
        "모자란 서비스",
        "gamenuri:service_replicas_expected - on (service) ("
        'count by (service) (label_replace(time() - container_last_seen{container_label_com_docker_swarm_service_name=~"gamenuri_.+"} < 60,'
        ' "service", "$1", "container_label_com_docker_swarm_service_name", "gamenuri_(.+)"))'
        " or gamenuri:service_replicas_expected * 0) > 0",
        {"service": "서비스"},
        value_name="모자란 개수",
        desc="docker-stack.yml 의 replicas 보다 적게 떠 있는 서비스 (없으면 '없음'). "
        "global · 1회성 작업은 제외. 기준값은 gen_replicas.py 가 만든 규칙",
        w=12,
    )
    b.table(
        "서비스별 실행 중 컨테이너",
        'count by (service) (label_replace(time() - container_last_seen{container_label_com_docker_swarm_service_name=~"gamenuri_.+"} < 60,'
        ' "service", "$1", "container_label_com_docker_swarm_service_name", "gamenuri_(.+)"))',
        {"service": "서비스"},
        value_name="실행 중",
        w=12,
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
        'ALERTS{alertname!="Watchdog",alertstate="firing"}',
        {"alertname": "경보", "severity": "심각도", "service": "서비스", "connector": "커넥터"},
        w=24,
        h=6,
    )
    return b


# ── 00 관제 현황판 ───────────────────────────────────────────────────

# 서비스 이름 → 그룹 (앞에 "스택_" 이 붙은 swarm 이름도 같이 맞춘다)
GROUPS = [
    ("웹", "frontend|gateway|haproxy|nginx.*"),
    ("API", "api|.*-svc|user|game|price|review|event"),
    ("데이터", "mariadb.*|mongo.*|valkey|redis.*|elasticsearch|elk|kibana|monstache|es-.*|backup"),
    ("파이프라인", "kafka.*|refiner|collector.*|connect.*"),
    (
        "모니터링",
        "prometheus|grafana|loki|alloy|alertmanager|ai-monitor|cadvisor|node-exporter|portainer|.*exporter.*",
    ),
]
GROUP_NAMES = [g for g, _ in GROUPS]


def grouped(expr: str, src: str) -> str:
    """expr 에 group 라벨을 붙인다 (src 라벨 값으로 판단, 못 맞추면 기타)."""
    out = f'label_replace({expr}, "group", "기타", "{src}", ".+")'
    for name, regex in GROUPS:
        out = f'label_replace({out}, "group", "{name}", "{src}", "(.+_)?({regex})")'
    return out


CONTAINERS = CT_NAME.format(
    q=f"count by ({SVC}) (container_last_seen{{{CT}}})"
)  # 컨테이너 수 (svc 라벨)
# 관제 현황판은 pending(조건은 맞았고 for: 대기 중)도 센다 — 확정(firing)을 기다리지 않고 화면이 바로 바뀌게
ALERT_SVC = (  # 경보의 대상 이름을 svc 라벨로 (service → name → 컨테이너 라벨 → job 순, 없으면 기타)
    "label_replace(label_replace(label_replace(label_replace(label_replace("
    'ALERTS{{alertname!="Watchdog",alertstate=~"firing|pending",severity="{sev}"}}, '
    '"svc", "기타", "alertname", ".+"), "svc", "$1", "job", "(.+)"), '
    '"svc", "$1", "container_label_com_docker_swarm_service_name", "(.+)"), '
    '"svc", "$1", "name", "(.+)"), "svc", "$1", "service", "(.+)")'
)


def by_group(expr: str) -> str:
    return f"count by (group) ({grouped(expr, 'svc')})"


def noc() -> Board:
    b = Board(
        "gamenuri-noc",
        "00 겜누리 관제 현황판",
        "관제실 첫 화면 — 지금 전체가 정상인지, 어느 그룹에 문제가 있는지, 진행 중인 장애가 무엇인지.",
        ["noc"],
    )
    b.ds = DS
    b.refresh = "1s"  # 관제실 화면 (Grafana 최소 간격 미만이면 최소값: 운영 5s · dev 1s)
    crit, warn = ALERT_SVC.format(sev="critical"), ALERT_SVC.format(sev="warning")
    # ── 맨 위 안내 띠 ──
    b.at = (0, 0, 24, 3)
    b.stat(
        "",
        # 경보 규칙(for: 를 기다림) + ai-monitor 자동 점검(15초 · 바로) + 처리 중 장애 — 셋 중 가장 나쁜 쪽
        '((count(ALERTS{alertname!="Watchdog",alertstate=~"firing|pending",severity="critical"}) or vector(0))'
        " + (max(ai_monitor_watch_level) == bool 2 or vector(0))) * 1000"
        ' + (count(ALERTS{alertname!="Watchdog",alertstate=~"firing|pending"}) or vector(0))'
        " + (max(ai_monitor_watch_level) == bool 1 or vector(0))"
        " + (max(ai_monitor_incidents_open) or vector(0))",
        thresholds=[(None, "blue"), (1, "orange"), (1000, "red")],
        mappings=[
            {
                "type": "value",
                "options": {
                    "0": {"text": "✅  현재 모든 서비스가 정상으로 작동하고 있습니다", "index": 0}
                },
            },
            {
                "type": "range",
                "options": {
                    "from": 1,
                    "to": 999,
                    "result": {
                        "text": "⚠️  경고가 발생했습니다 — 아래 '장애 현황'을 확인하세요",
                        "index": 1,
                    },
                },
            },
            {
                "type": "range",
                "options": {
                    "from": 1000,
                    "to": 1e9,
                    "result": {
                        "text": "🚨  장애가 발생했습니다 — 아래 '장애 현황'을 확인하세요",
                        "index": 2,
                    },
                },
            },
        ],
        text_mode="value",  # 질의문이 이름으로 보이지 않게
    )
    b.panels[-1]["options"]["text"] = {"valueSize": 34}  # 띠 글자 크기
    # ── 윗줄: 그룹별 · 전일 대비 · 상태 · 10일 추이 ──
    b.at = (0, 3, 6, 9)
    b.group_bars(
        "그룹별 보유 컨테이너 현황",
        [(by_group(CONTAINERS), "컨테이너"), (by_group(warn) + " or " + by_group(crit), "경보")],
        "group",
        colors={"컨테이너": "#5794F2", "경보": "#F2495C"},
        desc="웹 · API · 데이터 · 파이프라인 · 모니터링 그룹별 컨테이너 수와 울리는 경보 수",
    )
    b.at = (6, 3, 6, 9)
    cpu = f'max(1 - avg by (instance) (rate(node_cpu_seconds_total{{{NODE},mode="idle"}}[5m]))'
    mem = f"max(1 - node_memory_MemAvailable_bytes{{{NODE}}} / node_memory_MemTotal_bytes{{{NODE}}}"
    hdd = f"max(1 - node_filesystem_avail_bytes{{{NODE},{FS}}} / node_filesystem_size_bytes{{{NODE},{FS}}}"
    net = (
        f"max(sum by (instance) (rate(node_network_receive_bytes_total{{{NODE},{NIC}}}[5m]) "
        f"+ rate(node_network_transmit_bytes_total{{{NODE},{NIC}}}[5m])) / 125000000"
    )  # 1Gbps 대비
    b.ds = DS
    b._add(
        {
            "type": "bargauge",
            "title": "전일 대비 리소스 사용률 (최대 노드)",
            "description": "분홍 = 지금, 회색 = 어제 같은 시각. NET 은 1Gbps 대비",
            "targets": [
                {
                    "refId": r,
                    # 어제 값: offset 은 선택자 바로 뒤에만 붙을 수 있어 subquery 로 감싼다
                    "expr": f"max_over_time(({e})[5m:1m] offset 1d)" if off else e,
                    "legendFormat": lg,
                    "instant": True,
                }
                for r, e, off, lg in [
                    ("A", cpu + ")", False, "CPU 당일"),
                    ("B", cpu + ")", True, "CPU 전일"),
                    ("C", mem + ")", False, "MEM 당일"),
                    ("D", mem + ")", True, "MEM 전일"),
                    ("E", hdd + ")", False, "HDD 당일"),
                    ("F", hdd + ")", True, "HDD 전일"),
                    ("G", net + ")", False, "NET 당일"),
                    ("H", net + ")", True, "NET 전일"),
                ]
            ],
            "fieldConfig": {
                "defaults": {
                    "unit": "percentunit",
                    "min": 0,
                    "max": 1,
                    "decimals": 0,
                    "color": {"mode": "fixed", "fixedColor": "#FF4D8D"},
                    "noValue": "–",
                },
                "overrides": [
                    {
                        "matcher": {"id": "byRegexp", "options": ".*전일"},
                        "properties": [
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "#8E8E8E"}}
                        ],
                    }
                ],
            },
            "options": {
                "orientation": "horizontal",
                "displayMode": "basic",
                "showUnfilled": True,
                "valueMode": "color",
                "namePlacement": "left",
                "text": {"titleSize": 13, "valueSize": 16},  # 'MEM 당일' 이름이 잘리지 않게
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            },
        },
        6,
        9,
    )
    b.at = (12, 3, 5, 9)
    b.pie(
        "대상 상태",
        [
            ("count(up == 1) or vector(0)", "정상"),
            (
                'count(ALERTS{alertname!="Watchdog",alertstate=~"firing|pending",severity="warning"}) or vector(0)',
                "경고",
            ),
            (
                'count(ALERTS{alertname!="Watchdog",alertstate=~"firing|pending",severity="critical"}) or vector(0)',
                "장애",
            ),
            ("count(up == 0) or vector(0)", "응답 없음"),
        ],
        colors={"정상": "#73BF69", "경고": "#FF9830", "장애": "#F2495C", "응답 없음": "#8E8E8E"},
        desc="정상 = 지표를 잘 내는 수집 대상, 경고 · 장애 = 울리는 경보, 응답 없음 = 지표를 못 가져오는 대상",
    )
    b.at = (17, 3, 7, 9)
    b._add(
        {
            "type": "timeseries",
            "title": "최근 10일 장애 건수 추이",
            "description": "하루 동안 한 번이라도 울린 경보 수 (같은 경보는 하루 1건) + 자동 감시 알림",
            "timeFrom": "10d",
            "interval": "1d",
            "targets": [
                {
                    "refId": "A",
                    "expr": 'count(count_over_time(ALERTS{alertname!="Watchdog",alertstate="firing",severity="warning"}[1d])) or vector(0)',
                    "legendFormat": "경고",
                },
                {
                    "refId": "B",
                    "expr": 'count(count_over_time(ALERTS{alertname!="Watchdog",alertstate="firing",severity="critical"}[1d])) or vector(0)',
                    "legendFormat": "장애",
                },
                {
                    "refId": "C",
                    "expr": "sum(increase(ai_monitor_watch_alerts_total[1d])) or vector(0)",
                    "legendFormat": "자동 감시",
                },
            ],
            "fieldConfig": {
                "defaults": {
                    "unit": "short",
                    "decimals": 0,
                    "custom": {
                        "lineWidth": 2,
                        "showPoints": "always",
                        "pointSize": 6,
                        "fillOpacity": 0,
                    },
                },
                "overrides": [
                    {
                        "matcher": {"id": "byName", "options": n},
                        "properties": [
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": c}}
                        ],
                    }
                    for n, c in (("경고", "#FADE2A"), ("장애", "#F2495C"), ("자동 감시", "#5794F2"))
                ],
            },
            "options": {
                "legend": {"displayMode": "list", "placement": "bottom"},
                "tooltip": {"mode": "multi"},
            },
        },
        7,
        9,
    )
    # ── 아랫줄: 그룹 현황 · 시계와 숫자 · 장애 현황 ──
    b.at = (0, 12, 8, 11)
    score = (
        f"max by (group) ((({by_group(crit)}) * 0 + 2) or (({by_group(warn)}) * 0 + 1) "
        f"or (({by_group(CONTAINERS)}) * 0))"
    )
    b.ds = DS
    b._add(
        {
            "type": "table",
            "title": "주요 그룹 현황",
            "description": "그룹별 컨테이너 수 · 경고 · 장애 경보 수. 상태는 장애 > 경고 > 정상 순",
            "targets": [
                {"refId": "A", "expr": score, "instant": True, "format": "table"},
                {"refId": "B", "expr": by_group(CONTAINERS), "instant": True, "format": "table"},
                {"refId": "C", "expr": by_group(warn), "instant": True, "format": "table"},
                {"refId": "D", "expr": by_group(crit), "instant": True, "format": "table"},
            ],
            "transformations": [
                {"id": "joinByField", "options": {"byField": "group", "mode": "outer"}},
                {
                    "id": "organize",
                    "options": {
                        "excludeByName": {
                            "Time": True,
                            "Time 1": True,
                            "Time 2": True,
                            "Time 3": True,
                            "Time 4": True,
                        },
                        "indexByName": {
                            "group": 0,
                            "Value #B": 1,
                            "Value #C": 2,
                            "Value #D": 3,
                            "Value #A": 4,
                        },
                        "renameByName": {
                            "group": "그룹",
                            "Value #A": "상태",
                            "Value #B": "컨테이너",
                            "Value #C": "경고",
                            "Value #D": "장애",
                        },
                    },
                },
            ],
            "fieldConfig": {
                "defaults": {"noValue": "0", "custom": {"align": "center", "width": 70}},
                "overrides": [
                    {
                        "matcher": {"id": "byName", "options": "상태"},
                        "properties": [
                            {
                                "id": "mappings",
                                "value": [
                                    {
                                        "type": "value",
                                        "options": {
                                            "0": {"text": "✅ 정상", "color": "green", "index": 0},
                                            "1": {"text": "⚠️ 경고", "color": "orange", "index": 1},
                                            "2": {"text": "❌ 장애", "color": "red", "index": 2},
                                        },
                                    }
                                ],
                            },
                            {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                        ],
                    },
                    {
                        "matcher": {"id": "byName", "options": "경고"},
                        "properties": [
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "orange"}},
                            {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                        ],
                    },
                    {
                        "matcher": {"id": "byName", "options": "장애"},
                        "properties": [
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}},
                            {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                        ],
                    },
                ],
            },
            "options": {"showHeader": True, "cellHeight": "md", "footer": {"show": False}},
        },
        8,
        11,
    )
    b.at = (8, 12, 8, 5)
    b.clock()
    tiles = [
        ("🖥️ 노드", f"count(node_uname_info{{{NODE}}})", (8, 17)),
        ("🗂️ 그룹", f"count({by_group(CONTAINERS)})", (12, 17)),
        ("📦 컨테이너", f"count(container_last_seen{{{CT}}})", (8, 20)),
        ("🧩 서비스", f"count({CONTAINERS})", (12, 20)),
    ]
    for title, expr, (x, y) in tiles:
        b.at = (x, y, 4, 3)
        b.stat(title, expr, thresholds=[(None, "#3D71D9")], decimals=0)
    b.at = (16, 12, 8, 11)
    b.json_table(
        "장애 현황",
        "http://ai-monitor:8000/incidents/board",
        [
            ("ago", "발생"),
            ("service", "대상"),
            ("title", "내용"),
            ("state", "처리"),
            ("minutes", "분"),
        ],
        widths={"발생": 70, "대상": 150, "처리": 80, "분": 45},
        desc="ai-monitor 장애 기록 (자동 감시 · 경보 → 조치 → 복구). 복구되면 '처리 완료'",
        mappings={
            "처리": [
                {
                    "type": "value",
                    "options": {
                        "처리 중": {"text": "처리 중", "color": "#E0226E", "index": 0},
                        "처리 완료": {"text": "처리 완료", "color": "#56606E", "index": 1},
                    },
                }
            ]
        },
    )
    return b


# ── 05 로그 · 에러 ───────────────────────────────────────────────────


def logs_board() -> Board:
    b = Board(
        "gamenuri-logs",
        "05 로그 · 에러",
        "모든 컨테이너 로그를 한곳에서. 에러가 어느 서비스에서 언제 늘었는지, 그 내용이 무엇인지.",
        ["logs"],
    )
    b.ds = LOKI
    b.loki_var("service", "서비스", "service")
    b.loki_var("level", "레벨", "level")
    b.textbox("search", "검색어")
    sel = 'service=~"$service"'
    b.text(
        "**보는 순서** ① 위 숫자에서 에러가 늘었는지 → ② *서비스별 에러* 그래프에서 언제 · 어디서 → "
        "③ 아래 *최근 에러 로그*에서 내용 (줄을 누르면 컨테이너 · 시각 등 자세히). 위 **서비스 · 레벨 · 검색어**로 좁힌다. "
        "비밀번호 · 토큰은 수집할 때 [가림] 으로 바뀐다. 레벨은 로그 내용(error · warn · traceback 등)으로 자동 분류.",
        h=2,
    )
    b.row("지금 (최근 5분)")
    b.stat(
        "에러 로그",
        f'sum(count_over_time({{{sel}, level="error"}} [5m])) or vector(0)',
        decimals=0,
        thresholds=[(None, "green"), (1, "orange"), (20, "red")],
        w=6,
    )
    b.stat(
        "경고 로그",
        f'sum(count_over_time({{{sel}, level="warn"}} [5m])) or vector(0)',
        decimals=0,
        thresholds=[(None, "green"), (20, "orange")],
        w=6,
    )
    b.stat(
        "에러 낸 서비스",
        f'count(sum by (service) (count_over_time({{{sel}, level="error"}} [5m]))) or vector(0)',
        decimals=0,
        thresholds=[(None, "green"), (1, "orange"), (3, "red")],
        w=6,
    )
    b.stat(
        "전체 로그 (줄/분)",
        f"sum(rate({{{sel}}} [5m])) * 60",
        decimals=0,
        thresholds=[(None, "blue")],
        w=6,
    )
    b.row("추이")
    b.series(
        "서비스별 에러 로그 (1분)",
        [(f'sum by (service) (count_over_time({{{sel}, level="error"}} [1m]))', "{{service}}")],
        bars=True,
        stack=True,
        w=12,
    )
    b.series(
        "레벨별 로그 양 (1분)",
        [(f"sum by (level) (count_over_time({{{sel}}} [1m]))", "{{level}}")],
        bars=True,
        stack=True,
        w=12,
    )
    b.bars(
        "에러 많은 서비스 (선택 기간)",
        f'topk(10, sum by (service) (count_over_time({{{sel}, level="error"}} [$__range])))',
        "{{service}}",
        w=8,
        h=9,
        thresholds=[(None, "orange")],
    )
    b.table(
        "비정상 종료 로그 (Traceback · panic · OOM)",
        f'sum by (service) (count_over_time({{{sel}}} |~ "(?i)(traceback \\(most recent call last\\)|panic:|out of memory|fatal error)" [$__range]))',
        {"service": "서비스"},
        w=8,
        h=9,
        value_name="건수",
    )
    b.bars(
        "로그 많이 내는 서비스 (선택 기간)",
        f"topk(10, sum by (service) (count_over_time({{{sel}}} [$__range])))",
        "{{service}}",
        w=8,
        h=9,
    )
    b.row("로그 내용")
    b.logs(
        "최근 에러 로그",
        f'{{{sel}, level="error"}} |~ "(?i)$search"',
        h=12,
        desc="줄을 누르면 컨테이너 · 스택 · stream 등이 보인다",
    )
    b.logs("전체 로그 검색", f'{{{sel}, level=~"$level"}} |~ "(?i)$search"', h=12)
    return b


# ── 06 웹 접속 로그 ─────────────────────────────────────────────────


def web() -> Board:
    b = Board(
        "gamenuri-web",
        "06 웹 접속 로그",
        "nginx(게이트웨이 · 프론트) 접속 로그 — 누가 무엇을 요청했고, 얼마나 빨랐고, 어떤 오류가 났는지.",
        ["web", "logs"],
    )
    b.ds = LOKI
    acc = 'log_type="access"'
    b.text(
        "**접속 로그** nginx 가 요청 하나마다 남기는 기록 (시각 · 경로 · 상태 코드 · 응답 시간 · 받은 백엔드). "
        "dev 는 JSON 형식(`dev/nginx.conf`), 운영 기본 형식이면 응답 시간 없이 경로 · 상태만 나온다. "
        "쿼리스트링은 남기지 않는다(개인정보).",
        h=2,
    )
    b.row("지금 (최근 5분)")
    b.stat(
        "요청 (분당)",
        f"sum(count_over_time({{{acc}}} [5m])) / 5",
        decimals=0,
        thresholds=[(None, "blue")],
    )
    b.stat(
        "5xx 비율",
        f'(sum(count_over_time({{{acc}, status_class="5xx"}} [5m])) or vector(0)) / sum(count_over_time({{{acc}}} [5m]))',
        "percentunit",
        [(None, "green"), (0.01, "orange"), (0.05, "red")],
    )
    b.stat(
        "4xx 비율",
        f'(sum(count_over_time({{{acc}, status_class="4xx"}} [5m])) or vector(0)) / sum(count_over_time({{{acc}}} [5m]))',
        "percentunit",
        [(None, "green"), (0.1, "orange"), (0.3, "red")],
    )
    b.stat(
        "p95 응답 시간",
        f"quantile_over_time(0.95, {{{acc}}} | unwrap request_time [5m]) by ()",
        "s",
        [(None, "green"), (0.5, "orange"), (1.5, "red")],
    )
    b.stat(
        "평균 응답 시간",
        f"avg_over_time({{{acc}}} | unwrap request_time [5m]) by ()",
        "s",
        [(None, "green"), (0.3, "orange"), (1, "red")],
    )
    b.stat(
        "요청한 경로 수",
        f"count(sum by (path) (count_over_time({{{acc}}} [5m])))",
        decimals=0,
        thresholds=[(None, "blue")],
    )
    b.row("추이")
    b.series(
        "상태 코드별 요청 (1분)",
        [(f"sum by (status_class) (count_over_time({{{acc}}} [1m]))", "{{status_class}}")],
        bars=True,
        stack=True,
        w=12,
    )
    b.series(
        "응답 시간 (p50 · p95 · p99)",
        [
            (
                f"quantile_over_time({q}, {{{acc}}} | unwrap request_time [1m]) by ()",
                f"p{int(q * 100)}",
            )
            for q in (0.5, 0.95, 0.99)
        ],
        "s",
        w=12,
        thresholds=[(None, "green"), (1.5, "red")],
    )
    b.row("어디로")
    b.bars(
        "많이 요청한 경로",
        f"topk(10, sum by (path) (count_over_time({{{acc}}} [$__range])))",
        "{{path}}",
        w=8,
        h=10,
    )
    b.bars(
        "느린 경로 (평균 응답 시간)",
        f"topk(10, avg_over_time({{{acc}}} | unwrap request_time [$__range]) by (path))",
        "{{path}}",
        "s",
        w=8,
        h=10,
        thresholds=[(None, "green"), (0.5, "orange"), (1.5, "red")],
    )
    b.bars(
        "오류 응답이 많은 경로 (4xx · 5xx)",
        f'topk(10, sum by (path, status) (count_over_time({{{acc}, status_class=~"4xx|5xx"}} [$__range])))',
        "{{status}} {{path}}",
        w=8,
        h=10,
        thresholds=[(None, "red")],
    )
    b.series(
        "받은 백엔드별 요청 (1분)",
        [(f'sum by (api_svc) (count_over_time({{{acc}}} |= "/api/" [1m]))', "{{api_svc}}")],
        bars=True,
        stack=True,
        w=12,
        desc="게이트웨이가 /api 요청을 넘긴 도메인 서비스 (user · game · price · review · event)",
    )
    b.series(
        "메서드별 요청 (1분)",
        [(f"sum by (method) (count_over_time({{{acc}}} [1m]))", "{{method}}")],
        bars=True,
        stack=True,
        w=12,
    )
    b.row("접속 로그 내용")
    b.logs("오류 응답 (4xx · 5xx)", f'{{{acc}, status_class=~"4xx|5xx"}}', h=10)
    b.logs("전체 접속 로그", f"{{{acc}}}", h=10)
    return b


# ── 07 데이터베이스 ──────────────────────────────────────────────────

UPDOWN = [{"type": "value", "options": {"0": {"text": "멈춤"}, "1": {"text": "동작 중"}}}]
ES_COLOR = [
    {
        "type": "value",
        "options": {
            "0": {"text": "green 정상", "color": "green"},
            "1": {"text": "yellow 복제본 부족", "color": "orange"},
            "2": {"text": "red 데이터 일부 못 읽음", "color": "red"},
        },
    }
]


def databases() -> Board:
    b = Board(
        "gamenuri-db",
        "07 데이터베이스",
        "MariaDB · MongoDB · Elasticsearch · Valkey · 백업. 저장소가 살아 있는지, 느려지거나 차오르지 않는지, "
        "백업이 실제로 되고 있는지.",
        ["databases"],
    )
    b.text(
        "**데이터가 머무는 곳** — 정제값(가격 · 게임 · 사용자)은 **MariaDB**, 원본 JSON · 리뷰는 **MongoDB**, "
        "검색은 **Elasticsearch**(Monstache 가 MongoDB 에서 옮김), 세션 · 캐시는 **Valkey**. "
        "매일 03시 **백업**이 MariaDB · MongoDB 를 덤프한다. 각 숫자에 마우스를 올리면 설명.",
        h=2,
    )
    b.row("지금 상태")
    down = [
        {
            "type": "value",
            "options": {
                "0": {"text": "전부 동작", "color": "green"},
                "-1": {"text": "1대 멈춤", "color": "red"},
                "-2": {"text": "2대 멈춤", "color": "red"},
            },
        }
    ]
    b.stat(
        "MariaDB",
        "sum(mysql_up) - count(mysql_up)",
        mappings=down,
        thresholds=[(None, "red"), (0, "green")],
        desc="Primary · Replica 가 모두 응답하나 (운영 2대 · 개발 1대). 역할은 아래 '역할' 줄",
        w=4,
    )
    b.stat(
        "MongoDB",
        "count(mongodb_rs_members_health == 1) - count(mongodb_rs_members_health)",
        mappings=down,
        thresholds=[(None, "red"), (0, "green")],
        desc="rs0 복제 세트 멤버가 모두 정상인가 (운영 3 · 개발 1). 1대 멈춰도 쓰기는 계속된다",
        w=4,
    )
    b.stat(
        "Elasticsearch",
        'max(elasticsearch_cluster_health_status{color="yellow"})'
        ' + 2 * max(elasticsearch_cluster_health_status{color="red"})',
        mappings=ES_COLOR,
        thresholds=[(None, "green"), (1, "orange"), (2, "red")],
        desc="green 정상 · yellow 복제본이 다른 노드에 없음(단일 노드면 정상) · red 일부 샤드를 못 읽음",
        w=4,
    )
    b.stat(
        "Valkey (캐시)",
        "max(redis_up)",
        mappings=UPDOWN,
        thresholds=[(None, "red"), (1, "green")],
        w=4,
    )
    b.stat(
        "마지막 백업 성공",
        "(time() - max(gamenuri_backup_last_success_timestamp_seconds)) / 3600",
        unit="h",
        decimals=1,
        thresholds=[(None, "green"), (26, "red")],
        desc="몇 시간 전에 성공했나. 매일 03시라 26시간 넘으면 빠진 것 (BackupStale 경보)",
        w=4,
    )
    b.stat(
        "마지막 백업 결과",
        "max(gamenuri_backup_last_run_success)",
        mappings=[{"type": "value", "options": {"0": {"text": "실패"}, "1": {"text": "성공"}}}],
        thresholds=[(None, "red"), (1, "green")],
        desc="실패면 backup 서비스 로그 확인: docker service logs gamenuri_backup",
        w=4,
    )

    b.row("역할 — 누가 Primary(쓰기) · Replica/Secondary(읽기 · 백업)인가")
    b.table(
        "MariaDB 역할",
        "max by (instance) (mysql_global_variables_read_only)",
        {"instance": "서버 (exporter)"},
        value_name="역할",
        mappings=[
            {
                "type": "value",
                "options": {
                    "0": {"text": "Primary — 쓰기", "color": "blue"},
                    "1": {"text": "Replica — 읽기 전용", "color": "purple"},
                },
            }
        ],
        desc="read_only 로 판단: 0 = Primary(mariadb-pr, 쓰기), 1 = Replica(mariadb-re, 읽기 · 백업이 여기서 덤프)",
        w=8,
        h=6,
    )
    b.table(
        "MariaDB 복제 상태 (Replica)",
        "min by (instance) (mysql_slave_status_slave_io_running * mysql_slave_status_slave_sql_running)",
        {"instance": "Replica"},
        value_name="복제",
        mappings=[
            {
                "type": "value",
                "options": {
                    "1": {"text": "정상 (IO · SQL 동작)", "color": "green"},
                    "0": {"text": "멈춤", "color": "red"},
                },
            }
        ],
        desc="Primary 의 변경을 받아(IO) 적용(SQL)하고 있나. 멈춤이면 MariaDBReplicationBroken",
        w=8,
        h=6,
    )
    b.table(
        "MongoDB 멤버 (rs0)",
        "max by (member_idx, member_state) (mongodb_rs_members_health)",
        {"member_idx": "멤버", "member_state": "역할"},
        value_name="상태",
        mappings=[
            {
                "type": "value",
                "options": {
                    "1": {"text": "정상", "color": "green"},
                    "0": {"text": "이상", "color": "red"},
                },
            }
        ],
        desc="PRIMARY 1대가 쓰기, SECONDARY 가 복제 · 백업(readPreference=secondary). PRIMARY 가 죽으면 SECONDARY 가 선출된다",
        w=8,
        h=6,
    )

    b.row("MariaDB — 가격 · 게임 · 사용자 (정제값)")
    b.series("초당 쿼리", [("rate(mysql_global_status_queries[1m])", "{{instance}}")], "reqps", w=8)
    b.series(
        "연결 수 / 최대",
        [
            (
                "mysql_global_status_threads_connected / mysql_global_variables_max_connections",
                "{{instance}}",
            )
        ],
        "percentunit",
        thresholds=RED,
        desc="80% 넘으면 새 연결이 곧 거절된다 (MariaDBConnectionsHigh)",
        w=8,
    )
    b.series(
        "Replica 지연 (초)",
        [("mysql_slave_status_seconds_behind_master", "{{instance}}")],
        "s",
        thresholds=[(None, "green"), (60, "red")],
        desc="Replica 가 Primary 보다 몇 초 늦나. 60초 넘게 5분이면 경보",
        w=8,
    )
    b.series(
        "느린 쿼리 (분당)",
        [("rate(mysql_global_status_slow_queries[5m]) * 60", "{{instance}}")],
        w=8,
    )
    b.series(
        "버퍼 풀 적중률",
        [
            (
                "1 - rate(mysql_global_status_innodb_buffer_pool_reads[5m])"
                " / rate(mysql_global_status_innodb_buffer_pool_read_requests[5m])",
                "{{instance}}",
            )
        ],
        "percentunit",
        desc="메모리에서 바로 읽은 비율. 95% 밑이면 디스크를 많이 읽는다 (innodb_buffer_pool_size 검토)",
        w=8,
    )
    b.series(
        "명령별 (초당)",
        [
            (
                'sum by (command) (rate(mysql_global_status_commands_total{command=~"select|insert|update|delete"}[1m]))',
                "{{command}}",
            )
        ],
        "reqps",
        stack=True,
        w=8,
    )

    b.row("MongoDB — 원본 JSON · 리뷰")
    b.series(
        "작업 (초당)",
        [("sum by (type) (rate(mongodb_op_counters_total[1m]))", "{{type}}")],
        "reqps",
        stack=True,
        w=8,
    )
    b.series(
        "연결 수",
        [('sum by (instance) (mongodb_connections{state="current"})', "{{instance}}")],
        w=8,
    )
    b.series(
        "복제 지연 (초)",
        [("mongodb_mongod_replset_member_replication_lag", "{{name}}")],
        "s",
        thresholds=[(None, "green"), (30, "red")],
        desc="Secondary 가 Primary 보다 몇 초 늦나 (백업은 Secondary 에서 읽는다)",
        w=8,
    )

    b.row("Elasticsearch — 검색")
    b.series(
        "검색 · 색인 (초당)",
        [
            ("sum(rate(elasticsearch_indices_search_query_total[1m]))", "검색"),
            ("sum(rate(elasticsearch_indices_indexing_index_total[1m]))", "색인(쓰기)"),
        ],
        "reqps",
        w=8,
    )
    b.series(
        "JVM 힙 사용률",
        [
            (
                'max by (name) (elasticsearch_jvm_memory_used_bytes{area="heap"}'
                ' / elasticsearch_jvm_memory_max_bytes{area="heap"})',
                "{{name}}",
            )
        ],
        "percentunit",
        thresholds=RED,
        desc="90% 넘게 5분이면 GC 가 잦아 검색이 느려진다 (ElasticsearchHeapHigh)",
        w=8,
    )
    b.series(
        "디스크 사용률",
        [
            (
                "max by (name) (1 - elasticsearch_filesystem_data_available_bytes"
                " / elasticsearch_filesystem_data_size_bytes)",
                "{{name}}",
            )
        ],
        "percentunit",
        thresholds=[(None, "green"), (0.85, "orange"), (0.9, "red")],
        desc="85% 에서 ES 가 새 샤드를 안 받고, 95% 에서 색인을 막는다 (읽기 전용)",
        w=8,
    )
    b.table(
        "인덱스별 문서 수 · 크기",
        'sum by (index) (elasticsearch_indices_docs_primary{index!~"\\\\..*"})',
        {"index": "인덱스"},
        value_name="문서 수",
        desc="games = 검색용 게임 (Monstache 가 MongoDB 에서 동기화), reviews = 리뷰 키워드. 숫자가 멈추면 동기화 확인",
        w=12,
    )
    b.series(
        "인덱스 크기",
        [
            (
                'sum by (index) (elasticsearch_indices_store_size_bytes_primary{index!~"\\\\..*"})',
                "{{index}}",
            )
        ],
        "bytes",
        w=12,
    )
    b.series(
        "MongoDB 게임 수 vs 검색(ES) 문서 수 — Monstache 동기화",
        [
            (
                'max(mongodb_collstats_storageStats_count{database="gamenuri_raw", collection="games"})',
                "MongoDB games",
            ),
            ('max(elasticsearch_indices_docs_primary{index="games"})', "ES games"),
        ],
        desc="두 선이 붙어 있어야 정상. 벌어지면(100개 넘게 15분) Monstache 가 밀린 것 (MonstacheSyncGap)",
        w=24,
        h=6,
    )

    b.row("Valkey — 세션 · 캐시")
    b.series(
        "메모리 / 한도",
        [("redis_memory_used_bytes / (redis_memory_max_bytes > 0)", "사용률")],
        "percentunit",
        thresholds=RED,
        desc="한도(256MB)에 차면 오래 안 쓴 키부터 지운다 (allkeys-lru) — 지워지는 양은 오른쪽",
        w=8,
    )
    b.series(
        "캐시 적중률",
        [
            (
                "rate(redis_keyspace_hits_total[5m])"
                " / (rate(redis_keyspace_hits_total[5m]) + rate(redis_keyspace_misses_total[5m]))",
                "적중률",
            )
        ],
        "percentunit",
        desc="요청한 키가 캐시에 있던 비율. 낮으면 DB 로 가는 요청이 많다",
        w=8,
    )
    b.series(
        "명령 · 연결 · 지워진 키",
        [
            ("rate(redis_commands_processed_total[1m])", "명령/초"),
            ("redis_connected_clients", "연결 수"),
            ("rate(redis_evicted_keys_total[5m]) * 60", "지워진 키/분"),
        ],
        w=8,
    )

    b.row("백업 (매일 03시 · MariaDB + MongoDB 덤프)")
    b.series(
        "백업 파일 크기",
        [("max by (target) (gamenuri_backup_size_bytes)", "{{target}}")],
        "bytes",
        bars=True,
        desc="날마다 비슷해야 정상. 갑자기 작아지면 덤프가 덜 된 것",
        w=12,
    )
    b.series(
        "백업에 걸린 시간",
        [("max(gamenuri_backup_last_run_duration_seconds)", "초")],
        "s",
        bars=True,
        w=12,
    )
    return b


# ── 08 서비스 수준 (SLO) ─────────────────────────────────────────────

REQ = 'http_requests_total{job="backend", handler!~"/metrics|/api/health"}'
ERR = 'http_requests_total{job="backend", status=~"5..", handler!~"/metrics|/api/health"}'
FAST = 'http_request_duration_seconds_bucket{job="backend", le=~"1|1\\\\.0", handler!~"/metrics|/api/health"}'
CNT = 'http_request_duration_seconds_count{job="backend", handler!~"/metrics|/api/health"}'


def slo() -> Board:
    b = Board(
        "gamenuri-slo",
        "08 서비스 수준 (SLO)",
        "사용자 기준: 요청이 성공하는가(가용성 99.5%) · 빠른가(95% 가 1초 안). 남은 오류 예산과 소진 속도.",
        ["slo"],
    )
    b.text(
        "**SLO(서비스 수준 목표)** — CPU · 메모리가 아니라 *사용자가 겪는 것*으로 판단한다. "
        "**가용성**: 백엔드 요청의 **99.5%** 가 5xx 가 아니다 → 실패해도 되는 몫(**오류 예산**)은 0.5%. "
        "**지연**: 요청의 **95%** 가 **1초** 안에 끝난다. "
        "경보는 예산을 *얼마나 빨리 태우나*(소진율)로 울린다 — 1 이면 딱 맞는 속도, "
        "**14.4** 넘으면 이틀이면 다 쓰는 속도(🚨 바로 대응), **6** 넘으면 5일(⚠️ 근무 시간 대응). "
        "기간은 최근 7일 (헬스 체크 · /metrics 요청은 뺌).",
        h=3,
    )
    b.row("최근 7일")
    b.stat(
        "가용성 (목표 99.5%)",
        f"1 - sum(increase({ERR}[7d])) / sum(increase({REQ}[7d]))",
        unit="percentunit",
        decimals=3,
        thresholds=[(None, "red"), (0.995, "green")],
        w=6,
    )
    b.stat(
        "남은 오류 예산",
        f"1 - (sum(increase({ERR}[7d])) / sum(increase({REQ}[7d]))) / 0.005",
        unit="percentunit",
        decimals=1,
        thresholds=[(None, "red"), (0.25, "orange"), (0.5, "green")],
        desc="0.5% 실패 허용 중 아직 안 쓴 몫. 0% 밑이면 목표를 못 지킨 것 — 새 기능보다 안정화 먼저",
        w=6,
    )
    b.stat(
        "1초 안 응답 (목표 95%)",
        f"sum(increase({FAST}[7d])) / sum(increase({CNT}[7d]))",
        unit="percentunit",
        decimals=2,
        thresholds=[(None, "red"), (0.95, "green")],
        w=6,
    )
    b.stat(
        "남은 지연 예산",
        f"1 - (1 - sum(increase({FAST}[7d])) / sum(increase({CNT}[7d]))) / 0.05",
        unit="percentunit",
        decimals=1,
        thresholds=[(None, "red"), (0.25, "orange"), (0.5, "green")],
        w=6,
    )
    b.row("소진율 — 예산을 몇 배 속도로 쓰고 있나 (1 = 7일에 딱 맞게)")
    burn_t = [(None, "green"), (6, "orange"), (14.4, "red")]
    b.series(
        "가용성 소진율",
        [
            ("slo:errors:ratio_rate5m / 0.005", "5분"),
            ("slo:errors:ratio_rate1h / 0.005", "1시간"),
            ("slo:errors:ratio_rate6h / 0.005", "6시간"),
        ],
        thresholds=burn_t,
        desc="1시간 · 5분이 둘 다 14.4 넘으면 🚨 SLOAvailabilityBurnFast, 6시간 · 30분이 6 넘으면 ⚠️ Slow",
        w=12,
    )
    b.series(
        "지연 소진율",
        [
            ("slo:slow:ratio_rate5m / 0.05", "5분"),
            ("slo:slow:ratio_rate1h / 0.05", "1시간"),
            ("slo:slow:ratio_rate6h / 0.05", "6시간"),
        ],
        thresholds=burn_t,
        w=12,
    )
    b.row("서비스별 (최근 24시간)")
    b.table(
        "서비스별 가용성",
        f"1 - sum by (service) (increase({ERR}[24h])) / sum by (service) (increase({REQ}[24h]))",
        {"service": "서비스"},
        value_name="가용성",
        unit="percentunit",
        w=8,
    )
    b.table(
        "서비스별 1초 안 응답",
        f"sum by (service) (increase({FAST}[24h])) / sum by (service) (increase({CNT}[24h]))",
        {"service": "서비스"},
        value_name="1초 안",
        unit="percentunit",
        w=8,
    )
    b.table(
        "서비스별 요청 수",
        f"sum by (service) (increase({REQ}[24h]))",
        {"service": "서비스"},
        value_name="요청",
        w=8,
    )
    b.series(
        "초당 요청 · 오류",
        [("slo:requests:rate5m", "전체 요청/초"), (f"sum(rate({ERR}[5m]))", "5xx/초")],
        "reqps",
        desc="세로선 = 배포 · 재시작. 오류가 배포 직후에 늘면 그 배포부터 의심",
        w=24,
        h=6,
    )
    return b


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for i, build in enumerate(
        (noc, overview, pipeline, nodes, ai, logs_board, web, databases, slo)
    ):
        board = build()
        path = OUT / f"0{i}-{board.uid.removeprefix('gamenuri-')}.json"
        path.write_text(
            json.dumps(board.json(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print(f"{path.name}: 패널 {sum(p['type'] != 'row' for p in board.panels)}개")


if __name__ == "__main__":
    main()
