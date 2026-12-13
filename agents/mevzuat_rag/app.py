"""
app.py — FastAPI endpoints المحسّنة
التحسينات:
- /query/stream endpoint للـ streaming
- /query مع conversation history
- Cache تلقائي للأسئلة المتكررة
- Rate limiting بسيط
- أفضل error messages
"""

import logging
import time
import uuid
from collections import defaultdict
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
BASE_DIR = Path(__file__).resolve().parent
from config import API_HOST, API_PORT, CHROMA_COLLECTION, EMBEDDING_MODEL, LLM_MODEL
from rag_service import (
    EvrenServiceError,
    collection,
    generate_answer,
    generate_answer_stream,
    get_cached,
    normalize_question,
    retrieve_documents,
    set_cache,
)
from schemas import HealthResponse, QueryRequest, QueryResponse, SourceResponse

Path("logs").mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler("logs/app.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("kamu-api")

# ─── Rate Limiting بسيط ────────────────────────────────────────────────────────

_request_counts: dict[str, list[float]] = defaultdict(list)
RATE_LIMIT     = 30   # طلب
RATE_WINDOW    = 60   # ثانية


def check_rate_limit(ip: str) -> bool:
    now = time.time()
    timestamps = [t for t in _request_counts[ip] if now - t < RATE_WINDOW]
    _request_counts[ip] = timestamps
    if len(timestamps) >= RATE_LIMIT:
        return False
    _request_counts[ip].append(now)
    return True


# ─── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Kamu RAG AI API",
    description="Türk kamu mevzuatına dayalı RAG sistemi",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Routes ────────────────────────────────────────────────────────────────────

@app.get("/chat")
def chat_ui():
    chat_file = BASE_DIR / "chat.html"

    if not chat_file.exists():
        raise HTTPException(
            status_code=404,
            detail=f"chat.html bulunamadı: {chat_file}"
        )

    return FileResponse(chat_file)


@app.get("/health", response_model=HealthResponse)
def health():
    return HealthResponse(
        status="ok",
        collection=CHROMA_COLLECTION,
        document_count=collection.count(),
        embedding_model=EMBEDDING_MODEL,
        llm_model=LLM_MODEL,
    )


@app.post("/query", response_model=QueryResponse)
def query_rag(item: QueryRequest, request: Request):
    """
    الـ endpoint الرئيسي — يدعم:
    - Cache للأسئلة المتكررة
    - Conversation history
    - Rate limiting
    """
    client_ip = request.client.host if request.client else "unknown"

    if not check_rate_limit(client_ip):
        raise HTTPException(429, "Çok fazla istek. Lütfen bekleyin.")

    request_id = str(uuid.uuid4())
    t0 = time.time()

    try:
        question = normalize_question(item.question)
        top_k    = item.top_k or 5

        # تحقق من الـ cache أولاً (بدون history)
        if not item.history:
            cached = get_cached(question, top_k)
            if cached:
                logger.info("Cache hit | request_id=%s", request_id)
                return QueryResponse(**{**cached, "request_id": request_id, "cached": True})

        # Retrieval
        documents = retrieve_documents(question, top_k)

        if not documents:
            return QueryResponse(
                request_id=request_id,
                answer="Bu bilgi mevcut belgelerde bulunamadı.",
                sources=[],
                retrieved_chunks=0,
                elapsed=round(time.time() - t0, 2),
                cached=False,
            )

        # Generation
        answer = generate_answer(question, documents, item.history)

        sources = [
            SourceResponse(
                document_name=doc["metadata"].get("document_name"),
                law_number=doc["metadata"].get("law_number"),
                madde=doc["metadata"].get("madde"),
                chunk_id=doc["metadata"].get("chunk_id"),
                score=doc.get("score"),
            )
            for doc in documents
        ]

        result = dict(
            answer=answer,
            sources=sources,
            retrieved_chunks=len(documents),
            elapsed=round(time.time() - t0, 2),
            cached=False,
        )

        # احفظ في الـ cache (بدون history)
        if not item.history:
            set_cache(question, top_k, result)

        logger.info(
            "Sorgu tamamlandı | %.2fs | %d kaynak | request_id=%s",
            result["elapsed"], len(documents), request_id,
        )

        return QueryResponse(request_id=request_id, **result)

    except EvrenServiceError as error:
        headers = (
            {"Retry-After": str(error.retry_after)}
            if error.retry_after is not None
            else None
        )
        logger.warning("Mevzuat hizmeti isteği tamamlanamadı | code=%s", error.code)
        raise HTTPException(
            status_code=error.status_code,
            detail=error.public_message,
            headers=headers,
        ) from None
    except HTTPException:
        raise
    except Exception:
        logger.error("Soru işlenemedi | request_id=%s", request_id)
        raise HTTPException(
            status_code=500,
            detail={
                "message": "Soru işlenirken hata oluştu.",
                "request_id": request_id,
                "error": "İşlem tamamlanamadı. Lütfen daha sonra yeniden deneyin.",
            },
        ) from None


@app.post("/query/stream")
def query_stream(item: QueryRequest, request: Request):
    """
    Streaming endpoint — يرجع الإجابة token by token.
    مفيد للـ frontend لعرض الإجابة تدريجياً.
    """
    client_ip = request.client.host if request.client else "unknown"
    if not check_rate_limit(client_ip):
        raise HTTPException(429, "Çok fazla istek.")

    try:
        question  = normalize_question(item.question)
        top_k     = item.top_k or 5
        documents = retrieve_documents(question, top_k)

        if not documents:
            def empty():
                yield "Bu bilgi mevcut belgelerde bulunamadı."
            return StreamingResponse(empty(), media_type="text/plain")

        tokens = iter(generate_answer_stream(question, documents, item.history))
        # Start generation before HTTP headers: an initial timeout/429/503 must
        # remain an HTTP error rather than an apparently successful text stream.
        sentinel = object()
        first_token = next(tokens, sentinel)
    except EvrenServiceError as error:
        headers = (
            {"Retry-After": str(error.retry_after)}
            if error.retry_after is not None
            else None
        )
        logger.warning("Mevzuat akışı başlatılamadı | code=%s", error.code)
        raise HTTPException(
            status_code=error.status_code,
            detail=error.public_message,
            headers=headers,
        ) from None
    except HTTPException:
        raise
    except Exception:
        logger.error("Mevzuat akışı başlatılamadı.")
        raise HTTPException(
            status_code=500,
            detail="Yanıt akışı başlatılamadı. Lütfen yeniden deneyin.",
        ) from None

    def token_stream():
        try:
            if first_token is not sentinel:
                yield first_token
            yield from tokens
        except EvrenServiceError as error:
            # Headers/body have started, so HTTP status can no longer change.
            # Abort the transport without inventing tokens or an SSE protocol.
            logger.warning("Mevzuat akışı tamamlanamadı | code=%s", error.code)
            raise RuntimeError("Mevzuat yanıt akışı tamamlanamadı.") from None
        except Exception:
            logger.error("Mevzuat yanıt akışı tamamlanamadı.")
            raise RuntimeError("Mevzuat yanıt akışı tamamlanamadı.") from None
        finally:
            close = getattr(tokens, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    logger.warning("Mevzuat akış kaynağı kapatılamadı.")

    return StreamingResponse(token_stream(), media_type="text/plain; charset=utf-8")


@app.get("/cache/stats")
def cache_stats():
    """إحصائيات الـ cache."""
    from rag_service import _answer_cache
    return {"cached_questions": len(_answer_cache)}


@app.delete("/cache/clear")
def cache_clear():
    """تفريغ الـ cache."""
    from rag_service import _answer_cache
    _answer_cache.clear()
    return {"status": "cache temizlendi"}


# ─── Entrypoint ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
   uvicorn.run(
    app,
    host=API_HOST,
    port=API_PORT,
    reload=False
)
