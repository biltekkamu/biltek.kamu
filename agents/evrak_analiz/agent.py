import time
from typing import Dict, Any, Optional
from langchain_core.messages import SystemMessage, HumanMessage

from .schema import EvrakAnalysisResult, DocumentTypeResult
from .prompt import EVRAK_ANALYSIS_SYSTEM_PROMPT
from .context_builder import ContextBuilder

CHUNK_CHARS = 12000


def page_chunks(text):
    """Pack whole pages where possible, splitting oversized pages without truncation."""
    group = []
    size = 0
    for number, page in enumerate(text.split("\f"), 1):
        while page:
            if group and size + len(page) + 1 > CHUNK_CHARS:
                yield first, last, "\n".join(group)
                group, size = [], 0
            if not group:
                first = number
            last = number
            end = min(len(page), CHUNK_CHARS)
            if end < len(page):
                boundary = page.rfind(" ", end // 2, end)
                if boundary > 0:
                    end = boundary + 1
            group.append(page[:end])
            size += end + 1
            page = page[end:]
    if group:
        yield first, last, "\n".join(group)


class EvrakAnalizAgent:
    def __init__(self, llm_client):
      
        self.llm_structured = llm_client.with_structured_output(EvrakAnalysisResult)

    def analyze(self, ocr_data: Dict[str, Any], classification_result: Optional[Dict[str, Any]] = None) -> EvrakAnalysisResult:
        clean_text = ocr_data.get("text", "").strip()

        if len(clean_text) < 15:
            return EvrakAnalysisResult(
                document_type=DocumentTypeResult(
                    label=classification_result.get("label", "unknown") if classification_result else "unknown",
                    confidence=0.0
                ),
                topic="Okunamayan / Boş Belge",
                purpose="Metin içeriği tespit edilemedi.",
                intent="gecersiz_belge",
                summary="Belge içeriği okunamadı veya metin uzunluğu analiz için yetersiz.",
                entities={},
                key_information={},
                important_points=[],
                missing_information=["Tam Belge Metni"],
                analysis_confidence=0.0
            )

        if len(ocr_data["text"]) <= CHUNK_CHARS:
            response = self._invoke(ocr_data, classification_result)
        else:
            sections = []
            section_points = []
            for start, end, body in page_chunks(ocr_data["text"]):
                span = f"{start}–{end}" if start != end else str(start)
                print(f"[Evrak Analysis] pages={span}", flush=True)
                part = self._invoke(
                    {**ocr_data, "text": body}, classification_result,
                    f"Bu, tek bir belgenin {span}. sayfalarından bir parçadır. "
                    "Sadece bu parçayı özetle. Varsa madde aralıklarını ve ana konuları belirt. "
                    "Parçanın sınırlarını tüm belgenin sınırları olarak yorumlama. "
                    "important_points alanında bu bölümdeki somut kuralları, istisnaları ve "
                    "varsa açıkça belirtilen madde numaralarını ver."
                )
                sections.append(f"Sayfa {span}: {part.topic} — {part.summary}")
                section_points.append(part.important_points)

            notes = sections
            while True:
                groups = []
                for note in notes:
                    if len(note) > CHUNK_CHARS:
                        raise ValueError("Bölüm özeti analiz sınırını aştı.")
                    if not groups or len(groups[-1]) + len(note) + 1 > CHUNK_CHARS:
                        groups.append(note)
                    else:
                        groups[-1] += "\n" + note
                if len(groups) > 1 and len(groups) >= len(notes):
                    raise ValueError("Bölüm özetleri birleştirilemedi.")
                merged = [self._invoke(
                    {**ocr_data, "text": group}, classification_result,
                    "Aşağıdaki sıralı özetler tek belgeye aittir. İlk bölümle sınırlı kalma. "
                    "Tüm bölümlerin ana konularını, varsa son maddeleri ve ekleri kapsayan "
                    "ortak konu, amaç ve genel özet oluştur. important_points alanında "
                    "her ana bölümü ayrı bir maddeyle açıkla. Son bölüme ağırlık verme."
                ) for group in groups]
                if len(merged) == 1:
                    response = merged[0]
                    break
                notes = [f"{item.topic} — {item.summary}" for item in merged]
            response.key_information["page_summaries"] = sections
            response.key_information["page_points"] = section_points

        if classification_result and classification_result.get("confidence", 0) > 0.85:
            response.document_type.label = classification_result.get("label", response.document_type.label)
            response.document_type.confidence = classification_result["confidence"]
        return response

    def _invoke(self, ocr_data, classification_result, instruction=""):
        context = ContextBuilder.build_analysis_context(ocr_data, classification_result)
        if instruction:
            context = context.replace("BELGE TAM METNİ", "BELGE BÖLÜMÜ", 1)

        started = time.monotonic()
        print(f"[Evrak Analysis] request_chars={len(context)}", flush=True)
        response: EvrakAnalysisResult = self.llm_structured.invoke([
            SystemMessage(content=EVRAK_ANALYSIS_SYSTEM_PROMPT + "\n" + instruction),
            HumanMessage(content=context)
        ])

        print(f"[Evrak Analysis] response_seconds={time.monotonic() - started:.2f}", flush=True)
        if not response or not response.summary.strip():
            raise ValueError("Belge analizi için geçerli bir özet alınamadı.")
        return response
