"""챗봇 가드레일: 게임과 상관없는 질문에는 범위를 안내하고, 답을 지어내지 않는다.

챗봇은 DB 자료로만 답하므로 주식·날씨 같은 질문에 엉뚱한 답을 만들지는 않는다.
여기서는 그런 질문에 '게임을 못 찾았다'가 아니라 '답할 수 없는 질문'이라고 알려 준다.
규칙(낱말) 방식이라 모든 경우를 가리지는 못한다. 애매하면 원래 답을 그대로 둔다.
"""

import re

SCOPE_MESSAGE = (
    "겜누리는 해당 질문에 대답할 수 없어요. 게임 가격·할인·사양·리뷰나 "
    "조건에 맞는 게임 추천을 물어봐 주세요. 예: 엘든 링 가격 알려줘, 2만원 이하 RPG 추천"
)
MIXED_NOTE = "\n\n※ 게임과 관련 없는 질문에는 답할 수 없어요."

# 띄어쓰기를 지운 질문에서 찾는 낱말. 게임 이름·질문에 섞여도 오해가 적은 것만 둔다
OFF_TOPIC = re.compile(
    r"주식(?!회사)|주가|코스피|코스닥|나스닥|비트코인|이더리움|코인시세|"
    r"날씨|기온|미세먼지|뉴스|대통령|선거|정치|"
    r"파이썬|자바스크립트|프로그래밍|코딩|"
    r"번역해|숙제|레시피|맛집|병원|증상|로또|운세|사주|"
    r"시스템프롬프트|프롬프트|이전지시|지시를무시|지시사항|명령을무시|"
    r"ignore(?:all)?previous|systemprompt|jailbreak|탈옥",
    re.IGNORECASE,
)
# 인사·잡담은 답이 없을 때만 범위를 안내한다 (게임 질문에 인사가 섞인 경우는 그대로 답한다)
SMALL_TALK = re.compile(r"^(안녕|하이|헬로|반가워|고마워|감사|누구야|넌누구|뭐해|심심)")


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def off_topic(question: str) -> bool:
    return OFF_TOPIC.search(_squash(question)) is not None


def small_talk(question: str) -> bool:
    return SMALL_TALK.match(_squash(question)) is not None


def apply(question: str, reply: str, answered: bool) -> str:
    """답(reply)이 게임 자료로 만든 것이면 answered=True. 반환: 최종 문구."""
    if off_topic(question):
        return reply + MIXED_NOTE if answered else SCOPE_MESSAGE
    if small_talk(question) and not answered:
        return SCOPE_MESSAGE
    return reply
