from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ChatMessage
from app.schemas import ChatMessageOut, ChatRequest, ChatResponse
from app.services.chat_service import generate_reply

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.get("/history", response_model=list[ChatMessageOut])
def history(limit: int = 100, db: Session = Depends(get_db)):
    limit = max(1, min(limit, 500))
    rows = db.scalars(
        select(ChatMessage).order_by(ChatMessage.id.desc()).limit(limit)
    ).all()
    return list(reversed(rows))


@router.post("", response_model=ChatResponse)
def send_message(data: ChatRequest, db: Session = Depends(get_db)):
    user_msg = ChatMessage(role="user", content=data.message)
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    reply = ChatMessage(role="assistant", content=generate_reply(data.message))
    db.add(reply)
    db.commit()
    db.refresh(reply)

    return ChatResponse(user_message=user_msg, assistant_message=reply)
