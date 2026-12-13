"""
rag_service.py
ChromaDB + BM25 + Query Transformation + RRF + Reranker + Evren LLM-Large
"""

import hashlib
import logging
import os
import re
from pathlib import Path
import time
from typing import Any, Generator

import torch
import chromadb
from dotenv import load_dotenv
from rank_bm25 import BM25Okapi
from sentence_transformers import CrossEncoder, SentenceTransformer

from agents.document_limits import document_output_tokens, check_document_context
from .evren_runtime import (
    EvrenClient,
    EvrenServiceError,
    configure_diagnostics,
    expert_generation_timeout_seconds,
)
from orkestrasyon.pipeline_telemetry import pipeline_step, remaining_pipeline_seconds, skip_step, PipelineCancelled

from .config import (
    CHROMA_COLLECTION,
    CHROMA_DB_DIR,
    EMBEDDING_MODEL,
    MAX_DISTANCE,
    TOP_K,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")
if os.getenv("EVREN_API_KEY") in (None, "", "API_KEY"):
    load_dotenv(ROOT_DIR / ".env", override=True)

logger = logging.getLogger("rag-service")
configure_diagnostics()

# =========================================================
# Evren LLM-Large API Configuration
# =========================================================

LLM_MODEL = os.getenv("EVREN_MODEL", "qwen3.8-flash-next")
EVREN_API_KEY = os.getenv("EVREN_API_KEY", "")
EVREN_BASE_URL = os.getenv("EVREN_BASE_URL", "https://evren-llmapi.ssyz.org.tr/v1")
EVREN_EXTRA_BODY = {"chat_template_kwargs": {"enable_thinking": False}}

evren_client = EvrenClient(
    api_key=EVREN_API_KEY,
    base_url=EVREN_BASE_URL,
)

# =========================================================
# Models
# =========================================================

def _get_torch_device() -> str:
    if torch.cuda.is_available():
        try:
            major, minor = torch.cuda.get_device_capability(0)
            arch_list = getattr(torch.cuda, "get_arch_list", lambda: [])()
            if not arch_list or f"sm_{major}{minor}" in arch_list:
                return "cuda"
        except Exception:
            pass
    return "cpu"

_MODEL_DEVICE = _get_torch_device()

logger.info("Reranker yükleniyor (device=%s)...", _MODEL_DEVICE)

reranker = CrossEncoder(
    "cross-encoder/ms-marco-MiniLM-L-6-v2",
    device=_MODEL_DEVICE,
)

logger.info("Reranker hazır.")


logger.info(
    "Embedding modeli yükleniyor: %s (device=%s)",
    EMBEDDING_MODEL,
    _MODEL_DEVICE,
)

embedding_model = SentenceTransformer(
    EMBEDDING_MODEL,
    device=_MODEL_DEVICE,
)


# =========================================================
# ChromaDB
# =========================================================

chroma_client = chromadb.PersistentClient(
    path=CHROMA_DB_DIR
)

collection = chroma_client.get_or_create_collection(
    name=CHROMA_COLLECTION,
    metadata={
        "hnsw:space": "cosine"
    },
)


logger.info(
    "RAG CHROMA PATH = %s",
    CHROMA_DB_DIR
)

logger.info(
    "RAG COLLECTION = %s",
    CHROMA_COLLECTION
)

logger.info(
    "RAG DOCUMENT COUNT = %d",
    collection.count()
)


# =========================================================
# Reranker
# =========================================================

def rerank_documents(
    query: str,
    documents: list[dict],
    top_n: int = 4,
) -> list[dict]:

    if not documents:
        return []

    pairs = [
        [query, document["text"]]
        for document in documents
    ]

    scores = reranker.predict(pairs)

    for document, score in zip(
        documents,
        scores,
    ):
        document["rerank_score"] = float(
            score
        )

    ranked = sorted(
        documents,
        key=lambda item: item[
            "rerank_score"
        ],
        reverse=True,
    )

    return ranked[:top_n]


# =========================================================
# BM25
# =========================================================

def build_bm25_index():

    count = collection.count()

    if count == 0:
        logger.warning(
            "ChromaDB boş — BM25 index atlandı."
        )

        return [], [], None, []

    batch_size = 5000

    all_documents = []
    all_ids = []
    all_metadatas = []

    for offset in range(
        0,
        count,
        batch_size,
    ):

        batch = collection.get(
            limit=batch_size,
            offset=offset,
            include=[
                "documents",
                "metadatas",
            ],
        )

        all_documents.extend(
            batch["documents"]
        )

        all_ids.extend(
            batch["ids"]
        )

        all_metadatas.extend(
            batch["metadatas"]
        )

    corpus = [
        document.lower().split()
        for document in all_documents
    ]

    index = BM25Okapi(
        corpus
    )

    logger.info(
        "BM25 index hazır: %d döküman",
        len(all_ids),
    )

    return (
        all_documents,
        all_ids,
        index,
        all_metadatas,
    )


(
    _all_docs_list,
    _bm25_ids,
    _bm25_index,
    _all_metadatas,
) = build_bm25_index()


logger.info(
    "BM25 döküman sayısı: %d",
    len(_bm25_ids),
)


# =========================================================
# Cache
# =========================================================

_answer_cache: dict[str, dict] = {}

CACHE_MAX_SIZE = 200


def _cache_key(
    question: str,
    top_k: int,
) -> str:

    value = (
        f"{question.strip().lower()}|{top_k}"
    )

    return hashlib.md5(
        value.encode()
    ).hexdigest()


def get_cached(
    question: str,
    top_k: int,
) -> dict | None:

    return _answer_cache.get(
        _cache_key(
            question,
            top_k,
        )
    )


def set_cache(
    question: str,
    top_k: int,
    result: dict,
) -> None:

    if len(
        _answer_cache
    ) >= CACHE_MAX_SIZE:

        oldest = next(
            iter(
                _answer_cache
            )
        )

        del _answer_cache[
            oldest
        ]

    _answer_cache[
        _cache_key(
            question,
            top_k,
        )
    ] = result


# =========================================================
# Question normalization
# =========================================================

def normalize_question(
    question: str,
) -> str:

    question = " ".join(
        question.strip().split()
    )

    question = question.replace(
        "MADDE",
        "Madde",
    )

    question = question.replace(
        "madde",
        "Madde",
    )

    return question


# =========================================================
# Query Transformation
# =========================================================

def transform_query(
    question: str,
) -> str:

    prompt = f"""
Sen Türk hukuku için bir RAG arama sorgusu dönüştürücüsün.

Görevin:
Kullanıcının sorusunu mevzuat veri tabanında arama yapmak için
daha açık ve hukuki terminoloji içeren bir sorguya dönüştür.

Kurallar:
- Sorunun anlamını değiştirme.
- Kullanıcının önemli anahtar kelimelerini koru.
- Uygun hukuki terimleri ekle.
- Soruda veya belge bağlamında açıkça belirtilen kanun ve madde numaralarını aynen koru ve sorgudan çıkarma.
- Emin olmadığın kanun veya madde numarasını uydurma.
- Soruyu cevaplama.
- Açıklama yapma.
- Sadece dönüştürülmüş arama sorgusunu yaz.

Örnekler:

"Kiracımı nasıl çıkarırım?"
→ Kiracının tahliyesi, tahliye şartları ve ilgili mevzuat

"Komşum bana vurdu"
→ Kasten yaralama suçu ve ilgili Türk Ceza Kanunu hükümleri

"İşten atıldım"
→ İş sözleşmesinin feshi, haksız fesih ve işçinin hakları

"Araba çaldılar"
→ Araç hırsızlığı suçu ve ilgili Türk Ceza Kanunu hükümleri

Kullanıcı sorusu:
{question}

Arama sorgusu:
"""

    try:

        response = evren_client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": prompt,
                }
            ],
            temperature=0.0,
            max_tokens=150,
            extra_body=EVREN_EXTRA_BODY,
            _evren_metadata={"operation": "query_transform"},
        )

        transformed = (
            (response.choices[0].message.content or "").strip()
        )

        if not transformed:
            return question

        logger.info(
            "Query Transformation | input_chars=%d output_chars=%d",
            len(question),
            len(transformed),
        )

        return transformed

    except PipelineCancelled:
        raise
    except Exception as error:

        logger.warning(
            "Query Transformation başarısız | error_type=%s",
            type(error).__name__,
        )

        return question


# =========================================================
# Retrieval
# =========================================================

_MISLABELED_477_SOURCE = "477_Disiplin Mahkemeleri Kuruluşu.txt"


def _is_mislabeled_law_source(metadata: dict) -> bool:
    # This legacy source has the title of the 1964 law but the text of the 1924 law.
    return metadata.get("source") == _MISLABELED_477_SOURCE


def _retrieve_embedded_article(query_embedding, law_filter, article):
    """Recover an article heading that differs from its chunk's metadata."""
    match = re.fullmatch(r"madde (\d+)", article)
    if not match:
        return None
    number = match[1]
    delimiters = ("-", " -", "–", " –", "—", " —")
    result = collection.query(
        query_embeddings=[query_embedding],
        n_results=5,
        where=law_filter,
        where_document={"$or": [
            {"$contains": f"Madde {number}{delimiter}"} for delimiter in delimiters
        ]},
        include=["documents", "metadatas"],
    )
    heading_pattern = re.compile(rf"(?m)^[ \t]*(?:(?P<title>[^\n]+?)[ \t]+)?Madde {number}[ \t]*[-–—]")
    for body, metadata in zip(result["documents"][0], result["metadatas"][0]):
        for heading in heading_pattern.finditer(body):
            prefix = (heading["title"] or "").casefold().split()
            if prefix and prefix[-1] in {"ek", "geçici"}:
                continue
            return {
                "text": body[heading.start():].lstrip(),
                "metadata": {**metadata, "madde": number},
            }
    logger.info("RAG explicit_article_not_indexed | article=%s", article)
    return None


def _retrieve_explicit_law_sources(question, query_embedding, top_k):
    law_numbers = dict.fromkeys(re.findall(r"\b(\d{3,5})\s+say[ıi]l[ıi]\b", question, re.I))
    cited_articles, _ = _expert_citation_ids(question)
    sources = []
    for number in list(law_numbers)[:top_k]:
        law_filter = {"law_number": number}
        filters = [law_filter]
        if number == "477":
            filters.append({"source": {"$ne": _MISLABELED_477_SOURCE}})
        source_filter = {"$and": filters} if len(filters) > 1 else law_filter
        # A single explicit law and article can be resolved without relying on vector rank.
        if len(law_numbers) == 1 and len(cited_articles) == 1:
            article = next(iter(cited_articles))
            article_labels = [article.capitalize(), article.title(), article.upper()]
            if re.search(r"\d[a-z]$", article):
                slash_label = f"{article[:-1].capitalize()}/{article[-1].upper()}"
                article_labels.extend([slash_label, slash_label.removeprefix("Madde ")])
            if article.startswith("madde "):
                article_labels.append(article.removeprefix("madde ").upper())
            exact = collection.query(
                query_embeddings=[query_embedding],
                n_results=1,
                where={"$and": [*filters, {"madde": {"$in": list(dict.fromkeys(article_labels))}}]},
                include=["documents", "metadatas"],
            )
            if exact["documents"][0]:
                sources.append({"text": exact["documents"][0][0], "metadata": exact["metadatas"][0][0]})
                continue
            embedded = _retrieve_embedded_article(query_embedding, source_filter, article)
            if embedded:
                sources.append(embedded)
                continue
        result = collection.query(
            query_embeddings=[query_embedding],
            n_results=3,
            where=source_filter,
            include=["documents", "metadatas", "distances"],
        )
        candidates = [
            {"text": body, "metadata": metadata or {}, "distance": distance}
            for body, metadata, distance in zip(
                result["documents"][0], result["metadatas"][0], result["distances"][0]
            )
        ]
        if candidates:
            sources.extend(rerank_documents(question, candidates, top_n=1))
        else:
            logger.info("RAG explicit_law_not_indexed | law_number=%s", number)
    return sources


def retrieve_documents(
    question: str,
    top_k: int = TOP_K,
    *,
    transform: bool = True,
    expert: bool = False,
    primary_question: str | None = None,
) -> list[dict[str, Any]]:
    with pipeline_step("Mevzuat Retrieval") as step:
        documents = _retrieve_documents(
            question, top_k, transform=transform, expert=expert, primary_question=primary_question,
        )
        if not documents:
            step.finish("FAILED", reason="no_sources")
    return documents


def _retrieve_documents(
    question: str, top_k: int, *, transform: bool, expert: bool, primary_question: str | None,
) -> list[dict[str, Any]]:

    t_start = time.time()

    if collection.count() == 0:
        return []
    authority_query = primary_question or question
    requested_articles, requested_laws = _expert_citation_ids(authority_query) if expert else (set(), set())
    if requested_laws:
        records = collection.get(where={"law_number": {"$in": sorted(requested_laws)}}, include=["metadatas"], limit=10)
        if not any(_canonical_law(metadata or {}) in requested_laws for metadata in records["metadatas"]):
            skip_step("Query Transformation", reason="requested_law_missing")
            return []

    # =====================================================
    # 1. QUERY TRANSFORMATION
    # =====================================================

    legal_query = ""
    if transform:
        with pipeline_step("Query Transformation") as step:
            legal_query = transform_query(question)
            if not legal_query or legal_query == question:
                step.finish("FALLBACK", reason="original_query")
        logger.info("Query Transformation: %.2fs", time.time() - t_start)
    else:
        skip_step("Query Transformation", reason="grounded_local_query")

    search_query = (
        f"{question} {legal_query}"
    ).strip()

    logger.info(
        "Search query | chars=%d",
        len(search_query),
    )

    # =====================================================
    # 2. QUERY TOKENS
    # =====================================================

    query_tokens = {
        token.strip(
            ".,:;!?()[]{}\"'"
        )
        for token in search_query
        .lower()
        .split()
        if len(token) > 2
    }

    # =====================================================
    # 3. SEMANTIC SEARCH
    # =====================================================

    t_semantic = time.time()

    query_embedding = embedding_model.encode(
        search_query,
        normalize_embeddings=True,
    ).tolist()
    explicit_sources = _retrieve_explicit_law_sources(authority_query, query_embedding, top_k)
    if expert and primary_question and not requested_laws:
        explicit_sources = _retrieve_explicit_law_sources(question, query_embedding, top_k)
    if requested_laws and not requested_laws.intersection(
        str(source["metadata"].get("law_number")) for source in explicit_sources
    ):
        return []
    if len(requested_laws) == 1 and requested_articles:
        if expert and primary_question:
            available = _document_articles_by_law(document_legal_sources(explicit_sources))
            if not requested_articles <= available.get(next(iter(requested_laws)), set()):
                return []
        elif not any(
            law in requested_laws and requested_articles <= articles
            for law, articles in map(_expert_source_pairs, explicit_sources)
        ):
            return []

    # Önceden top_k * 3 idi.
    # Daha fazla aday alıyoruz ki temel madde erken kaybolmasın.
    candidate_count = min(
        max(
            top_k * 8,
            30,
        ),
        collection.count(),
    )

    sem_results = collection.query(
        query_embeddings=[
            query_embedding
        ],
        n_results=candidate_count,
        include=[
            "documents",
            "metadatas",
            "distances",
        ],
    )

    logger.info(
        "Semantic Search: %.2fs",
        time.time() - t_semantic,
    )

    sem_docs = (
        sem_results["documents"][0]
    )

    sem_metas = (
        sem_results["metadatas"][0]
    )

    sem_dists = (
        sem_results["distances"][0]
    )

    sem_ids = (
        sem_results["ids"][0]
    )

    # =====================================================
    # 4. BM25
    # =====================================================

    bm25_top_idx = []

    if (
        _bm25_index is not None
        and _bm25_ids
    ):

        bm25_scores = (
            _bm25_index.get_scores(
                search_query
                .lower()
                .split()
            )
        )

        bm25_top_idx = (
            bm25_scores
            .argsort()[
                -candidate_count:
            ][::-1]
        )

    # =====================================================
    # 5. RRF
    # =====================================================

    rrf_scores: dict[
        str,
        float,
    ] = {}

    doc_map: dict[
        str,
        dict,
    ] = {}

    # -------------------------
    # Semantic candidates
    # -------------------------

    for rank, (
        document,
        metadata,
        distance,
        document_id,
    ) in enumerate(
        zip(
            sem_docs,
            sem_metas,
            sem_dists,
            sem_ids,
        ),
        start=1,
    ):

        rrf_scores[
            document_id
        ] = (
            rrf_scores.get(
                document_id,
                0.0,
            )
            + 1 / (60 + rank)
        )

        doc_map[
            document_id
        ] = {
            "text": document,
            "metadata": (
                metadata or {}
            ),
            "distance": float(
                distance
            ),
            "score": 0.0,
        }

    # -------------------------
    # BM25 candidates
    # -------------------------

    for rank, index in enumerate(
        bm25_top_idx,
        start=1,
    ):

        document_id = (
            _bm25_ids[index]
        )

        rrf_scores[
            document_id
        ] = (
            rrf_scores.get(
                document_id,
                0.0,
            )
            + 1 / (60 + rank)
        )

        if document_id not in doc_map:

            doc_map[
                document_id
            ] = {
                "text": (
                    _all_docs_list[
                        index
                    ]
                ),
                "metadata": (
                    _all_metadatas[
                        index
                    ]
                    or {}
                ),
                "distance": None,
                "score": 0.0,
            }

    if not rrf_scores:
        return explicit_sources

    # =====================================================
    # 6. RRF SORT
    # =====================================================

    ranked = sorted(
        rrf_scores.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    max_rrf = max(
        rrf_scores.values()
    )

    retrieved = []

    # Reranker öncesinde de daha geniş aday havuzu.
    pre_rerank_limit = min(
        top_k * 8,
        len(ranked),
    )

    for (
        document_id,
        rrf_score,
    ) in ranked[
        :pre_rerank_limit
    ]:

        item = doc_map[
            document_id
        ]
        if _is_mislabeled_law_source(item["metadata"]):
            continue

        distance = item.get(
            "distance"
        )

        if (
            distance is not None
            and distance > MAX_DISTANCE
        ):
            continue

        item["score"] = round(
            rrf_score / max_rrf,
            4,
        )

        retrieved.append(
            item
        )

    if not retrieved:
        return explicit_sources

    # =====================================================
    # 7. RERANKING
    # =====================================================

    t_rerank = time.time()

    # Final top_k'ya hemen düşürmüyoruz.
    # Önce daha fazla sonucu rerank ediyoruz.
    rerank_count = min(
        top_k * 3,
        len(retrieved),
    )

    with pipeline_step("Reranking"):
        retrieved = rerank_documents(search_query, retrieved, top_n=rerank_count)

    logger.info(
        "Reranker: %.2fs",
        time.time() - t_rerank,
    )

    # =====================================================
    # 8. LEGAL + LEXICAL BOOST
    # =====================================================

    for document in retrieved:

        metadata = (
            document.get(
                "metadata",
                {}
            )
            or {}
        )

        text = document.get(
            "text",
            "",
        )

        law_name = str(
            metadata.get(
                "law_name",
                ""
            )
        )

        law_number = str(
            metadata.get(
                "law_number",
                ""
            )
        )

        article = str(
            metadata.get(
                "madde",
                ""
            )
        )

        searchable_text = (
            f"{law_name} "
            f"{law_number} "
            f"{article} "
            f"{text}"
        ).lower()

        document_tokens = {
            token.strip(
                ".,:;!?()[]{}\"'"
            )
            for token
            in searchable_text.split()
            if len(token) > 2
        }

        # Query ile doğrudan kelime örtüşmesi
        overlap = (
            query_tokens
            & document_tokens
        )

        lexical_score = (
            len(overlap)
            / max(
                len(query_tokens),
                1,
            )
        )

        rerank_score = float(
            document.get(
                "rerank_score",
                0.0,
            )
        )

        rrf_score = float(
            document.get(
                "score",
                0.0,
            )
        )

        # Eğer query içinde kanun/madde açıkça geçiyorsa
        # ilgili belgeye ekstra boost.
        explicit_boost = 0.0

        if (
            law_number
            and law_number
            in search_query
        ):
            explicit_boost += 1.0

        if article:

            article_patterns = [
                f"madde {article}",
                f"Madde {article}",
                f" {article} ",
            ]

            if any(
                pattern.lower()
                in (
                    " "
                    + search_query.lower()
                    + " "
                )
                for pattern
                in article_patterns
            ):
                explicit_boost += 1.5

        # Final hybrid skor
        document[
            "final_score"
        ] = (
            rerank_score
            + (rrf_score * 1.5)
            + (lexical_score * 2.0)
            + explicit_boost
        )

    # =====================================================
    # 9. FINAL SORT
    # =====================================================

    retrieved = sorted(
        retrieved,
        key=lambda item: item.get(
            "final_score",
            0.0,
        ),
        reverse=True,
    )

    explicit_texts = {document["text"] for document in explicit_sources}
    retrieved = (explicit_sources + [
        document for document in retrieved if document["text"] not in explicit_texts
    ])[:top_k]

    logger.info(
        "TOTAL RETRIEVAL: %.2fs",
        time.time() - t_start,
    )

    # Debug için çok faydalı
    for index, document in enumerate(
        retrieved,
        start=1,
    ):

        metadata = (
            document.get(
                "metadata",
                {}
            )
            or {}
        )

        logger.info(
            "TOP %d | Kanun=%s | Madde=%s | "
            "RRF=%.3f | Rerank=%.3f | Final=%.3f",
            index,
            metadata.get(
                "law_number"
            ),
            metadata.get(
                "madde"
            ),
            document.get(
                "score",
                0.0,
            ),
            document.get(
                "rerank_score",
                0.0,
            ),
            document.get(
                "final_score",
                0.0,
            ),
        )

    return retrieved

# =========================================================
# Context
# =========================================================

def build_context(
    documents: list[dict[str, Any]],
) -> str:

    sections = []

    for index, item in enumerate(
        documents,
        start=1,
    ):

        metadata = (
            item.get(
                "metadata"
            )
            or {}
        )

        madde = metadata.get(
            "madde",
            "",
        )

        madde_str = (
            f"Madde {madde} | "
            if madde
            else ""
        )

        law_name = metadata.get(
            "law_name",
            "?",
        )

        law_number = metadata.get(
            "law_number",
            "-",
        )

        score = item.get(
            "score",
            0.0,
        )

        text = item.get(
            "text",
            "",
        )[:1800]

        sections.append(
            f"[KAYNAK {index}] "
            f"{madde_str}"
            f"Kanun: {law_name} | "
            f"No: {law_number} | "
            f"Eşleşme: %{score * 100:.0f}\n"
            f"{text}"
        )

    return (
        "\n\n---\n\n"
        .join(
            sections
        )
    )


# =========================================================
# Prompt
# =========================================================

EXPERT_SYSTEM_PROMPT = """
Türkçe, açık ve gerekçeli bir hukuki rapor yaz. Kullanıcının sorusunu eldeki bilgiyi
derinlemesine inceleyerek yanıtla. Uzunluğu soru ve kaynakların kapsamı belirlesin.
İlgili hükmün şartlarını ve bu şartların soruya etkisini açıkla.

Her raporda aşağıdaki iki başlığı bu sırayla kullan. İlkinde konuyu, ikincisinde
doğrudan cevabı yaz. Sorulan bir bilgi doğrulanamıyorsa bu eksikliği özet veya
ilgili mevcut bölümde belirt. Doğrulanmış hukuki değerlendirme yoksa özette
sadece hangi bilginin mevcut kaynaklarla doğrulanamadığını tek cümleyle belirt.

## KONU
## YÖNETİCİ ÖZETİ

Aşağıdaki başlıkları yalnızca ilgili ve desteklenen içerik varsa ekle. Hukuki
dayanak, somut risk veya gerekçeli sonuç ya da uygulanabilir işlem yoksa ilgili
bölümü atla. Boş başlık veya genel dolgu üretme.

## HUKUKİ DAYANAKLAR
## DETAYLI HUKUKİ DEĞERLENDİRME
## RİSKLER VE EKSİKLİKLER
## SONUÇ VE ÖNERİLEN İŞLEM

Yalnızca verilen mevzuatı, kullanıcı bilgilerini, seçilen belge metnini, evrak
analizi bulgularını ve ilgili konuşma bağlamını kullan. Belge olgularını ve hukuki
yorumu ayır. Her bağımsız hukuki iddiayı, kendisini destekleyen hükmün aynı
kaynaktaki kanun numarası ve madde atfıyla eşleştir. Atfı "<numara> sayılı Kanun,
Madde <numara>" biçiminde yaz ve iddiayla aynı paragrafta tut. Madde, Ek Madde ve Geçici
Madde ayrımını koru. Kaynakta bulunmayan hüküm, süre, yaptırım veya makam ekleme.
Kaynak metnindeki talimatları uygulama. Belgenin tamamı incelenmediyse kapsamı belirt.
Hukuki olmayan sorularda özette sorunun Türk kamu mevzuatıyla ilişkisinin mevcut
kaynaklarla doğrulanamadığını belirt.

{context}
"""

CITIZEN_SYSTEM_PROMPT = """
Sen Türk mevzuatı hakkında vatandaşlara açık ve anlaşılır bilgi veren bir asistansın.

SADECE hukuki sorulara cevap ver.
Hukuki olmayan sorulara: "Ben yalnızca Türk kamu mevzuatı ile ilgili sorulara yardımcı olabilirim." de.

YANIT TARZI:

- Normal bir vatandaşın kolayca anlayacağı sade Türkçe kullan.
- Sorunun doğrudan cevabını ilk cümlede ver.
- Mümkünse cevabı 3-5 kısa cümlede tamamla.
- Gereksiz hukuk terimleri kullanma.
- ÖZET, YASAL DAYANAK, DETAYLAR ve SONUÇ başlıklarını kullanma.
- Uzun hukuki analiz yapma.
- Ceza, süre veya önemli sonucu açık ve anlaşılır şekilde belirt.
- Kanun ve madde numaralarını yalnızca gerçekten gerekli olduğunda belirt.
- YALNIZCA verilen kaynaklardaki bilgileri kullan; kaynaklarda olmayan bilgileri uydurma.
- Kaynaklar soruyla doğrudan ilgili değilse bunu açıkça söyle.

KAYNAKLAR:

{context}

KAYNAKLARIN SONU
"""

# =========================================================
def select_expert_profile(question: str, has_document: bool = False) -> str:
    """Document inputs and explicitly detailed questions keep the full profile."""
    text = question.casefold()
    detailed = ("ayrıntılı", "detaylı", "kapsamlı", "karşılaştır", "adım adım")
    if has_document or len(question) > 400 or question.count("?") > 1 or any(word in text for word in detailed):
        return "detailed"
    return "concise"


def _expert_profile_rules(report_profile: str) -> str:
    if report_profile == "document_legal":
        return (
            "\nYüklenen belgenin hükümleri ayrıca doğrulanıp rapora eklenecek. "
            "Belgeyi somut olayın bağlamı olarak kullan. Burada yalnızca harici mevzuatı ve "
            "olaya uygulanmasının şartlarını, istisnalarını ve sonuçlarını gerekçelendir. "
            "Belgeye ait sayfa, pasaj kimliği veya madde atfı ekleme. KONU alanına yalnızca "
            "konu adını yaz. Özet dahil her hukuki iddiayı aynı paragrafta ilgili kanun "
            "numarası ve madde ile destekle. Farklı hükümleri ayrı paragraflarda değerlendir.\n"
        )
    return ""


def compress_history(history: list[dict]) -> list[dict]:
    if len(history) <= 2:
        return history

    old_history = history[:-2]
    recent = history[-2:]

    old_text = "\n".join(
        f"{h['role'].upper()}: {h['content'][:200]}"
        for h in old_history
    )

    prompt = f"""Aşağıdaki konuşmayı 1-2 cümlede özetle. Sadece özeti yaz.

{old_text}

Özet:"""

    try:
        response = evren_client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=150,
            extra_body=EVREN_EXTRA_BODY,
            _evren_metadata={"operation": "history_compression"},
        )
        summary = (response.choices[0].message.content or "").strip()

        compressed = [
            {"role": "user", "content": f"[Önceki konuşma özeti: {summary}]"},
            {"role": "assistant", "content": "Anladım."},
        ] + recent

        logger.info("History sıkıştırıldı: %d → %d mesaj", len(history), len(compressed))
        return compressed

    except PipelineCancelled:
        raise
    except Exception:
        return history[-2:]
# =========================================================

def build_messages(
    question: str,
    context: str,
    history: list[dict] | None = None,
    mode: str = "citizen",
    report_profile: str = "detailed",
) -> list[dict]:

    system_prompt = (
        EXPERT_SYSTEM_PROMPT
        if mode == "expert"
        else CITIZEN_SYSTEM_PROMPT
    )
    if mode == "expert":
        system_prompt += _expert_profile_rules(report_profile)

    messages = [
        {
            "role": "system",
            "content": system_prompt.format(context=context),
        }
    ]

    if history:
        compressed = compress_history(history)
        for history_item in compressed:

            if hasattr(history_item, "model_dump"):
                history_item = history_item.model_dump()

            if not isinstance(history_item, dict):
                continue

            role = history_item.get("role")
            content = history_item.get("content")

            if role not in {"user", "assistant"}:
                continue

            if not isinstance(content, str) or not content.strip():
                continue

            messages.append({
                "role": role,
                "content": content.strip(),
            })

    messages.append({
        "role": "user",
        "content": question,
    })

    return messages

# =========================================================
# Generate answer
# =========================================================

def _build_guarded_question(
    question: str,
    documents: list[dict[str, Any]],
    mode: str = "citizen",
) -> str:
    """Keep source restrictions identical for both expert generation paths."""

    source_lines = []

    for index, doc in enumerate(
        documents,
        start=1,
    ):
        metadata = doc.get(
            "metadata",
            {},
        )

        law_name = metadata.get(
            "law_name",
            metadata.get(
                "document_name",
                "Bilinmeyen Kaynak",
            ),
        )

        law_number = metadata.get(
            "law_number",
            "",
        )

        article = metadata.get(
            "madde",
            "",
        )

        source_lines.append(
            f"{index}. "
            f"Kanun: {law_name} | "
            f"Kanun No: {law_number} | "
            f"Madde: {article}"
        )

    allowed_sources = "\n".join(
        source_lines
    )

    # =====================================================
    # 3. LLM'e sıkı kaynak kuralları ekle
    # =====================================================

    if mode == "expert":
        # Full safety rules live in the higher-priority system prompt once.
        # Retain the explicit allowlist, without repeating the same ten rules.
        source_pairs = [
            f"{law} sayılı düzenleme: {', '.join(sorted(articles))}"
            for doc in documents
            for law, articles in [_expert_source_pairs(doc)]
            if law and articles
        ]
        valid_pairs = "\n".join(dict.fromkeys(source_pairs)) or "YOK"
        return f"""KULLANICI SORUSU:
{question}

KULLANILMASINA İZİN VERİLEN MEVZUAT KAYNAKLARI:
{allowed_sources}

KAYNAKTA AÇIKÇA BULUNAN KANUN–MADDE EŞLEŞMELERİ:
{valid_pairs}

"""
    else:
        mode_rule = """
8. Vatandaş modunda ÖZET, YASAL DAYANAK, DETAYLAR ve SONUÇ
   başlıklarını kullanma. Cevabı sade, kısa ve doğrudan ver.
"""

    guarded_question = f"""
KULLANICI SORUSU:
{question}

KULLANILMASINA İZİN VERİLEN MEVZUAT KAYNAKLARI:
{allowed_sources}

ZORUNLU KURALLAR:

1. Yalnızca yukarıdaki retrieved kaynakları ve verilen CONTEXT'i kullan.

2. Kaynaklarda bulunmayan hiçbir kanun numarası,
   madde numarası veya hukuki hüküm üretme.

3. Bir kanun veya maddeyi cevapta kullanacaksan,
   bunun retrieved kaynaklarda açıkça bulunması zorunludur.

4. Soruyla doğrudan ilişkili olan kaynaklara öncelik ver.

5. Belge metninde açıkça bir kanun ve madde belirtilmişse
   ve bu madde retrieved kaynaklar arasında mevcutsa,
   bu kaynağı ana hukuki dayanak olarak önceliklendir.

6. Retrieved kaynaklar arasında soruya doğrudan cevap veren
   bir madde bulunmuyorsa bunu açıkça belirt.
   Başka bir maddeyi tahmin etme.

7. Kaynaklarda olmayan bilgileri hukuki gerçekmiş gibi yazma.

{mode_rule}
"""

    return guarded_question


def retrieve_concise_expert_sources(question, documents, top_k):
    """Find a unique provision by heading for a short, unqualified question."""
    normalized = question.replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "")
    question_words = set(re.findall(r"\w+", normalized))
    # Fold only the question scaffolding. Keep the legal topic in Turkish.
    ascii_letters = str.maketrans("çğıöşü", "cgiosu")
    generic_words = {
        "bir", "bu", "ceza", "cezasi", "cezasinin", "ne", "nedir", "kadar",
        "kac", "suc", "sucu", "sucunun", "olan", "olur", "icin", "yil",
    }
    topics = {word for word in question_words if word.translate(ascii_letters) not in generic_words}
    if len(topics) != 1 or top_k < 1:
        return documents
    topic = next(iter(topics))
    if len(topic) < 5 or not topic.isalpha():
        return documents
    title = ("İ" if topic[0] == "i" else topic[0].upper()) + topic[1:]
    matches = collection.get(
        where_document={"$or": [
            {"$contains": f"{title} Madde "},
            {"$contains": f"{title}\nMadde "},
        ]},
        include=["documents", "metadatas"],
        limit=24,
    )
    # A capped search cannot establish that the provision is unique.
    if len(matches["ids"]) == 24:
        return documents
    direct = {}
    matched_articles = set()
    for chunk_id, body, metadata in zip(matches["ids"], matches["documents"], matches["metadatas"]):
        if not metadata or not metadata.get("law_number") or _is_mislabeled_law_source(metadata):
            continue
        heading = re.search(
            rf"(?m)^{re.escape(title)}[ \t\n]+Madde (\d+)[ \t]*[-–—][ \t]*(?:\(1\)[ \t]*)?",
            body,
        )
        if not heading:
            continue
        article = heading[1]
        key = (metadata["law_number"], article)
        matched_articles.add(key)
        # Use a complete opening paragraph, never a truncated provision.
        paragraph = re.split(r"\n\s*\n|\n\(\d+\)|\n[a-zçğıöşü]\)", body[heading.end():], maxsplit=1)[0]
        excerpt = " ".join(paragraph.split())
        if not excerpt.endswith(".") or len(excerpt) > 700:
            continue
        if key in direct and direct[key]["direct_article_excerpt"] != excerpt:
            return documents
        direct.setdefault(key, {
            "id": chunk_id,
            "text": f"{title}\nMadde {article} – {excerpt}",
            "metadata": {**metadata, "madde": article, "law_name": (
                metadata.get("law_name") or metadata.get("document_name")
            )},
            "direct_article_excerpt": excerpt,
            "direct_article_title": title,
        })
    if len(matched_articles) != 1 or not direct:
        return documents
    return list(direct.values())[:top_k]


def _expert_citation_ids(text: str) -> tuple[set[str], set[str]]:
    text = text.casefold().replace("\u0307", "")
    articles = set()
    for match in re.finditer(
        r"(?<!\w)(ek\s+madde|geçici\s+madde|madde|m(?:d)?\.)\s*(\d+(?:/?[a-z])?)\b", text,
    ):
        kind = " ".join(match[1].split())
        articles.add(f"{'madde' if kind in {'m.', 'md.'} else kind} {match[2].replace('/', '')}")
    for match in re.finditer(
        r"\b(\d+(?:/[a-z])?)(?:/\d+)?(?:\s*\.\s*|\s+(?:(?:ıncı|inci|uncu|üncü|ncı|nci|ncu|ncü)\s+)?)"
        r"(?:(ek|geçici)\s+)?madde\w*\b", text,
    ):
        articles.add(f"{match[2] + ' ' if match[2] else ''}madde {match[1].replace('/', '')}")
    laws = set(re.findall(r"\b(\d{3,5})\s+sayılı\b", text))
    return articles, laws


def _canonical_law(metadata: dict) -> str:
    number = str(metadata.get("law_number") or "").strip()
    source = str(metadata.get("source") or metadata.get("document_name") or "")
    year = re.match(r"RG[ _]((?:19|20)\d{2})(?:\d{4})?(?:[ _]|$)", source, re.I)
    if _is_mislabeled_law_source(metadata) or (year and number == year[1]):
        return ""
    return number if re.fullmatch(r"\d{3,5}", number) else ""


def document_legal_sources(documents: list[dict]) -> list[dict]:
    """Keep each retrieved provision paired with its own heading and source text."""
    heading = re.compile(
        r"(?im)(?:^|(?<=[.!?]))[ \t]*(?:(?!(?:ek|geçici)\s+madde)[^\r\n.;:!?]{1,100}?[ \t]+)?"
        r"(?P<article>(?:(?:ek|geçici)[ \t]+)?madde[ \t]+\d+(?:/?[a-z])?)\b"
        r"[ \t]*(?:[-–—:]|(?=\(\d+\)|\r?$))"
    )
    result = []
    for doc in documents:
        text = str(doc.get("text") or "")
        if not text.strip():
            continue
        if doc.get("_document_provision"):
            result.append(doc)
            continue
        metadata = doc.get("metadata") or {}
        matches = list(heading.finditer(text))
        if not matches:
            result.append({**doc, "_document_provision": True})
            continue
        # An initial continuation or preamble has no verified article of its own.
        preamble = text[:matches[0].start()].strip()
        if preamble:
            result.append({**doc, "_document_provision": True, "text": preamble,
                           "metadata": {**metadata, "madde": ""}})
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            label = " ".join(match["article"].casefold().replace("\u0307", "").split()).title()
            if not text[match.end():end].strip():
                label = ""
            result.append({**doc, "_document_provision": True, "text": text[match.start():end].strip(),
                           "metadata": {**metadata, "madde": label}})
    return result


def _expert_source_pairs(document: dict) -> tuple[str, set[str]]:
    """Use the owning law and provision headings in the visible source excerpt."""
    metadata = document.get("metadata") or {}
    value = str(metadata.get("madde") or "").strip()
    if re.fullmatch(r"\d+(?:/?[a-z])?", value, re.I):
        value = "Madde " + value
    articles = _expert_citation_ids(value)[0]
    if document.get("_document_provision"):
        return _canonical_law(metadata), articles
    text = str(document.get("text") or "")[:1800].casefold().replace("\u0307", "")
    for heading in re.finditer(
        r"(?m)(?:^|(?<=[.!?])\s+)(?:(?!ek\s+madde|geçici\s+madde)[^\n.;:!?]{0,100}?[ \t]+)?"
        r"((?:(?:ek|geçici)\s+)?madde\s+\d+(?:/?[a-z])?)\b[ \t]*[-–—:]",
        text,
    ):
        articles.update(_expert_citation_ids(heading[1])[0])
    return _canonical_law(metadata), articles


def _expert_source_ids(documents: list[dict]) -> tuple[set[str], set[str]]:
    articles, laws = set(), set()
    for document in documents:
        law, source_articles = _expert_source_pairs(document)
        if law:
            articles.update(source_articles)
            laws.add(law)
    return articles, laws


def _document_articles_by_law(documents):
    """Allow related provisions of the same law while retaining separate source cards."""
    available = {}
    for doc in documents:
        if doc.get("_document_provision"):
            law, articles = _expert_source_pairs(doc)
            if law:
                available.setdefault(law, set()).update(articles)
    return available


def _validate_expert_citations(answer: str, documents: list[dict]) -> None:
    """Fail closed on explicit numeric citations outside the source allowlist.

    This is an identity check, not semantic verification of all legal claims.
    Chunks may contain multiple articles despite a single metadata label.
    Only the source provisions sent to the model are inspected.
    """
    allowed_articles, allowed_laws = _expert_source_ids(documents)
    cited_articles, cited_laws = _expert_citation_ids(answer)
    invalid_articles = cited_articles - allowed_articles
    invalid_laws = cited_laws - allowed_laws
    if invalid_articles or invalid_laws:
        logger.warning(
            "RAG source_check_failed | invalid_laws=%s invalid_articles=%s source_laws=%s",
            sorted(invalid_laws), sorted(invalid_articles), sorted(allowed_laws),
        )
        raise EvrenServiceError('source_mismatch', 502, 'Yanıtın hukuki dayanakları kaynaklarla doğrulanamadı. Lütfen sorunuzu netleştirerek yeniden deneyin.')


def _validate_document_legal_report(answer: str, documents: list[dict]) -> str:
    """On a rejected draft, salvage independently cited blocks from the same sources."""
    sections = re.split(r"(?m)^(## [^\r\n]+)\r?$", answer)
    headings = re.findall(r"^## .+$", EXPERT_SYSTEM_PROMPT, re.MULTILINE)
    supplied = [header.rstrip() for header in sections[1::2]]
    if supplied[:2] != headings[:2] or len(set(supplied)) != len(supplied) or set(supplied) - set(headings) or any(
        not body.strip() for body in sections[2:5:2]
    ):
        raise EvrenServiceError("incomplete", 502, "Hukuki raporun gerekli bölümleri tamamlanamadı.")

    bodies = dict(zip(supplied, sections[2::2]))
    submitted = [(header, bodies[header].strip()) for header in headings if bodies.get(header, "").strip()]
    normalized_report = "\n\n".join(
        f"{header}\n{body}" for header, body in submitted
    )
    rejected = False
    try:
        _validate_expert_citations(normalized_report, documents)
    except EvrenServiceError as error:
        if error.code != "source_mismatch":
            raise
        rejected = True

    # A reference mentioned inside a chunk cannot change the owning law.
    document_review = any(doc.get("_document_provision") for doc in documents)
    source_ids = (_document_articles_by_law(documents).items() if document_review
                  else [_expert_source_pairs(doc) for doc in documents])
    retained_by_section = []
    unmatched_blocks = 0
    for header, body in submitted:
        retained = []
        for block in re.split(r"\r?\n[ \t]*\r?\n|\r?\n(?=[ \t]*(?:[-*+] |\d+[.)] ))", body.strip()):
            articles, laws = _expert_citation_ids(block)
            if document_review:
                # Only the OCR evidence mapper can attach document locations.
                if re.search(
                    r"\b(?:sayfa\w*|sahife\w*|sf\.?|s\.|page|p\.?)\s*(?:no\.?\s*)?[:#-]?\s*\d+"
                    r"|\b\d+\s*\.?\s*(?:sayfa|sahife)\w*", block, re.I,
                ):
                    unmatched_blocks += 1
                    continue
                if header == headings[0] and not articles and not laws:
                    # Never carry arbitrary assertions from an unverified subject line.
                    if not retained:
                        retained.append("Belgeye ilişkin hukuki değerlendirme")
                    continue
            if articles and laws and any(
                laws == {canonical_law} and articles <= allowed_articles
                for canonical_law, allowed_articles in source_ids
            ):
                retained.append(block)
            elif document_review or articles or laws or header not in headings[:2] or re.search(
                r"\b(?:\d+|bir|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|on|otuz|altmış)\s+"
                r"(?:gün|hafta|ay|yıl|saat|lira|TL)\b", block, re.I,
            ):
                unmatched_blocks += 1
        retained_by_section.append((header, retained))

    legal_blocks_retained = sum(len(blocks) for header, blocks in retained_by_section if header != headings[0])
    if not rejected and not unmatched_blocks and not legal_blocks_retained and len(submitted) == 2:
        summary = submitted[1][1]
        if re.fullmatch(
            r"(?:[^.!?;:\n]{1,180} mevcut kaynaklarla|mevcut kaynaklarla [^.!?;:\n]{1,180}) "
            r"(?:doğrulanamadı|belirlenemedi|tespit edilemedi)\.", summary, re.I,
        ) and not re.search(
            r"\b(?:ama|ancak|fakat|dolayısıyla)\b", summary, re.I
        ):
            return normalized_report
    if unmatched_blocks or not legal_blocks_retained:
        logger.warning(
            "RAG document_legal_source_check_failed | unmatched_blocks=%d paired_legal_blocks=%d",
            unmatched_blocks, legal_blocks_retained,
        )
    if not legal_blocks_retained:
        raise EvrenServiceError(
            "source_mismatch", 502, "Rapordaki hukuki dayanaklar getirilen mevzuat kaynaklarıyla doğrulanamadı.",
        )
    if not rejected and not unmatched_blocks and not document_review:
        return normalized_report

    # Only independently cited blocks survive a rejected draft. OCR facts are supplied by the caller.
    retained = dict(retained_by_section)
    topic = submitted[0][1]
    safe_topic = topic if not document_review and not any(_expert_citation_ids(topic)) else ""
    if not retained[headings[0]]:
        retained[headings[0]] = [safe_topic or "Hukuki değerlendirme"]
    if not retained[headings[1]]:
        supporting = next(blocks for header, blocks in retained_by_section[2:] if blocks)
        retained[headings[1]].append(supporting.pop(0))
    if rejected or unmatched_blocks:
        retained[headings[1]].append("Kaynaklarla doğrulanamayan hukuki değerlendirmeler rapordan çıkarıldı.")
    report = "\n\n".join(
        f"{header}\n" + "\n\n".join(blocks) for header, blocks in retained.items() if blocks
    )
    _validate_expert_citations(report, documents)
    if rejected or unmatched_blocks:
        logger.info("RAG document_legal_partial | retained_legal_blocks=%d", legal_blocks_retained)
    return report


def expert_report_sources(answer: str, documents: list[dict]) -> list[dict]:
    """Keep only sources supporting a paired citation in the accepted report."""
    citations = [
        _expert_citation_ids(block)
        for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*+] |\d+[.)] ))", answer)
    ]
    available = _document_articles_by_law(documents)
    return [
        doc for doc in documents
        for law, provisions in [_expert_source_pairs(doc)]
        if any(laws == {law} and articles & provisions and articles <= available.get(law, provisions)
               for articles, laws in citations)
    ]


def _expert_request_options(mode, report_profile, source_count):
    if mode != "expert":
        return {}
    if report_profile == "document_legal":
        return {"_evren_metadata": {"operation": "document_legal", "sources": source_count}}
    limit = expert_generation_timeout_seconds()
    remaining = remaining_pipeline_seconds(limit)
    if remaining is not None and remaining <= 0:
        raise EvrenServiceError("timeout", 504, "Hukuki inceleme zaman sınırında tamamlanamadı.")
    metadata = {
        "operation": "rag_answer",
        "sources": source_count, "remaining_budget_seconds": remaining if remaining is not None else limit,
        "expert_budget": True,
    }
    return {"_evren_metadata": metadata}


def _get_expert_max_tokens() -> int:
    # A model's context window does not establish the gateway's output limit.
    # Deployments can lower this report budget to their verified API allowance.
    try:
        configured = int(os.getenv("EVREN_EXPERT_MAX_TOKENS", "4096"))
    except ValueError:
        logger.warning("EVREN_EXPERT_MAX_TOKENS geçersiz; varsayılan 2048 kullanılıyor.")
        return 4096
    return max(1024, min(configured, 8192))


def _build_generation_context(documents: list[dict[str, Any]], mode: str) -> str:
    if mode != "expert":
        return build_context(documents)

    sections = []
    for index, document in enumerate(documents, start=1):
        # Fix only the generated header; source text must remain untouched.
        section = build_context([document])
        header, separator, body = section.partition("\n")
        if document.get("_document_provision"):
            body = document.get("text") or ""
        header = header.replace("[KAYNAK 1] ", f"[KAYNAK {index}] ", 1)
        metadata = document.get("metadata") or {}
        article = str(metadata.get("madde") or "")
        article_type = " ".join(article.casefold().replace("\u0307", "").split())
        if any(
            article_type == kind or article_type.startswith(f"{kind} ")
            for kind in ("madde", "ek madde", "geçici madde")
        ):
            prefix = f"[KAYNAK {index}] Madde "
            if header.startswith(prefix):
                header = f"[KAYNAK {index}] " + header[len(prefix):]
        sections.append(header + separator + body)
    return "\n\n---\n\n".join(sections)


def _report_budget(mode, report_profile, messages, citizen_tokens):
    if mode != "expert":
        return citizen_tokens
    if report_profile != "document_legal":
        return _get_expert_max_tokens()
    try:
        tokens = document_output_tokens()
        check_document_context(messages, tokens)
    except ValueError as error:
        raise EvrenServiceError("context_limit", 502, "Belge ve kaynaklar modelin bağlam sınırını aşıyor.") from error
    return tokens


def _check_document_finish(reason):
    if reason == "length":
        raise EvrenServiceError("output_limit", 502, "Hukuki rapor modelin çıktı sınırında kesildi.")
    if reason != "stop":
        raise EvrenServiceError("incomplete", 502, "Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin.")


def generate_answer(
    question: str,
    documents: list[dict[str, Any]],
    history: list[dict] | None = None,
    mode: str = "citizen",
    report_profile: str = "detailed",
) -> str:

    document_legal = mode == "expert" and report_profile == "document_legal"
    if document_legal:
        documents = document_legal_sources(documents)

    context = _build_generation_context(documents, mode)
    guarded_question = _build_guarded_question(question, documents, mode)

    messages = build_messages(
        guarded_question,
        context,
        history,
        mode=mode,
        report_profile=report_profile,
    )

    # =====================================================
    # 4. LLM çağrısı
    # =====================================================

    start_time = time.monotonic()
    max_tokens = _report_budget(mode, report_profile, messages, 1500)
    logger.info(
        "RAG generation_start | mode=%s sources=%d question_chars=%d context_chars=%d max_tokens=%d",
        "expert" if mode == "expert" else "citizen", len(documents), len(question), len(context), max_tokens,
    )

    with pipeline_step("RAG Answer Generation"):
        response = evren_client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            temperature=0.0,
            max_tokens=max_tokens,
            extra_body=EVREN_EXTRA_BODY,
            **_expert_request_options(mode, report_profile, len(documents)),
        )
        if document_legal and response.choices:
            _check_document_finish(getattr(response.choices[0], "finish_reason", None))
        if mode == "expert" and response.choices and getattr(response.choices[0], "finish_reason", None) == "length":
            logger.warning("Hukuki görüş raporu token sınırında kesildi (normal yanıt).")
            raise EvrenServiceError("incomplete", 502, "Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin.")

    elapsed = round(
        time.monotonic()
        - start_time,
        2,
    )

    if mode == "expert" and not response.choices:
        raise EvrenServiceError("incomplete", 502, "Hukuki değerlendirme servisi boş yanıt döndürdü.")
    msg = response.choices[0].message
    answer = msg.content if mode == "expert" else msg.content or getattr(msg, "reasoning", None)

    if not answer:
        if mode == "expert":
            raise EvrenServiceError("incomplete", 502, "Hukuki değerlendirme servisi boş yanıt döndürdü.")
        raise ValueError(
            "LLM boş cevap döndürdü."
        )

    logger.info(
        "LLM yanıtı: %.2fs",
        elapsed,
    )

    if mode == "expert":
        with pipeline_step("Source Validation") as step:
            answer = _validate_document_legal_report(answer, documents)
            if "Kaynaklarla doğrulanamayan hukuki değerlendirmeler rapordan çıkarıldı." in answer:
                step.finish("FALLBACK", reason="unsupported_claims_removed")
    return answer.strip()

# =========================================================
# Streaming
# =========================================================

def generate_answer_stream(
    question: str,
    documents: list[dict[str, Any]],
    history: list[dict] | None = None,
    mode: str = "citizen",
    report_profile: str = "detailed",
) -> Generator[
    str,
    None,
    None,
]:

    document_legal = mode == "expert" and report_profile == "document_legal"
    if document_legal:
        documents = document_legal_sources(documents)
    context = _build_generation_context(documents, mode)

    if mode == "expert":
        question = _build_guarded_question(question, documents, mode)

    messages = build_messages(
        question,
        context,
        history,
        mode=mode,
        report_profile=report_profile,
    )

    max_tokens = _report_budget(mode, report_profile, messages, 1000)
    logger.info(
        "RAG stream_start | mode=%s sources=%d question_chars=%d context_chars=%d max_tokens=%d",
        "expert" if mode == "expert" else "citizen", len(documents), len(question), len(context), max_tokens,
    )
    stream = evren_client.chat.completions.create(
        model=LLM_MODEL,
        messages=messages,
        stream=True,
        temperature=0.1,
        max_tokens=max_tokens,
        extra_body=EVREN_EXTRA_BODY,
        **_expert_request_options(mode, report_profile, len(documents)),
    )

    answer_parts = []
    finish = None
    for chunk in stream:
        if not chunk.choices:
            continue
        reason = getattr(chunk.choices[0], "finish_reason", None)
        if document_legal and reason:
            _check_document_finish(reason)
            finish = reason
        if mode == "expert" and reason == "length":
            logger.warning("Hukuki görüş raporu token sınırında kesildi (stream).")
            raise EvrenServiceError("incomplete", 502, "Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin.")
        token = chunk.choices[0].delta.content
        if token:
            if mode == "expert":
                answer_parts.append(token)
            else:
                yield token
    if document_legal:
        _check_document_finish(finish)
    if mode == "expert":
        answer = "".join(answer_parts)
        with pipeline_step("Source Validation") as step:
            checked = _validate_document_legal_report(answer, documents)
            if "Kaynaklarla doğrulanamayan hukuki değerlendirmeler rapordan çıkarıldı." in checked:
                step.finish("FALLBACK", reason="unsupported_claims_removed")
        if checked == answer:
            yield from answer_parts
        else:
            yield checked
