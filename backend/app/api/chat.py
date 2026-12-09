"""챗봇. 로그인 없이 쓴다. 얇게 두고 일은 services/chat.py가 한다."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_read_db
from app.services import chat

router = APIRouter(prefix="/api")


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)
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
