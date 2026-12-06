from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.ai.openai_service import AIServiceError, OpenAIService, get_ai_service

router = APIRouter(prefix="/api/ai", tags=["ai"])


class AITestRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)


@router.get("/status")
def ai_status(svc: OpenAIService = Depends(get_ai_service)):
    # Never returns the key itself, only whether it exists.
    return {
        "configured": svc.configured,
        "api_key_set": svc.settings.openai_api_key is not None,
        "model": svc.settings.openai_model,
    }


@router.post("/test")
def ai_test(data: AITestRequest, svc: OpenAIService = Depends(get_ai_service)):
    try:
        reply = svc.complete(
            [
                {"role": "system", "content": "You are NEXUS AI. Reply briefly."},
                {"role": "user", "content": data.prompt.strip()},
            ]
        )
    except AIServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    return {"reply": reply, "model": svc.settings.openai_model}
