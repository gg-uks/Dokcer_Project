"""챗봇. 로그인 없이 쓴다. 얇게 두고 일은 services/chat.py가 한다."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_read_db
from app.services import chat

router = APIRouter(prefix="/api")

TURN_CHARS = 4000


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    # 화면은 서버가 준 답을 그대로 돌려보낸다. 긴 답 때문에 다음 질문이 막히지 않게 자르기만 한다
    content: Annotated[str, AfterValidator(lambda v: v[:TURN_CHARS])]
    game_id: int | None = None  # 그 답이 다룬 게임 (답 응답의 game_id를 그대로 돌려준다)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    # 화면이 보내는 직전 대화. '그럼 사양은?' 같은 이어 묻기를 풀 때 쓴다
    history: list[Turn] = Field(default=[], max_length=10)


@router.post("/chat", response_model=chat.ChatOut)
def ask(body: ChatIn, db: Annotated[Session, Depends(get_read_db)]) -> chat.ChatOut:
    return chat.ask(
        db, body.message, history=[chat.Turn(t.role, t.content, t.game_id) for t in body.history]
    )
