#!/usr/bin/env bash
# PR 이벤트를 Slack #ci-cd 에 한 줄로 알린다 (pr-notify.yml 이 부른다). 보내기는 slack-notify.sh.
#   Gitea 기본 Slack 웹훅은 PR 본문 전체를 붙여 보내 읽기 어려워서 이것으로 바꿨다 (12/15).
#   환경 변수 (워크플로가 이벤트 내용에서 채움 — 제목 등은 run 에 직접 넣지 않고 env 로만 받는다):
#     EVENT(pull_request | pull_request_review) · ACTION · NUM · TITLE · URL · AUTHOR · SENDER · MERGED · REVIEW
#   보내지 않는 것: 리뷰 코멘트만 단 것, 편집 · 동기화 등 위에 없는 action
set -uo pipefail
shopt -u patsub_replacement 2>/dev/null || true   # bash 5.2+: 치환 문자열의 & 를 '찾은 글자'로 바꾸지 않게 (&amp; 가 깨짐)
cd "$(dirname "$0")/../.."

# Slack mrkdwn 에서 특별한 글자 (& < >) — 제목에 있으면 링크가 깨진다
slack_esc() { local s=$1; s=${s//&/&amp;}; s=${s//</&lt;}; s=${s//>/&gt;}; printf '%s' "$s"; }
title=$(slack_esc "${TITLE:-}")
pr="<${URL:-}|#${NUM:-?} ${title}>"

msg=""
case "${EVENT:-}:${ACTION:-}" in
  pull_request:opened)   msg=":new: PR ${pr} — ${AUTHOR:-?}" ;;
  pull_request:reopened) msg=":arrows_counterclockwise: 다시 열림 ${pr} — ${SENDER:-?}" ;;
  pull_request:closed)
    if [[ "${MERGED:-}" == true ]]; then msg=":twisted_rightwards_arrows: 머지 ${pr} — ${SENDER:-?}"
    else msg=":wastebasket: 닫힘(머지 안 함) ${pr} — ${SENDER:-?}"; fi ;;
  pull_request_review:*)
    # Gitea 는 review.type 에 pull_request_review_approved / _rejected / _comment 를 준다 (GitHub 형식 state 도 받아 둔다)
    case "${REVIEW:-}" in
      *approved*|*APPROVED*) msg=":white_check_mark: 승인 ${pr} — ${SENDER:-?}" ;;
      *rejected*|*CHANGES_REQUESTED*|*changes_requested*) msg=":x: 변경 요청 ${pr} — ${SENDER:-?}" ;;
    esac ;;
esac

if [[ -z "$msg" ]]; then
  echo "알릴 것 없음 (event=${EVENT:-} action=${ACTION:-} review=${REVIEW:-})"
  exit 0
fi
NO_RUN_LINK=1 bash .gitea/ci/slack-notify.sh "$msg"
