"""Slack 대화형 경보 — 체크박스로 조치를 고르고 [선택한 조치 실행] 버튼으로 실행한다.

Socket Mode 를 쓴다: ai-monitor 가 Slack 쪽으로 연결을 열어 두므로 공인 주소 · HTTPS 가 필요 없다.
SLACK_BOT_TOKEN(xoxb-) · SLACK_APP_TOKEN(xapp-) · SLACK_CHANNEL 이 모두 있어야 켜진다.
없으면 기존 웹훅(slack.post)으로만 보낸다.

  경보 메시지 ─ 본문 + ☐ 조치 체크박스 + [선택한 조치 실행] [무시]
  [실행] 클릭 ─ SLACK_ACTION_USERS 확인 → 메시지에서 버튼 제거(중복 실행 방지)
              → actions.execute() → 같은 스레드에 결과 답글
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from ai_monitor import actions
from ai_monitor.actions import Proposal
from ai_monitor.config import get_settings

log = logging.getLogger("ai_monitor.slack_ui")
_app = None  # slack_bolt AsyncApp
_handler = None  # AsyncSocketModeHandler
KST = timezone(timedelta(hours=9))
_done: set[str] = set()  # 이미 처리한 메시지 ts (중복 클릭 방지)
_mute: dict[
    str, dict
] = {}  # 메시지 ts → [🔕 조용히] 대상 (ops_guard.mute_target · {"kind": "watch"})
_threads: dict[str, str] = {}  # 경보 fingerprint → 처음 올린 메시지 ts (해결 알림을 그 스레드에)
_channel_id: dict[str, str] = {}  # fingerprint → 그 메시지의 채널 ID (chat.update 는 ID 가 필요)


def enabled() -> bool:
    """토큰 모양까지 본다 — 운영 secret 은 없을 때 'unset' 으로 만들어 둔다."""
    s = get_settings()
    return (
        s.slack_bot_token.startswith("xoxb-")
        and s.slack_app_token.startswith("xapp-")
        and bool(s.slack_channel)
    )


def allowed_users() -> set[str]:
    return {u.strip() for u in get_settings().slack_action_users.split(",") if u.strip()}


def can_view(user: str) -> bool:
    """[다시 점검] · /gamenuri-status · 질문. 조치 권한자 + SLACK_VIEW_USERS ("*" = 누구나)."""
    view = {u.strip() for u in get_settings().slack_view_users.split(",") if u.strip()}
    return "*" in view or user in view or user in allowed_users()


def in_alert_channel(channel: str) -> bool:
    """경보 채널에서 온 것만 받는다 (DM · 다른 채널에서 봇을 불러 조회 · AI 를 쓰지 못하게)."""
    return channel == get_settings().slack_channel


_last_view: dict[str, float] = {}  # 사람별 마지막 [다시 점검] · 상태 명령 시각


def cooled_down(user: str) -> bool:
    """같은 사람이 짧은 간격으로 반복 실행(→ 조회 · AI 호출 반복)하지 못하게."""
    now = time.monotonic()
    if now - _last_view.get(user, -1e9) < get_settings().slack_view_cooldown_sec:
        return False
    _last_view[user] = now
    return True


def action_blocks(proposals: list[Proposal], mutable: bool = False) -> list[dict]:
    """조치 체크박스 + [선택한 조치 실행] [무시] [🔄 다시 점검] (+ [🔕 조용히]).
    조치가 없으면 [다시 점검] (+ [조용히])만."""
    recheck = {
        "type": "button",
        "action_id": "recheck",
        "text": {"type": "plain_text", "text": "🔄 다시 점검"},
        "value": "recheck",
    }
    tail = [recheck]
    if mutable:  # 점검 · 작업 중 경보 폭주를 막는다 (끝나면 저절로 다시 울림)
        tail.append(
            {
                "type": "button",
                "action_id": "mute",
                "text": {
                    "type": "plain_text",
                    "text": f"🔕 {get_settings().mute_minutes}분 조용히",
                },
                "value": "mute",
            }
        )
    if not proposals:
        return [{"type": "actions", "block_id": "run", "elements": tail}]
    options = [
        {"text": {"type": "plain_text", "text": p.label[:75]}, "value": p.value} for p in proposals
    ]
    return [
        {
            "type": "section",
            "block_id": "pick",
            "text": {"type": "mrkdwn", "text": "*조치 선택* — 체크한 뒤 [선택한 조치 실행]"},
            "accessory": {"type": "checkboxes", "action_id": "pick", "options": options},
        },
        {
            "type": "actions",
            "block_id": "run",
            "elements": [
                {
                    "type": "button",
                    "action_id": "run",
                    "style": "primary",
                    "text": {"type": "plain_text", "text": "선택한 조치 실행"},
                    "value": "run",
                    "confirm": {
                        "title": {"type": "plain_text", "text": "조치 실행"},
                        "text": {"type": "mrkdwn", "text": "선택한 조치를 지금 실행할까요?"},
                        "confirm": {"type": "plain_text", "text": "실행"},
                        "deny": {"type": "plain_text", "text": "취소"},
                    },
                },
                {
                    "type": "button",
                    "action_id": "dismiss",
                    "text": {"type": "plain_text", "text": "무시"},
                    "value": "dismiss",
                },
                *tail,
            ],
        },
    ]


def build_blocks(text: str, proposals: list[Proposal]) -> list[dict]:
    """본문이 글자뿐일 때 (해결 알림 등)."""
    body = [{"type": "section", "text": {"type": "mrkdwn", "text": text[:2900]}}]
    return body + (action_blocks(proposals) if proposals else [])


def selected(body: dict) -> list[str]:
    """[실행] 클릭 시점의 체크박스 선택값."""
    state = body.get("state", {}).get("values", {})
    return [o["value"] for o in state.get("pick", {}).get("pick", {}).get("selected_options", [])]


def closed_blocks(body: dict, note: str) -> list[dict]:
    """본문은 그대로 두고 체크박스 · 버튼만 지운 뒤 누가 무엇을 했는지 적는다."""
    keep = [
        b
        for b in body.get("message", {}).get("blocks", [])
        if b.get("block_id") not in ("pick", "run")
    ]
    return [*keep, {"type": "context", "elements": [{"type": "mrkdwn", "text": note}]}]


async def post_alert(
    text: str,
    proposals: list[Proposal],
    fingerprint: str = "",
    resolved: bool = False,
    blocks: list[dict] | None = None,
    thread_ts: str | None = None,
    mute: dict | None = None,
) -> bool:
    """firing 은 새 메시지, 같은 경보의 resolved 는 처음 메시지의 스레드 답글(채널에도 표시)."""
    if _app is None:
        return False
    channel = get_settings().slack_channel
    try:
        if resolved:
            # 처음 경보 스레드에 답글. 스레드를 모르면(ai-monitor 재시작 등) 버튼 없는 글 한 줄로
            first_ts = _threads.pop(fingerprint, None)
            r = await _app.client.chat_postMessage(
                channel=channel,
                thread_ts=first_ts,
                reply_broadcast=bool(first_ts),
                text=text[:3000],
            )
            return bool(r.get("ok"))
        full = (blocks or build_blocks(text, []))[:45] + action_blocks(proposals, bool(mute))
        r = await _app.client.chat_postMessage(
            channel=channel,
            text=text[:3000],  # 알림 미리보기 · 블록을 못 그리는 곳용
            blocks=full,
            thread_ts=thread_ts,
        )
        if r.get("ok") and mute:
            _mute[r["ts"]] = mute
        if r.get("ok") and fingerprint:
            _threads[fingerprint] = r["ts"]
            _channel_id[fingerprint] = r.get("channel", channel)
            if len(_threads) > 500:  # 해결 알림이 안 오는 경보로 계속 쌓이지 않게
                _threads.pop(next(iter(_threads)))
        return bool(r.get("ok"))
    except Exception as e:  # noqa: BLE001 — 실패하면 부르는 쪽이 웹훅으로 다시 보낸다
        print(f"[slack_ui] 전송 실패 {type(e).__name__}: {e}")
        return False


async def update_alert(
    fingerprint: str, text: str, proposals: list[Proposal], blocks: list[dict]
) -> bool:
    """먼저 올린 경보 메시지를 고친다 (AI 해석을 그 자리에 채움 · 체크박스는 그대로)."""
    ts = _threads.get(fingerprint)
    if _app is None or not ts:
        return False
    try:
        r = await _app.client.chat_update(
            channel=_channel_id.get(fingerprint, get_settings().slack_channel),
            ts=ts,
            text=text[:3000],
            blocks=blocks[:45] + action_blocks(proposals, ts in _mute),
        )
        return bool(r.get("ok"))
    except Exception as e:  # noqa: BLE001
        print(f"[slack_ui] 메시지 고치기 실패 {type(e).__name__}: {e}")
        return False


def thread_of(fingerprint: str) -> str | None:
    return _threads.get(fingerprint)


def forget(fingerprint: str) -> None:
    _threads.pop(fingerprint, None)


def link_threads(first: str, others: list[str]) -> None:
    """같은 메시지로 묶어 보낸 경보들이 같은 스레드를 쓰게 한다."""
    if ts := _threads.get(first):
        for fp in others:
            _threads[fp] = ts


def _register(app) -> None:  # noqa: ANN001
    @app.middleware
    async def log_incoming(body, next) -> None:  # noqa: ANN001, A002 — 무엇이 들어오는지 한 줄씩
        kind = body.get("type", "?")
        if kind == "event_callback":
            ev = body.get("event", {})
            print(f"[slack] 이벤트 받음: {ev.get('type')} (채널 {ev.get('channel')})")
        elif kind == "block_actions":
            acts = [a.get("action_id") for a in body.get("actions", [])]
            print(f"[slack] 버튼 받음: {acts}")
        else:
            print(f"[slack] 받음: {kind}")
        await next()

    @app.error
    async def on_error(error, body) -> None:  # noqa: ANN001 — 처리 중 오류를 감추지 않는다
        print(f"[slack] 처리 오류 {type(error).__name__}: {error} · {str(body)[:200]}")

    @app.action("pick")
    async def on_pick(ack) -> None:  # noqa: ANN001 — 체크만 하는 동작은 응답만
        await ack()

    @app.action("run")
    async def on_run(ack, body, client) -> None:  # noqa: ANN001
        await ack()
        user = body["user"]["id"]
        channel = body["channel"]["id"]
        ts = body["message"]["ts"]
        if user not in allowed_users():
            actions.stats["actions_denied"] += 1
            await client.chat_postEphemeral(
                channel=channel, user=user, text="조치 실행 권한이 없습니다 (SLACK_ACTION_USERS)."
            )
            return
        picked = [p for v in selected(body) if (p := actions.parse(v))]
        if not picked:
            await client.chat_postEphemeral(
                channel=channel, user=user, text="실행할 조치를 먼저 체크하세요."
            )
            return
        if ts in _done:
            await client.chat_postEphemeral(
                channel=channel, user=user, text="이미 처리된 경보입니다."
            )
            return
        _done.add(ts)
        names = ", ".join(p.label for p in picked)
        # '실행 중' 표시와 조치를 동시에 (Slack 왕복을 기다렸다가 조치하지 않는다)
        _, *results = await asyncio.gather(
            client.chat_update(
                channel=channel,
                ts=ts,
                text=body["message"].get("text", ""),
                blocks=closed_blocks(body, f"▶ <@{user}> 실행 중: {names}"),
            ),
            *(actions.execute(p, user) for p in picked),
        )
        from ai_monitor import watch

        watch.wake()  # 조치 직후 바로 다시 점검 (복구를 1초 확인보다 먼저 볼 수 있게)
        from ai_monitor import incidents  # ① 장애 타임라인에 조치 기록

        incidents.event_by_thread(ts, "조치", f"{user} 실행: " + " / ".join(results))
        await client.chat_postMessage(
            channel=channel,
            thread_ts=ts,
            text="*조치 결과*\n" + "\n".join(f"• {r}" for r in results),
        )
        await client.chat_update(
            channel=channel,
            ts=ts,
            text=body["message"].get("text", ""),
            blocks=closed_blocks(body, f"✔ <@{user}> 실행함: {names} (결과는 스레드)"),
        )

    @app.action("recheck")
    async def on_recheck(ack, body, client) -> None:  # noqa: ANN001 — 읽기 전용이지만 AI 를 부를 수 있음
        await ack()
        from ai_monitor.main import post_status  # 순환 import 방지

        user, channel = body["user"]["id"], body["channel"]["id"]
        if not can_view(user):
            await client.chat_postEphemeral(
                channel=channel, user=user, text="다시 점검할 권한이 없습니다 (SLACK_VIEW_USERS)."
            )
            return
        if not cooled_down(user):
            await client.chat_postEphemeral(
                channel=channel, user=user, text="방금 점검했습니다. 잠시 뒤 다시 눌러 주세요."
            )
            return
        await post_status(thread_ts=body["message"]["ts"])

    @app.command("/gamenuri-status")
    async def on_status_cmd(ack, command) -> None:  # noqa: ANN001 — Slack 앱에 명령을 등록했을 때만 동작
        user = command.get("user_id", "")
        if not can_view(user):
            await ack("점검을 요청할 권한이 없습니다 (SLACK_VIEW_USERS).")
            return
        if not cooled_down(user):
            await ack("방금 점검했습니다. 잠시 뒤 다시 요청해 주세요.")
            return
        await ack("점검 중입니다…")
        from ai_monitor.main import post_status

        await post_status()

    @app.event("app_mention")
    async def on_mention(event, client) -> None:  # noqa: ANN001 — ④ 질문 응답
        from ai_monitor import qa

        user, channel = event.get("user", ""), event.get("channel", "")
        thread = event.get("thread_ts") or event["ts"]
        if not in_alert_channel(channel):  # 다른 채널 · DM 은 조용히 무시 (로그만)
            print(f"[qa] 경보 채널 밖 질문 무시: 채널 {channel}")
            return
        if not can_view(user):
            await client.chat_postEphemeral(
                channel=channel, user=user, text="질문할 권한이 없습니다 (SLACK_VIEW_USERS)."
            )
            return
        print(f"[qa] 질문 받음 ({user}): {event.get('text', '')[:80]}")
        await client.chat_postMessage(
            channel=channel, thread_ts=thread, text="🔎 지표를 찾아보는 중…"
        )
        reply = await qa.answer(event.get("text", ""), user)
        await client.chat_postMessage(channel=channel, thread_ts=thread, text=reply[:3800])

    @app.event("message")
    async def on_message(ack) -> None:  # noqa: ANN001 — message 구독이 켜져 있어도 경고 없이 무시
        await ack()

    @app.action("mute")
    async def on_mute(ack, body, client) -> None:  # noqa: ANN001
        await ack()
        from ai_monitor import ops_guard, watch

        user = body["user"]["id"]
        channel, ts = body["channel"]["id"], body["message"]["ts"]
        if user not in allowed_users():
            await client.chat_postEphemeral(
                channel=channel, user=user, text="조용히 할 권한이 없습니다 (SLACK_ACTION_USERS)."
            )
            return
        target = _mute.get(ts)
        minutes = get_settings().mute_minutes
        until = (datetime.now(KST) + timedelta(minutes=minutes)).strftime("%H:%M")
        if target is None:  # ai-monitor 재시작 등으로 대상을 잊음
            await client.chat_postEphemeral(
                channel=channel,
                user=user,
                text="대상을 찾지 못했습니다. Alertmanager 화면에서 직접 silence 하세요.",
            )
            return
        try:
            if target["kind"] == "watch":
                watch.mute(minutes * 60)
                what = "자동 점검 알림"
            else:
                sid = await ops_guard.silence(target["matchers"], minutes, user)
                what = "경보 " + " · ".join(f"{k}={v}" for k, v in target["matchers"].items())
                what += f" (silence `{sid[:8]}`)"
        except Exception as e:  # noqa: BLE001
            await client.chat_postEphemeral(
                channel=channel, user=user, text=f"조용히 실패: {type(e).__name__}: {e}"
            )
            return
        await client.chat_postMessage(
            channel=channel,
            thread_ts=ts,
            text=f"🔕 <@{user}> {what} — {until} KST 까지 조용히 (끝나면 저절로 다시 울림)",
        )

    @app.action("dismiss")
    async def on_dismiss(ack, body, client) -> None:  # noqa: ANN001
        await ack()
        user = body["user"]["id"]
        if user not in allowed_users():  # 무시는 경보를 닫아 버리므로 조치 권한자만 (보안 A-02)
            await client.chat_postEphemeral(
                channel=body["channel"]["id"],
                user=user,
                text="무시할 권한이 없습니다 (SLACK_ACTION_USERS).",
            )
            return
        _done.add(body["message"]["ts"])
        await client.chat_update(
            channel=body["channel"]["id"],
            ts=body["message"]["ts"],
            text=body["message"].get("text", ""),
            blocks=closed_blocks(body, f"– <@{user}> 무시함"),
        )


async def start() -> None:
    """lifespan 에서 호출. 토큰이 없거나 연결에 실패해도 ai-monitor 는 계속 돈다."""
    global _app, _handler
    if not enabled():
        return
    try:
        from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
        from slack_bolt.async_app import AsyncApp

        s = get_settings()
        _app = AsyncApp(token=s.slack_bot_token)
        _register(_app)
        _handler = AsyncSocketModeHandler(_app, s.slack_app_token)
        await _handler.connect_async()
        print(f"[slack_ui] Socket Mode 연결됨 · 조치 모드={s.action_mode}")
    except Exception as e:  # noqa: BLE001
        print(f"[slack_ui] 시작 실패 → 웹훅만 사용: {type(e).__name__}: {e}")
        _app = _handler = None


async def stop() -> None:
    if _handler is not None:
        await _handler.close_async()
