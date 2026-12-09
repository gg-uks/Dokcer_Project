"""챗봇의 서비스 기능 소개. 설명은 코드·README에 있는 내용만 정해진 문장으로 답한다(AI 안 씀)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Feature:
    words: tuple[str, ...]  # 질문에 이 말이 있으면(띄어쓰기 무시) 이 기능을 소개한다
    title: str
    text: str
    link: str | None = None


FEATURES = (
    Feature(
        ("스팀연동", "스팀계정", "steam연동", "맞춤추천", "성향", "취향", "좋아하는게임"),
        "플레이 성향 맞춤 추천",
        "마이페이지의 '맞춤 추천'에서 Steam ID(17자리)를 연동하면, 보유 게임과 플레이 시간으로 "
        "즐기는 장르를 분석해요. 많이 플레이한 장르에서 아직 없는 게임을 장르 비중과 긍정 비율로 "
        "골라 추천해요. 로그인이 필요하고, Steam 프로필과 게임 세부 정보가 공개여야 해요.",
        "/me",
    ),
    Feature(
        ("목표가", "알림", "메일"),
        "목표가 알림",
        "원하는 가격을 정해 두면 그 가격에 도달했을 때 메일로 알려 줘요. 로그인이 필요해요.",
        "/me",
    ),
    Feature(
        ("내pc", "내컴", "사양판정", "돌아가"),
        "내 PC 사양 판정",
        "마이페이지에 내 PC 사양을 저장하면, 게임 상세 화면에서 AI가 최소·권장 사양과 비교해 줘요. "
        "로그인이 필요해요.",
        "/me",
    ),
    Feature(
        ("가격비교",),
        "가격 비교",
        "PC 스토어와 다나와 콘솔 가격을 게임 상세 화면에서 한 번에 비교해요.",
        "/search",
    ),
    Feature(
        ("구매타이밍", "할인예측"),
        "구매 타이밍 · 할인 예측",
        "가격 이력을 바탕으로 지금 살지 기다릴지, 다음 할인이 언제쯤일지 "
        "게임 상세 화면에서 알려 줘요.",
    ),
    Feature(
        ("리뷰요약",),
        "리뷰 AI 요약",
        "Steam 리뷰의 키워드를 뽑아 AI가 한두 줄로 요약해요. 하루 한 번 미리 만들어 둬요.",
    ),
    Feature(
        ("동접", "동시접속", "접속자"),
        "동접자 추천 · 경고",
        "접속자가 많은 게임을 추천하고, 접속자가 적은 온라인 게임은 경고해요.",
        "/",
    ),
    Feature(
        ("실시간검색", "검색어"),
        "실시간 검색어",
        "최근 1시간 동안 많이 검색된 게임 TOP 10을 홈에서 보여 줘요.",
        "/",
    ),
    Feature(
        ("로그인", "회원가입", "가입"),
        "구글 로그인",
        "구글 계정으로 가입하고 로그인해요.",
        "/login",
    ),
)

OVERVIEW_WORDS = ("기능", "도움말", "뭐할수", "무엇을할수", "뭘할수", "뭐물어", "사용법")


def answer(question: str) -> tuple[str, str | None] | None:
    """(답, 바로 가기 경로). 기능을 묻는 말이 아니면 None."""
    q = "".join(question.split()).casefold()
    for feature in FEATURES:
        if any(word in q for word in feature.words):
            return f"{feature.title}\n{feature.text}", feature.link
    if any(word in q for word in OVERVIEW_WORDS):
        titles = "\n".join(f"- {f.title}" for f in FEATURES)
        return (
            f"겜누리의 기능이에요.\n{titles}\n\n"
            "챗봇에는 게임의 가격·사양·리뷰를 묻거나 '2만원 이하 게임 추천',\n"
            "'4시간 안에 깨는 게임'처럼 물어보세요. "
            "기능 이름으로 물으면 자세히 알려 드려요.",
            None,
        )
    return None
