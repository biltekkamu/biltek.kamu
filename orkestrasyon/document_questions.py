"""Map document text to citable passages in physical page order."""

from contextlib import nullcontext
from dataclasses import dataclass, replace
import re
import logging
from typing import Literal
from unicodedata import normalize


DocumentQuestion = Literal["identity", "purpose", "scope", "article", "instructions", "summary", "legal"]

_TURKISH_LETTERS = str.maketrans("çğıöşü", "cgiosu")
_LEGAL_QUESTION = re.compile(
    r"\b(?:hukuka\w*|hukuki\s+(?:dayana\w*|sonuc\w*|risk\w*|gecerli\w*|degerlendir\w*|etki\w*|olarak)|"
    r"mevzuat\w*|yasal\s+dayana\w*|dayanak\w*|dayanag\w*|haklar\w*|"
    r"yukumluluk\w*|yetkili\s+mercii?|itiraz\s+(?:edebilir\w*|yapabilir\w*|sure\w*)|"
    r"iptal\s+(?:edebilir\w*|dava\w*)|dava\s+ac\w*)\b"
)
_PURPOSE = re.compile(
    r"\b(?:amac\w*|maksad\w*|hedef\w*|talep\s+ed\w*|"
    r"arz\s+eder\w*|rica\s+eder\w*)\b"
)
_SECTION = re.compile(
    r"^(?:\d+[.)]\s*)?(?:amac(?:\s+ve\s+kapsam)?|kapsam|baslik|konu|gerekce|talep|"
    r"ozet|dayanak|sonuc|karar|degerlendirme)\s*(?::|$)"
)
_CHAPTER = re.compile(
    r"^(?:(?:birinci|ikinci|ucuncu|dorduncu|besinci|altinci|yedinci|sekizinci|"
    r"dokuzuncu|onuncu|\d+[.)]?)\s+(?:bap|fasil|bolum|kisim)|"
    r"(?:bap|fasil|bolum|kisim)\s+[\divxlcdm]+)\b"
)
_ARTICLE_KIND = r"(?:(?:ek|gecici|mukerrer)\s+)?madde"
_ARTICLE_NUMBER = r"\d{1,4}(?:\s*/\s*[a-z\d]+|[a-z])?"
_ARTICLE_SEPARATOR = r"(?:\s*[-–—:]\s*|\s+)"
_ARTICLE = re.compile(
    rf"^({_ARTICLE_KIND}){_ARTICLE_SEPARATOR}({_ARTICLE_NUMBER})"
    r"(?=\s*[-–—:.()]|\s*$)"
)
_ATTACHMENT = re.compile(r"^(?:ek(?:ler)?(?:\s*[-–:]\s*|\s+)\d+|ekler|imzalar|kaynakca|dipnotlar)\b")
_ARTICLE_TERMS = {
    "birinci": "1", "ilk": "1", "ikinci": "2", "ucuncu": "3", "dorduncu": "4",
    "besinci": "5", "altinci": "6", "yedinci": "7", "sekizinci": "8",
    "dokuzuncu": "9", "onuncu": "10",
}
_ARTICLE_QUERY = re.compile(
    rf"\b(?:(?P<forward>{_ARTICLE_KIND}){_ARTICLE_SEPARATOR}(?P<number>{_ARTICLE_NUMBER})\b|"
    rf"(?P<ordinal>{_ARTICLE_NUMBER}|{'|'.join(_ARTICLE_TERMS)})(?:\.|[\s'’]+(?:inci|nci|uncu|ncu))?\s+"
    rf"(?P<reverse>{_ARTICLE_KIND})\w*)\b"
)
_LEGAL_TITLE = re.compile(r"\b(?:kanun\w*|yonetmelik\w*|yonetmelig\w*|teblig(?:i|in)?\b|kararname\w*)")
_LEGAL_TEXT = re.compile(r"\b(?:\d{3,5}\s+sayili|kanun\w*|mevzuat\w*|madde\s+\d+|itiraz\w*|dayanak\w*)\b")
_QUESTION_WORDS = {
    "belge", "belgenin", "belgeye", "belgeyi", "hukuki", "nedir", "neden", "nasil", "ozetle",
    "anlatiyor", "belgedeki", "hakkinda", "amac", "amaci", "gosteriyor", "hangi",
    "kapsiyor", "kapsami", "madde", "maddesi", "detayli", "acikla", "yapilmalidir",
}
_SCOPE_PARTIAL = "Belgenin tamamı incelenmedi. Tespitler incelemeye seçilen belge bölümlerine dayanır."
_SCOPE_COMPLETE = "Değerlendirme OCR ile okunabilen metne dayanır."


def _fold(text: str) -> str:
    return normalize("NFC", text).replace("İ", "i").lower().translate(_TURKISH_LETTERS)


def classify_document_question(question: str) -> DocumentQuestion:
    """Identify plain document questions and preserve legal review for uncertain requests."""
    text = _fold(question)
    if not text.strip():
        return "summary"
    if _LEGAL_QUESTION.search(text):
        return "legal"
    if _ARTICLE_QUERY.search(text):
        return "article"
    if re.search(r"\b(?:amac\w*|maksad\w*|neden\s+hazirlan\w*|ne\s+icin)\b", text):
        return "purpose"
    if re.search(r"\b(?:kaps[ai]\w*|hangi\s+konular\w*)\b", text):
        return "scope"
    if re.search(r"\b(?:hangi\s+islemler\w*|neler\s+yapil\w*)\b", text):
        return "instructions"
    if re.search(r"\b(?:analiz\w*|incele\w*|degerlendir\w*|ozet\w*|anlat\w*|neyi\s+icer\w*|icerigi|ne\s+yaziyor|acikla\w*)\b", text):
        return "summary"
    if re.search(r"\b(?:belge|evrak|dosya|metin|pdf)\w*\s+(?:nedir|ne\s+tur|hangi\s+tur)\b", text):
        return "identity"
    if re.search(
        r"\b(?:belge|evrak|dosya|metin|pdf)\w*\s+(?:konusu\b|ne\s+hakkinda\b|ne\s+var\b|ne\s+diyor\b)", text,
    ):
        return "summary"
    return "legal"


@dataclass(frozen=True)
class DocumentExcerpt:
    text: str
    page: int | None = None
    article: str | None = None
    section: str | None = None
    source_id: str | None = None
    related: tuple["DocumentExcerpt", ...] = ()

    @property
    def label(self) -> str:
        parts = [f"Sayfa {self.page}"] if self.page is not None else []
        if self.article:
            parts.append(self.article)
        primary = ", ".join(parts) or "OCR alıntısı"
        return " · ".join(dict.fromkeys([primary, *(item.label for item in self.related)]))


@dataclass(frozen=True)
class DocumentEvidence:
    excerpts: tuple[DocumentExcerpt, ...]
    complete: bool
    title: str | None
    document_number: str | None = None
    document_date: str | None = None
    requested_articles: tuple[str, ...] = ()
    requested_pages: tuple[int, ...] = ()
    include_identity: bool = True
    intent: DocumentQuestion = "summary"
    coverage_issue: str | None = None

    @property
    def is_legislation(self) -> bool:
        return bool(self.title and _LEGAL_TITLE.search(_fold(self.title)))

    @property
    def identity_line(self) -> str:
        return " · ".join(value for value in (
            self.title,
            f"No. {self.document_number}" if self.document_number else None,
            f"Tarih {self.document_date}" if self.document_date else None,
        ) if value)

    @property
    def context(self) -> str:
        if not self.excerpts:
            return ""
        scope = self.coverage_issue or (_SCOPE_COMPLETE if self.complete else _SCOPE_PARTIAL)
        passages = [f"[{excerpt.source_id} | {excerpt.label}]\n{excerpt.text}" for excerpt in self.excerpts]
        header = self.identity_line
        if header and self.include_identity:
            passages.insert(0, f"Belge kimliği: {header}")
        return "\n\n".join([scope, *passages])

    @property
    def sources(self) -> list[dict]:
        return [
            {
                "source_type": "document",
                "title": self.title or "Yüklenen belge",
                "article": excerpt.label,
                "content": excerpt.text,
                "page": excerpt.page,
                "document_article": excerpt.article,
                "source_id": excerpt.source_id,
            }
            for excerpt in self.excerpts
        ]


def _pages(raw_text: str, page_count: int | None) -> list[tuple[int | None, str]]:
    if page_count == 1:
        return [(1, raw_text)]
    # Main OCR joins its per-page strings with two newlines. If the count
    # differs, keep the OCR without assigning unverified page numbers.
    pages = raw_text.split("\n\n")
    if page_count and len(pages) == page_count:
        return list(enumerate(pages, start=1))
    return [(None, raw_text)]


def _article_label(kind: str, number: str) -> str:
    names = {
        "madde": "Madde", "ek madde": "Ek Madde", "gecici madde": "Geçici Madde",
        "mukerrer madde": "Mükerrer Madde",
    }
    return f"{names[' '.join(kind.split())]} {''.join(number.split()).upper()}"


def _requested_articles(folded_question: str) -> tuple[str, ...]:
    labels = []
    for match in _ARTICLE_QUERY.finditer(folded_question):
        if match["forward"]:
            label = _article_label(match["forward"], match["number"])
        else:
            number = _ARTICLE_TERMS.get(match["ordinal"], match["ordinal"])
            label = _article_label(match["reverse"], number)
        if label not in labels:
            labels.append(label)
    return tuple(labels)


def _excerpt_chunks(
    text: str, page: int | None, chunk_chars: int, *,
    article: str | None, section: str | None,
) -> tuple[list[DocumentExcerpt], str | None, str | None]:
    chunks = []
    current = ""
    for line in text.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        folded = _fold(line)
        heading_article = _ARTICLE.match(folded)
        starts_section = bool(_CHAPTER.match(folded) or _SECTION.match(folded))
        if current and (heading_article or starts_section or len(current) + 1 + len(line) > chunk_chars):
            chunks.append(DocumentExcerpt(current, page, article, section))
            current = ""
        if starts_section:
            section = line[:160]
            article = None
        if heading_article:
            article = _article_label(*heading_article.groups())
        while len(line) > chunk_chars:
            cut = line.rfind(" ", 0, chunk_chars + 1)
            if cut < chunk_chars // 2:
                cut = chunk_chars
            chunks.append(DocumentExcerpt(line[:cut], page, article, section))
            line = line[cut:].lstrip()
        if line:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(DocumentExcerpt(current, page, article, section))
    return chunks, article, section


def _clean_title(title: str) -> str:
    title = re.sub(r"(?:\s*\[\d{1,3}\]|\s*\(\d{1,3}\)|[¹²³⁰⁴⁵⁶⁷⁸⁹]+)+$", "", title)
    # Some PDFs merge the footnote numeral into the last word of a legal title.
    title = re.sub(r"(?<=[A-Za-zÇĞİÖŞÜçğıöşü])\d{1,3}$", "", title) if _LEGAL_TITLE.search(_fold(title)) else title
    return title.strip()


def _head_line(evidence_text: str, metadata: dict | None) -> str | None:
    head = [" ".join(line.split()) for line in evidence_text.splitlines()[:8]]
    for line in head:
        if re.match(r"^baslik\s*:", _fold(line)):
            value = line.split(":", 1)[1].strip()
            if 3 <= len(value) <= 160:
                return _clean_title(value)
    # A distinct header gives identity without deriving a document type from
    # a classifier prediction or using the upload's temporary filename.
    for line in head:
        if not 7 <= len(line) <= 140 or not line.isupper():
            continue
        if re.search(r"\b(?:karar\w*|yazi\w*|tutana[kg]\w*|sozlesme\w*|dilekce\w*|"
                     r"tebligat\w*|rapor\w*|yonetmelik\w*|talimat\w*|kanun\w*)\b", _fold(line)):
            return _clean_title(line)
    for line in head:
        if re.match(r"^konu\s*:", _fold(line)):
            value = line.split(":", 1)[1].strip()
            if 3 <= len(value) <= 160:
                return _clean_title(value)
    subject = " ".join(str((metadata or {}).get("konu") or "").split())
    if 3 <= len(subject) <= 160 and _fold(subject) in _fold(" ".join(head)):
        return _clean_title(subject)
    return None


def _document_record(header: str) -> tuple[str | None, str | None]:
    folded = _fold(header)
    number = re.search(r"(?m)^(?:kanun\s+numarasi|sayi|belge\s+(?:numarasi|no))\s*:?\s*(\d[\w./-]{0,47})\b", folded)
    date = re.search(r"\b(?:kabul\s+tarihi|belge\s+tarihi|\btarih)\s*:?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})\b", folded)
    return (
        number[1] if number else None,
        date[1] if date else None,
    )


def _purpose_score(excerpt: DocumentExcerpt, *, is_legislation: bool) -> int:
    folded = _fold(excerpt.text)
    global_statement = re.search(
        r"\b(?:bu|isbu)\s+(?:kanunun|yonetmeligin|tebligin|talimatin|belgenin|raporun|"
        r"tutanagin|sozlesmenin|duzenlemenin|kararnamenin)\s+(?:temel\s+)?(?:amaci|maksadi)\b",
        folded,
    )
    if global_statement:
        return 45
    explicit_heading = re.search(r"(?m)^\s*(?:\d+[.)]\s*)?amac(?:\s+ve\s+kapsam)?(?:\s*:|\s*$)", folded)
    if is_legislation:
        early = {"Madde 1": 36, "Madde 2": 24, "Madde 3": 16}.get(excerpt.article, 0)
        return early + (8 if explicit_heading and (excerpt.page is None or excerpt.page <= 3) else 0)
    if explicit_heading:
        return 28
    return 3 if _PURPOSE.search(folded) else 0


def _full_page_excerpts(text: str, page: int | None) -> list[DocumentExcerpt]:
    """Identify source boundaries, never guessing the preceding page's article."""
    lines = text.splitlines()
    excerpts = []
    article = section = None
    start = 0

    def emit(end):
        passage = "\n".join(lines[start:end]).strip()
        if passage:
            excerpts.append(DocumentExcerpt(passage, page, article, section))

    for index, line in enumerate(lines):
        folded = _fold(line.strip())
        if not folded:
            continue
        heading = _ARTICLE.match(folded)
        if not heading and index + 1 < len(lines) and re.fullmatch(_ARTICLE_KIND, folded):
            heading = _ARTICLE.match(f"{folded} {_fold(lines[index + 1].strip())}")
        section_start = _CHAPTER.match(folded) or _SECTION.match(folded) or _ATTACHMENT.match(folded)
        if heading or section_start:
            emit(index)
            start = index
            if section_start:
                section = line.strip()
                article = None
            else:
                article = _article_label(*heading.groups())
    emit(len(lines))
    return excerpts


def _full_pages(raw_text, page_count, page_texts):
    if page_texts is None:
        pages = _pages(raw_text, page_count)
    else:
        parts = [page.replace("\r\n", "\n").replace("\r", "\n") for page in page_texts]
        # A stale cache or inconsistent OCR metadata cannot establish page numbers.
        if (page_count is not None and len(parts) != page_count) or "\n\n".join(parts) != raw_text:
            return [(None, raw_text)], "Sayfa sınırları belge metniyle doğrulanamadı."
        pages = list(enumerate(parts, start=1))
    if page_count and len(pages) != page_count:
        return pages, "Sayfa sınırları belge metniyle doğrulanamadı."
    missing = [str(number) for number, text in pages if number is not None and not text.strip()]
    if missing:
        return pages, f"Boş veya okunamayan sayfalar incelemeye dahil edilemedi ({', '.join(missing)})."
    return pages, None


def select_document_evidence(
    raw_text: str,
    question: str,
    *,
    page_count: int | None = None,
    metadata: dict | None = None,
    max_chars: int | None = 6000,
    page_texts: list[str] | None = None,
    stage=None,
) -> DocumentEvidence:
    """Use the entire document in one context when max_chars is None."""
    if max_chars is not None and max_chars < 256:
        raise ValueError("max_chars must be at least 256")
    with stage("Document Passage Preparation") if stage else nullcontext():
        raw_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        coverage_issue = None
        if max_chars is None:
            pages, coverage_issue = _full_pages(raw_text, page_count, page_texts)
            chunks = [excerpt for page, text in pages for excerpt in _full_page_excerpts(text, page)]
        else:
            chunk_chars = min(1050, max_chars - len(_SCOPE_PARTIAL) - 52)
            pages = _pages(raw_text, page_count)
            chunks = []
            article = section = None
            for page, text in pages:
                portions, article, section = _excerpt_chunks(text, page, chunk_chars, article=article, section=section)
                chunks.extend(portions)
        if not chunks:
            return DocumentEvidence((), False, None)
        header = "\n".join(pages[0][1].splitlines()[:18])
        title = _head_line(header, metadata)
        document_number, document_date = _document_record(header)
    with stage("Document Retrieval") if stage else nullcontext():
        return _retrieve_document_evidence(chunks, question, max_chars, title, document_number, document_date,
                                           coverage_issue=coverage_issue)


def _retrieve_document_evidence(
    chunks, question, max_chars, title, document_number, document_date, *, coverage_issue=None,
) -> DocumentEvidence:
    identity = DocumentEvidence((), False, title, document_number, document_date)
    is_legislation = identity.is_legislation
    intent = classify_document_question(question)
    folded_question = _fold(question)
    terms = {word for word in re.findall(r"\b[a-z]{4,}\b", folded_question) if word not in _QUESTION_WORDS}
    requested_articles = _requested_articles(folded_question)
    requested_pages = tuple(dict.fromkeys(
        int(left or right) for left, right in
        re.findall(r"\bsayfa\s+(\d{1,5})\b|\b(\d{1,5})\s*\.?\s*sayfa\b", folded_question)
    ))
    if max_chars is None:
        excerpts = tuple(replace(item, source_id=f"P{index}") for index, item in enumerate(chunks, start=1))
        return replace(identity, excerpts=excerpts, complete=coverage_issue is None, coverage_issue=coverage_issue,
                       requested_articles=requested_articles, requested_pages=requested_pages, intent=intent)
    section_starts = set()
    seen_sections = set()
    for index, excerpt in enumerate(chunks):
        if excerpt.section and excerpt.section not in seen_sections and _CHAPTER.match(_fold(excerpt.section)):
            seen_sections.add(excerpt.section)
            section_starts.add(index)
    representatives = {
        (len(chunks) - 1) * fraction // 4 for fraction in range(1, 5)
    }

    def relevance(index: int) -> tuple[int, int]:
        excerpt = chunks[index]
        folded = _fold(excerpt.text)
        score = sum(3 for word in terms if re.search(rf"\b{word}", folded))
        score += 50 * (excerpt.page in requested_pages)
        score += 70 * (excerpt.article in requested_articles)
        if intent in {"purpose", "summary", "scope", "identity"}:
            purpose = _purpose_score(excerpt, is_legislation=is_legislation)
            score += purpose if intent == "purpose" else min(purpose, 12)
            if index in {1, 2}:
                score += 3
        if intent == "legal":
            score += 3 * bool(_LEGAL_TEXT.search(folded))
            score += 3 * bool(re.search(r"\b\d{3,5}\s+sayili", folded))
            if is_legislation:
                score += {"Madde 1": 20, "Madde 2": 7}.get(excerpt.article, 0)
        if intent in {"summary", "scope"}:
            score += 7 * (index in section_starts)
            score += 9 * (index in representatives)
        if intent == "instructions":
            score += 5 * bool(re.search(r"\b(?:basvur\w*|sunul\w*|teslim\w*|bildir\w*|gerek\w*|"
                                        r"yapil\w*|duzenlen\w*)\b", folded))
        return score, -index

    identity_cost = len(identity.identity_line) + len("Belge kimliği: \n\n")
    include_identity = bool(identity.identity_line and identity_cost <= max_chars // 2)
    chosen = []
    remaining = max_chars - len(_SCOPE_PARTIAL) - (identity_cost if include_identity else 0)
    order = sorted(range(len(chunks)), key=relevance, reverse=True)
    if requested_articles or requested_pages:
        order = [
            index for index in order if (
                index == 0
                or (
                    (not requested_articles or chunks[index].article in requested_articles)
                    and (not requested_pages or chunks[index].page in requested_pages)
                )
            )
        ]
    if max_chars >= 1100 or not (requested_pages or requested_articles):
        order.remove(0)
        order.insert(0, 0)
    for index in order:
        excerpt = chunks[index]
        cost = len(excerpt.label) + len(excerpt.text) + 15
        if cost <= remaining:
            chosen.append(index)
            remaining -= cost
        if remaining < 25:
            break
    if not chosen:
        first = replace(chunks[0], text=chunks[0].text[:max(32, remaining - len(chunks[0].label) - 15)])
        excerpts = (replace(first, source_id="P1"),)
        complete = False
    else:
        excerpts = tuple(replace(chunks[index], source_id=f"P{number}")
                         for number, index in enumerate(sorted(chosen), start=1))
        complete = len(chosen) == len(chunks)
    return DocumentEvidence(excerpts, complete, title, document_number, document_date,
                            requested_articles, requested_pages, include_identity, intent)


def _short_passage(text: str, max_chars: int = 350) -> str:
    line = " ".join(text.split())
    if len(line) <= max_chars:
        return line
    stop = max(line.rfind(mark, 0, max_chars) for mark in (". ", "! ", "? "))
    if stop >= max_chars // 2:
        return line[:stop + 1]
    stop = line.rfind(" ", 0, max_chars - 2)
    return line[:stop if stop > 0 else max_chars - 2] + " …"


def _explicit_purpose(evidence):
    for entry in evidence.excerpts:
        text = _fold(" ".join(entry.text.split()))
        if re.search(r"\b(?:bu|isbu)\s+\w+\s+(?:temel\s+)?(?:amaci|maksadi)\b", text):
            return entry
        if re.match(r"^amac(?:\s+ve\s+kapsam)?\s*[:–-]\s*\S", text):
            return entry
        if entry.section and re.fullmatch(r"amac(?: ve kapsam)?\s*:?", _fold(entry.section.strip())):
            if len(text) > 25:
                return entry
    return None


def _literal(value):
    return " ".join(normalize("NFC", value).replace("\u00ad", "").translate(
        str.maketrans("–—‑’", "---'")).split())


def _purpose_passage(evidence: DocumentEvidence) -> tuple[str, DocumentExcerpt] | None:
    explicit = _explicit_purpose(evidence)
    if explicit:
        return explicit.text, explicit
    is_legislation = evidence.is_legislation
    score = lambda entry: _purpose_score(entry, is_legislation=is_legislation)
    for excerpt in sorted(evidence.excerpts, key=score, reverse=True):
        minimum = 8 if is_legislation else 28
        if score(excerpt) < minimum:
            continue
        lines = excerpt.text.splitlines()
        if is_legislation and excerpt.article == "Madde 1":
            return _short_passage(excerpt.text), excerpt
        for index, line in enumerate(lines):
            if not _PURPOSE.search(_fold(line)):
                continue
            # OCR often wraps one sentence across consecutive lines.
            passage = " ".join(lines[index:index + 3])
            return _short_passage(passage), excerpt
    return None


def _quote(passage: str, excerpt: DocumentExcerpt) -> str:
    return f"“{passage}” ({excerpt.label})"


def _normalized(text: str) -> str:
    return " ".join(_fold(text).split())


_FACT_SECTIONS = frozenset({"answer", "basis", "analysis", "risk", "conclusion"})
_NUMERIC = re.compile(r"\b\d+(?:[.,/:-]\d+)*\b")
_MONTHS = {
    name: number for number, name in enumerate(
        ("ocak", "subat", "mart", "nisan", "mayis", "haziran", "temmuz", "agustos",
         "eylul", "ekim", "kasim", "aralik"), start=1,
    )
}
_DATE = re.compile(
    rf"\b(?P<day>\d{{1,2}})(?:[./-](?P<number>\d{{1,2}})[./-]|"
    rf"\s+(?P<name>{'|'.join(_MONTHS)})\s+)(?P<year>\d{{4}})\b"
)
_AMENDMENT_NOTE = re.compile(
    r"\b(?P<date>\d{1,2}[./-]\d{1,2}[./-]\d{4})\s*[-–—]\s*"
    r"(?P<law>\d{3,5})\s*/\s*(?P<article>\d{1,4})\s*(?:md\.|madde\b)"
)


def _numeric_values(text: str) -> set[str]:
    def normalize_date(match):
        month = int(match["number"]) if match["number"] else _MONTHS[match["name"]]
        return f"{match['year']}/{month}/{int(match['day'])}"

    folded = _fold(text)
    values = set(_NUMERIC.findall(_DATE.sub(normalize_date, folded)))
    for note in _AMENDMENT_NOTE.finditer(folded):
        date = _DATE.fullmatch(note["date"])
        values.update((normalize_date(date), note["law"], f"{note['law']}/{note['article']}"))
    return values


def grounded_document_findings(
    analysis: dict | None, evidence: DocumentEvidence,
) -> dict[str, list[tuple[str, DocumentExcerpt]]]:
    """Accept only findings with a real passage anchor and supported numeric details."""
    if not analysis or analysis.get("analysis_status", "completed") != "completed":
        return {}
    sources = {excerpt.source_id: excerpt for excerpt in evidence.excerpts}
    findings = {}
    seen = set()
    candidates = analysis.get("document_findings")
    if not isinstance(candidates, list):
        return {}
    for finding in candidates:
        if not isinstance(finding, dict):
            continue
        section = finding.get("section")
        source_id = finding.get("source_id")
        source = sources.get(source_id) if isinstance(source_id, str) else None
        text = " ".join(str(finding.get("text") or "").split())
        quote = " ".join(normalize("NFC", str(finding.get("evidence_quote") or "").strip('“”"')).split())
        normalized = _normalized(text)
        if not isinstance(section, str) or section not in _FACT_SECTIONS or not source or len(quote) < 8 or len(text) < 12:
            _review_log.warning("document_claim_review failed=invalid_section_source_or_short_quote")
            continue
        if _literal(quote) not in _literal(source.text) or normalized in seen:
            continue
        anchors = [source]
        quotes = [quote]
        for ref in finding.get("supporting_sources") or []:
            extra = sources.get(ref.get("source_id"))
            fragment = _literal(ref.get("evidence_quote") or "")
            if not extra or len(fragment) < 8 or fragment not in _literal(extra.text):
                break
            anchors.append(extra)
            quotes.append(fragment)
        if len(anchors) != 1 + len(finding.get("supporting_sources") or []):
            continue
        source = replace(source, related=tuple(anchors[1:]))
        inferred = finding.get("inferred", False)
        if section == "answer":
            if evidence.requested_articles and not any(a.article in evidence.requested_articles for a in anchors):
                continue
            if evidence.requested_pages and not any(a.page in evidence.requested_pages for a in anchors):
                continue
            if evidence.intent == "purpose":
                explicit = _explicit_purpose(evidence)
                if explicit and explicit not in anchors:
                    continue
                inferred = not explicit
        # A page or an article number must never double as a deadline or a sum.
        folded = _fold(text)
        if re.search(r"\b(?:sayfa|s\.|sf\.|p)\s*\d+|\b\d+\.?\s*sayfa\w*|\b(?:md|m)\.\s*\d+", folded):
            continue
        if set(_requested_articles(folded)) - {entry.article for entry in anchors}:
            _review_log.warning("document_claim_review failed=article_mismatch")
            continue
        body = _ARTICLE_QUERY.sub("", folded)
        supported = set().union(*(_numeric_values(_ARTICLE_QUERY.sub("", _fold(part))) for part in quotes))
        if _numeric_values(body) - supported:
            _review_log.warning("document_claim_review failed=unsupported_numeric_value")
            continue
        if inferred:
            text = "Metinden çıkarım — " + text.strip('“”"')
        elif _normalized(quote) == normalized:
            text = f"“{quote}”"
        seen.add(normalized)
        findings.setdefault(section, []).append((text, source))
    return findings


_review_log = logging.getLogger("biltek-pipeline")


def _anchored_candidates(items, evidence):
    candidates, rejected = [], []
    seen = set()
    sources = {entry.source_id: _literal(entry.text) for entry in evidence.excerpts}
    for index, finding in enumerate(items, 1):
        if not isinstance(finding, dict):
            continue
        quote = _literal(str(finding.get("evidence_quote") or "").strip('“”"'))
        if quote and quote not in sources.get(finding.get("source_id"), ""):
            matches = [key for key, source in sources.items() if quote in source]
            if len(matches) > 1:
                references = _requested_articles(_fold(finding.get("text", ""))) or evidence.requested_articles
                selected = [entry.source_id for entry in evidence.excerpts if entry.source_id in matches
                            and entry.article in references]
                if len(selected) == 1:
                    matches = selected
            if len(matches) != 1:
                _review_log.warning("document_claim_review rejected=%d reason=%s", index,
                                    "quote_ambiguous" if matches else "quote_missing")
                rejected.append(finding)
                continue
            finding = {**finding, "source_id": matches[0]}
        # If a short quote omits a number, widen only to the same sentence.
        # The semantic check must still confirm its role and unit.
        owner = sources.get(finding.get("source_id"), "")
        numbers = _numeric_values(_ARTICLE_QUERY.sub("", _fold(finding.get("text", ""))))
        if numbers and quote and numbers - _numeric_values(_fold(quote)):
            sentences = [s for s in re.split(r"(?<=[.!?])\s+", owner) if quote in s]
            if len(sentences) == 1 and numbers <= _numeric_values(_ARTICLE_QUERY.sub("", _fold(sentences[0]))):
                finding = {**finding, "evidence_quote": sentences[0]}
        extras = []
        for ref in finding.get("supporting_sources") or []:
            fragment = _literal(ref.get("evidence_quote") or "")
            if fragment and fragment not in sources.get(ref.get("source_id"), ""):
                matches = [key for key, source in sources.items() if fragment in source]
                if len(matches) == 1:
                    ref = {**ref, "source_id": matches[0]}
            extras.append(ref)
        finding = {**finding, "supporting_sources": extras}
        key = _normalized(finding.get("text") or "")
        if key in seen:
            continue
        if grounded_document_findings({"document_findings": [finding]}, evidence):
            candidates.append(finding)
            seen.add(key)
        else:
            rejected.append(finding)
            _review_log.warning("document_claim_review rejected=%d reason=source_or_claim_check", index)
    return candidates, rejected


def _review_candidates(validator, question, evidence, candidates, *, previously_verified=0):
    if not candidates:
        return [], [], "no_anchors"
    check = validator.review_document_findings(question, evidence.context, candidates)
    if check is None:
        _review_log.warning("document_claim_review failed=no_valid_response candidates=%d", len(candidates))
        return [], candidates, "unavailable"
    ids = set(range(1, len(candidates) + 1))
    accepted = set(check.accepted)
    rejected = set(getattr(check, "rejected", []))
    invalid = (accepted | rejected) - ids
    conflicts = accepted & rejected
    missing = ids - accepted - rejected
    # Missing IDs cannot approve new claims or silently revoke prior approvals.
    accepted = ((accepted & ids) | set(range(1, previously_verified + 1))) - rejected
    _review_log.info(
        "document_claim_review candidates=%d accepted=%s rejected=%s invalid_ids=%s conflicting_ids=%s "
        "unclassified_ids=%s material_omissions=%s",
        len(ids), sorted(accepted), sorted(rejected), sorted(invalid), sorted(conflicts),
        sorted(missing), check.material_omissions,
    )
    kept = [item for i, item in enumerate(candidates, 1) if i in accepted]
    removed = [item for i, item in enumerate(candidates, 1) if i not in accepted]
    status = "incomplete" if check.material_omissions else "verified"
    return kept, removed, status


def _coverage_gaps(items, evidence):
    facts = grounded_document_findings({"document_findings": items}, evidence)
    gaps = []
    if not facts.get("answer"):
        gaps.append("answer alanında soruyu doğrudan yanıtla.")
    if evidence.intent in {"summary", "scope", "legal"} and not facts.get("analysis"):
        gaps.append("analysis alanında hükümlerin etkisini gerekçelendir.")
    anchors = [a for rows in facts.values() for _, source in rows for a in (source, *source.related)]
    gaps.extend(f"{article} hükmünü açıkla." for article in evidence.requested_articles
                if not any(a.article == article for a in anchors))
    gaps.extend(f"Sayfa {page} içeriğini ele al." for page in evidence.requested_pages
                if not any(a.page == page for a in anchors))
    return gaps


def verify_document_analysis(analysis, evidence, question, validator):
    """Keep verified claims while repairing only uncovered requirements."""
    if analysis.get("analysis_status") != "completed":
        return analysis
    candidates, rejected = _anchored_candidates(analysis.get("document_findings") or [], evidence)
    kept, removed, status = _review_candidates(validator, question, evidence, candidates)
    if status == "unavailable":
        # A transport/parser failure does not invalidate the draft. Retry only verification.
        kept, removed, status = _review_candidates(validator, question, evidence, candidates)
    rejected.extend(removed)
    for attempt in range(2):
        gaps = _coverage_gaps(kept, evidence)
        if status == "unavailable" or not (gaps or status == "incomplete" or (rejected and not attempt)):
            break
        if status == "incomplete":
            gaps.append("Sorunun yanıtında eksik kalan zorunlu hususu tamamla.")
        if evidence.intent == "purpose":
            explicit = _explicit_purpose(evidence)
            gaps.append(f"Amaç hükmünü doğrudan {explicit.source_id} kaynağından açıkla." if explicit else
                        "Genel amacı ilgili hükümleri birlikte okuyarak çıkar. Ek alıntıları supporting_sources içine yaz.")
        _review_log.info("document_claim_repair attempt=%d missing=%d", attempt + 1, len(gaps))
        target = question + "\nEksik bulgular için denetim notu: " + " ".join(gaps)
        repairs = validator.repair_document_findings(target, evidence.context, kept, rejected)
        replacements, rejected = _anchored_candidates(repairs, evidence)
        existing = {_normalized(item["text"]) for item in kept}
        replacements = [item for item in replacements if _normalized(item["text"]) not in existing]
        _review_log.info("document_claim_repair preserved=%d proposed=%d anchored=%d",
                         len(kept), len(repairs), len(replacements))
        if replacements:
            # Include prior findings for coverage, and require explicit approval for every new claim.
            approved, discarded, second = _review_candidates(
                validator, question, evidence, kept + replacements, previously_verified=len(kept),
            )
            if second != "unavailable":
                kept = approved
                rejected.extend(discarded)
                status = second
    # The original draft stays private in the document session.
    result = {
        **analysis, "document_findings": kept, "claim_review": status,
        "summary": " ".join(item["text"] for item in kept if item["section"] == "answer"),
        "topic": evidence.identity_line or "Yüklenen belge",
        "purpose": " ".join(item["text"] for item in kept if item["section"] == "answer")
                   if evidence.intent == "purpose" else "",
    }
    if status == "verified" and not has_grounded_document_analysis(result, evidence):
        _review_log.warning("document_claim_review failed=required_coverage intent=%s requested_articles=%d requested_pages=%d",
                            evidence.intent, len(evidence.requested_articles), len(evidence.requested_pages))
        result["claim_review"] = "missing_required_findings"
    _review_log.info("document_claim_review final=%s verified=%d sections=%s",
                     result["claim_review"], len(kept), sorted({item["section"] for item in kept}))
    return result


def merge_document_report(legal_report, analysis, evidence):
    """Combine independently checked document and legislation paragraphs under shared headings."""
    headings = {
        "YÖNETİCİ ÖZETİ": "answer", "HUKUKİ DAYANAKLAR": "basis",
        "DETAYLI HUKUKİ DEĞERLENDİRME": "analysis", "RİSKLER VE EKSİKLİKLER": "risk",
        "SONUÇ VE ÖNERİLEN İŞLEM": "conclusion",
    }
    sections = re.split(r"(?m)^## ([^\r\n]+)\r?$", legal_report)
    bodies = {heading.strip(): body.strip() for heading, body in zip(sections[1::2], sections[2::2])}
    facts = grounded_document_findings(analysis, evidence)
    report = []
    for heading in ("KONU", *headings):
        body = bodies.get(heading, "")
        if heading == "KONU" and evidence.identity_line:
            body = evidence.identity_line
        items = facts.get(headings.get(heading), [])
        if items:
            paragraphs = "\n\n".join(f"{text} ({source.label})" for text, source in items)
            body = f"**Belge hükümleri ve bulguları**\n\n{paragraphs}" + (
                f"\n\n**Mevzuat incelemesi**\n\n{body}" if body else ""
            )
        if body:
            report.append(f"## {heading}\n{body}")
    return "\n\n".join(report)


def has_grounded_document_analysis(analysis: dict | None, evidence: DocumentEvidence) -> bool:
    if not analysis or analysis.get("analysis_status", "completed") != "completed":
        return False
    if analysis.get("claim_review") not in (None, "verified"):
        return False
    return not _coverage_gaps(analysis.get("document_findings") or [], evidence)


def has_reliable_document_evidence(question: str, evidence: DocumentEvidence) -> bool:
    if not evidence.excerpts:
        return False
    if evidence.requested_articles and not any(
        excerpt.article in evidence.requested_articles for excerpt in evidence.excerpts
    ):
        return False
    if evidence.requested_pages and not any(
        excerpt.page in evidence.requested_pages for excerpt in evidence.excerpts
    ):
        return False
    if classify_document_question(question) == "identity":
        return evidence.title is not None
    return bool(evidence.title or any(len(excerpt.text) > 45 for excerpt in evidence.excerpts))


def build_document_report(
    question: str,
    evidence: DocumentEvidence,
    *,
    legal_issue: str | None = None,
    analysis: dict | None = None,
) -> str:
    """Render grounded semantic findings, or explicitly mark the available evidence as partial."""
    intent = classify_document_question(question)
    if intent == "legal" and not legal_issue:
        legal_issue = "Bu soru için harici mevzuat doğrulaması tamamlanmadı."
    scope = evidence.coverage_issue or (_SCOPE_COMPLETE if evidence.complete else _SCOPE_PARTIAL)
    topic = evidence.identity_line or "Yüklenen belge"
    findings = grounded_document_findings(analysis, evidence)
    complete = evidence.complete and has_grounded_document_analysis(analysis, evidence) and not legal_issue
    issue = legal_issue
    if not issue and not complete:
        status = (analysis or {}).get("analysis_status")
        issue = {
            "timeout": "Belgenin anlamsal incelemesi süre sınırında tamamlanamadı.",
            "context_limit": "Belge ve soru modelin bağlam sınırına sığmadığı için tam analiz yapılamadı.",
            "output_limit": "Modelin çıktı sınırına ulaşıldı. Kesilen analiz rapora alınmadı.",
        }.get(status, "Belge incelemesinin kaynakla doğrulanabilen kısmı aşağıda.")
        if (analysis or {}).get("claim_review") == "incomplete":
            issue = "Soruyu yanıtlamak için gerekli bazı hükümler doğrulanamadı. Aşağıda doğrulanan bulgular yer alıyor."
        if (analysis or {}).get("claim_review") == "unavailable":
            issue = "Bulguların anlamı kaynak metinle doğrulanamadığı için yalnız belge alıntıları gösteriliyor."
    if issue:
        topic += " · Kısmi belge değerlendirmesi"

    def section_text(section: str) -> str:
        return "\n\n".join(f"{text} ({source.label})" for text, source in findings.get(section, ()))

    summary = section_text("answer")
    basis = section_text("basis")
    details = section_text("analysis")
    risks = section_text("risk")
    conclusion = section_text("conclusion")
    purpose_in_summary = False
    if evidence.excerpts:
        first = evidence.excerpts[0]
        requested = next((entry for entry in evidence.excerpts if (
            entry.article in evidence.requested_articles or entry.page in evidence.requested_pages
        )), None)
        purpose = _purpose_passage(evidence) if intent in {"purpose", "summary", "scope"} else None
        provision = requested or (purpose[1] if purpose else None)
        legal_excerpt = next((entry for entry in evidence.excerpts if _LEGAL_TEXT.search(_fold(entry.text))), None)
        used = requested or (purpose[1] if purpose else None) or (legal_excerpt if legal_issue else None) or first
        if not summary:
            if intent == "identity" and evidence.title:
                summary = f"Okunabilen başlık veya konu alanı belgeyi {evidence.title} olarak tanımlıyor."
            elif evidence.requested_articles and not requested:
                summary = f"Sorulan {', '.join(evidence.requested_articles)} seçilen metinde doğrulanamadı."
            elif intent == "purpose" and purpose:
                passage, source = purpose
                summary = _quote(passage, source)
                purpose_in_summary = True
            elif intent == "purpose":
                summary = "İncelenen metinde belgenin genel amacını açıkça ortaya koyan bir ifade doğrulanamadı."
            else:
                summary = _quote(_short_passage(used.text), used)
                purpose_in_summary = True
        if not basis and not legal_issue and provision and provision.article and not purpose_in_summary:
            basis = _quote(_short_passage(provision.text), provision)
        if not findings and not basis and not purpose_in_summary and (intent != "identity" or not evidence.title):
            passage = purpose[0] if purpose and used == purpose[1] else _short_passage(used.text)
            details = _quote(passage, used)
    else:
        summary = "OCR okunabilir metin üretmediği için belge sorusu yanıtlanamadı."
    if issue and evidence.excerpts:
        summary = f"{summary}\n\n{issue}" if purpose_in_summary else f"{issue}\n\n{summary}"
    if evidence.excerpts and not evidence.complete:
        summary += f"\n\n{scope}"
    sections = (
        ("KONU", topic),
        ("YÖNETİCİ ÖZETİ", summary),
        ("HUKUKİ DAYANAKLAR", basis),
        ("DETAYLI HUKUKİ DEĞERLENDİRME", details),
        ("RİSKLER VE EKSİKLİKLER", risks),
        ("SONUÇ VE ÖNERİLEN İŞLEM", conclusion),
    )
    return "\n\n".join(f"## {heading}\n{body}" for heading, body in sections if body.strip())
