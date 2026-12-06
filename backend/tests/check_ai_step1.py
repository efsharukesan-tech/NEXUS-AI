"""Offline test: a fake OpenAI server, so no API key or internet needed.
Run from the backend folder:  python tests/check_ai_step1.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService, get_ai_service
from app.routes.ai_routes import router

OK = {"id": "x", "object": "chat.completion", "created": 1, "model": "m",
      "choices": [{"index": 0, "finish_reason": "stop",
                   "message": {"role": "assistant", "content": "Hi from fake OpenAI"}}]}


def make_client(handler, key="sk-test", model="test-model"):
    settings = AISettings(openai_api_key=key, openai_model=model, openai_max_retries=0)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    svc = OpenAIService(settings, http_client=http)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_ai_service] = lambda: svc
    return TestClient(app)


def raises(exc):
    def h(request):
        raise exc
    return h


cases = [
    ("success", make_client(lambda r: httpx.Response(200, json=OK)), 200),
    ("bad key (401)", make_client(lambda r: httpx.Response(401, json={"error": {"message": "x"}})), 502),
    ("rate limit (429)", make_client(lambda r: httpx.Response(429, json={"error": {"message": "x"}})), 429),
    ("model not found (404)", make_client(lambda r: httpx.Response(404, json={"error": {"message": "x"}})), 400),
    ("server error (500)", make_client(lambda r: httpx.Response(500, json={"error": {"message": "x"}})), 502),
    ("timeout", make_client(raises(httpx.ReadTimeout("t"))), 504),
    ("network down", make_client(raises(httpx.ConnectError("c"))), 503),
    ("no api key", make_client(lambda r: httpx.Response(200, json=OK), key=None), 503),
    ("no model", make_client(lambda r: httpx.Response(200, json=OK), model=None), 503),
]
failed = 0
for name, c, expected in cases:
    r = c.post("/api/ai/test", json={"prompt": "hello"})
    ok = r.status_code == expected
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {r.status_code}, expected {expected}  {r.json().get('detail', '')}")

c = make_client(lambda r: httpx.Response(200, json=OK))
s = c.get("/api/ai/status").json()
ok = s["configured"] and "sk-test" not in str(s)
failed += not ok
print(f"{'PASS' if ok else 'FAIL'}  status never leaks key: {s}")
ok = c.post("/api/ai/test", json={"prompt": ""}).status_code == 422
failed += not ok
print(f"{'PASS' if ok else 'FAIL'}  empty prompt rejected (422)")
print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
