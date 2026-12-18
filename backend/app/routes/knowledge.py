"""Local knowledge base API (Phase 5 Step 2).

All extraction, chunking, storage and BM25 scoring live in
`app.services.knowledge_service`; these routes only translate HTTP. Nothing here
executes a tool or touches anything outside the two knowledge tables.
"""
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.knowledge import (
    KnowledgeDocumentOut,
    KnowledgeSearchIn,
    KnowledgeSearchOut,
    KnowledgeTextIn,
)
from app.services import knowledge_service as svc

router = APIRouter(prefix="/api/knowledge", tags=["Knowledge"])


def _http(exc: svc.KnowledgeError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/documents", response_model=list[KnowledgeDocumentOut])
def list_documents(db: Session = Depends(get_db)):
    return svc.list_documents(db)


@router.post("/ingest/text", response_model=KnowledgeDocumentOut, status_code=201)
def ingest_text(data: KnowledgeTextIn, db: Session = Depends(get_db)):
    try:
        row = svc.ingest_text(db, data.title, data.text, data.source_path)
    except svc.KnowledgeError as exc:
        raise _http(exc) from None
    return svc.document_view(row)


@router.post("/ingest/upload", response_model=KnowledgeDocumentOut, status_code=201)
async def ingest_upload(file: UploadFile = File(...), title: Optional[str] = Form(None),
                        db: Session = Depends(get_db)):
    try:
        raw = await file.read(svc.MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    try:
        row = svc.ingest_upload(db, file.filename or "", raw, title=title)
    except svc.KnowledgeError as exc:
        raise _http(exc) from None
    return svc.document_view(row)


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, db: Session = Depends(get_db)):
    try:
        svc.delete_document(db, doc_id)
    except svc.KnowledgeError as exc:
        raise _http(exc) from None
    return Response(status_code=204)


@router.post("/search", response_model=KnowledgeSearchOut)
def search(data: KnowledgeSearchIn, db: Session = Depends(get_db)):
    try:
        return svc.search(db, data.query, data.top_k)
    except svc.KnowledgeError as exc:
        raise _http(exc) from None
