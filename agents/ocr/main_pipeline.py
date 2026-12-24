import os
import sys
from collections.abc import Mapping
from threading import Lock
from pathlib import Path

# Windows / Paddle stability flags
os.environ["FLAGS_use_onednn"] = "0"
os.environ["FLAGS_enable_pir_api"] = "0"

from dotenv import load_dotenv

load_dotenv()

import cv2
import json
import numpy as np
import re

from pydantic import BaseModel
from typing import List, Dict, Any, Optional, Tuple

# =====================================================
# PDF ENGINES (PyMuPDF / pdf2image)
# =====================================================

try:
    import fitz  # PyMuPDF
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False

try:
    from pdf2image import convert_from_path, pdfinfo_from_path
    PDF2IMAGE_AVAILABLE = True
except ImportError:
    PDF2IMAGE_AVAILABLE = False


# =====================================================
# 1. Pydantic Models
# =====================================================

class DocumentInfo(BaseModel):
    document_id: str
    file_name: str
    file_type: str
    page_count: int
    language: str = "tr"


class MetadataInfo(BaseModel):
    sayi: Optional[str] = None
    tarih: Optional[str] = None
    konu: Optional[str] = None
    recipient: Optional[str] = None


class TableItem(BaseModel):
    page_number: int
    headers: List[str]
    rows: List[List[str]]


class VisionInfo(BaseModel):
    has_signature: bool = False
    has_stamp: bool = False


class StandardInput(BaseModel):
    clean_text: str
    metadata: MetadataInfo
    tables: List[TableItem] = []
    vision: VisionInfo


class StandardAgentOutput(BaseModel):
    success: bool = True
    document_info: DocumentInfo
    input: StandardInput


# =====================================================
# 2. Text Normalizer
# =====================================================

class OCRPostProcessor:

    def __init__(self):
        self.glitch_map = {
            "gimenize": "girmenize",
            "ragmen": "rağmen",
            "Türkye": "Türkiye",
            "işlemierine": "işlemlerine",
            "aracge": "aracılığıyla",
            "yapti": "yaptırım",
            "Tã¼rkiye": "Türkiye",
            "tebliÄŸ": "tebliğ",
            "Cüzdani": "Cüzdanı",
            "BAKANLIGI": "BAKANLIĞI",
            "BAŞKANLIGI": "BAŞKANLIĞI",
            "ÍCIN": "İÇİN",
            "GEREKLI": "GEREKLİ",
            "DEČIŞİKLİK": "DEĞİŞİKLİK",
            "DEČİŞÍKLİK": "DEĞİŞİKLİK",
            "YÜRÜRLÜČE": "YÜRÜRLÜĞE",
            "TARİHLERİNi": "TARİHLERİNİ",
            "GETÍREN": "GETİREN",
        }

    def clean_text(self, text: str) -> str:
        for bad, good in self.glitch_map.items():
            text = text.replace(bad, good)

        text = re.sub(r"^(\d+)([A-Za-zĞÜŞİÖÇğüşiöç])", r"\1. \2", text)
        return re.sub(r"\s+", " ", text).strip()


# =====================================================
# 3. Vision Detector
# =====================================================

class VisionDetector:

    @staticmethod
    def detect_stamp_and_signature(images: List[np.ndarray]) -> Tuple[bool, bool]:
        stamp_detected = False
        sig_detected = False

        for img in images:
            if img is None:
                continue

            h, w = img.shape[:2]
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV) if len(img.shape) == 3 else None

            if hsv is not None:
                lower_red1 = np.array([0, 70, 50])
                upper_red1 = np.array([10, 255, 255])
                lower_red2 = np.array([170, 70, 50])
                upper_red2 = np.array([180, 255, 255])

                red_mask = cv2.inRange(hsv, lower_red1, upper_red1) | cv2.inRange(hsv, lower_red2, upper_red2)
                if cv2.countNonZero(red_mask) > 1500:
                    stamp_detected = True

                lower_blue = np.array([90, 50, 50])
                upper_blue = np.array([135, 255, 255])
                blue_mask = cv2.inRange(hsv, lower_blue, upper_blue)

                bottom_blue_mask = blue_mask[int(h * 0.35):h, :]
                if cv2.countNonZero(bottom_blue_mask) > 300:
                    sig_detected = True

            if not sig_detected:
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if len(img.shape) == 3 else img
                bottom_region = gray[int(h * 0.40):int(h * 0.85), :]
                blur = cv2.GaussianBlur(bottom_region, (5, 5), 0)
                thresh = cv2.adaptiveThreshold(
                    blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 11, 2
                )
                contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

                for cnt in contours:
                    area = cv2.contourArea(cnt)
                    if 1200 < area < 15000:
                        x, y, cw, ch = cv2.boundingRect(cnt)
                        if ch == 0:
                            continue
                        ratio = float(cw) / ch
                        if 0.6 < ratio < 3.5:
                            sig_detected = True
                            break

        return stamp_detected, sig_detected


# =====================================================
# 4. Deterministic Table Extractor
# =====================================================

class DeterministicTableExtractor:

    @staticmethod
    def extract(
        boxes: List[Tuple[float, float, float, float, str]],
        img_w: float,
        page_num: int,
    ) -> Tuple[List[TableItem], List[str]]:
        return [], [b[4] for b in boxes]


# =====================================================
# 5. Metadata Parser
# =====================================================

class DocumentRouter:

    @staticmethod
    def parse_metadata(lines: List[str]) -> MetadataInfo:
        full_top_text = "\n".join(lines[:25])
        meta = MetadataInfo()

        num_m = re.search(
            r"(?:SAYI|SAY1|SA|IY|KANUN NO|KANUN NUMARASI)\s*[:\s]*([0-9A-Z\.\-/]+)",
            full_top_text,
            re.IGNORECASE,
        )
        if num_m:
            meta.sayi = num_m.group(1).strip()
        else:
            law_m = re.search(r"(\d{3,5})\s*SAYILI\s*KANUN", full_top_text, re.IGNORECASE)
            if law_m:
                meta.sayi = law_m.group(1)

        date_m = re.search(r"\b(\d{2}[\./]\d{2}[\./]\d{4})\b", full_top_text)
        if date_m:
            meta.tarih = date_m.group(1)

        for idx, line in enumerate(lines[:12]):
            line_clean = line.strip()
            if re.match(r"^(?:KONU|ONU|NU)\s*[:\s]", line_clean, re.IGNORECASE):
                subject = re.sub(r"^(?:KONU|ONU|NU)\s*[:\s]*", "", line_clean, flags=re.IGNORECASE).strip()
                if idx + 1 < len(lines):
                    next_l = lines[idx + 1].strip()
                    if "hk." in next_l.lower() or (not next_l.isupper() and len(next_l) > 3 and "DAĞITIM" not in next_l):
                        subject += " " + next_l
                meta.konu = subject
                break

        for line in lines[:15]:
            l_up = line.upper().strip()
            if any(k in l_up for k in ["DAĞITIM YERLERİNE", "DAGITIMYERLERINE", "BAŞKANLIĞINA", "MÜDÜRLÜĞÜNE", "VALİLİĞİNE", "KAYMAKAMLIĞINA"]):
                meta.recipient = line.strip()
                break

        return meta


# =====================================================
# 6. Main Pipeline
# =====================================================

class MultiPageOCRPipeline:

    def __init__(self, lang: str = "tr"):
        from paddleocr import PaddleOCR
        try:
            self.ocr_engine = PaddleOCR(
                use_angle_cls=False,
                lang=lang,
                enable_mkldnn=False,
                det_limit_side_len=960,  # تقليل الحجم لتسريع المعالجة على CPU
            )
        except Exception:
            self.ocr_engine = PaddleOCR(
                lang=lang,
                enable_mkldnn=False,
            )

        self._engine_lock = Lock()
        self.post_processor = OCRPostProcessor()

    def _pdf_pages(self, path):
        # Render only one page at a time, even for large scans.
        if PYMUPDF_AVAILABLE:
            try:
                doc = fitz.open(str(path))
            except Exception:
                if not PDF2IMAGE_AVAILABLE:
                    raise
            else:
                with doc:
                    for page in doc:
                        try:
                            text = page.get_text().strip()
                        except Exception:
                            text = ""
                        if text and not (len(text) < 50 and page.get_images()):
                            yield text, None
                            continue
                        pix = page.get_pixmap(dpi=150, colorspace=fitz.csRGB, alpha=False)
                        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)
                        yield text, cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                return

        if not PDF2IMAGE_AVAILABLE:
            raise RuntimeError("PDF okuyucu bulunamadı.")
        poppler = os.getenv("POPPLER_PATH") or None
        count = pdfinfo_from_path(str(path), poppler_path=poppler)["Pages"]
        for number in range(1, count + 1):
            images = convert_from_path(str(path), dpi=150, first_page=number,
                                       last_page=number, poppler_path=poppler)
            if len(images) != 1:
                raise ValueError(f"PDF sayfası açılamadı: {number}")
            yield "", cv2.cvtColor(np.asarray(images[0].convert("RGB")), cv2.COLOR_RGB2BGR)

    def _run_ocr_on_image(self, image_np: np.ndarray) -> List[Tuple[float, float, float, float, str]]:
        if image_np is None:
            return []

        try:
            with self._engine_lock:
                predict = getattr(self.ocr_engine, "predict", None) or self.ocr_engine.ocr
                results = predict(image_np)
        except Exception as e:
            print(f"[OCR Error in Engine]: {e}")
            return []

        raw_boxes = []
        if not results:
            return []
        page = results if isinstance(results, Mapping) else results[0]
        if isinstance(page, Mapping):
            # PaddleOCR 3 returns aligned text and geometry arrays.
            data = page.get("res", page)
            if not isinstance(data, Mapping):
                return []
            boxes = data.get("rec_boxes")
            if boxes is None or not len(boxes):
                boxes = data.get("rec_polys")
            texts = data.get("rec_texts")
            if texts is None or boxes is None:
                return []
            rows = zip(boxes, texts)
        elif isinstance(page, (list, tuple)):
            # PaddleOCR 2 returns [polygon, (text, confidence)] per line.
            rows = ((line[0], line[1][0]) for line in page
                    if isinstance(line, (list, tuple)) and len(line) >= 2
                    and isinstance(line[1], (list, tuple)) and line[1])
        else:
            return []

        for box, text in rows:
            if not isinstance(text, str) or not text.strip():
                continue
            try:
                points = np.asarray(box, dtype=float)
            except (TypeError, ValueError):
                continue
            if points.shape == (4,):
                points = points.reshape(2, 2)
            if points.ndim != 2 or points.shape[1] != 2 or len(points) < 2 or not np.isfinite(points).all():
                continue
            xmin, ymin = points.min(axis=0)
            xmax, ymax = points.max(axis=0)
            cleaned = self.post_processor.clean_text(text)
            if cleaned:
                raw_boxes.append((ymin, xmin, ymax, xmax, cleaned))

        raw_boxes.sort(key=lambda x: x[0])
        return raw_boxes

    def process_file(
        self,
        file_path: str,
        doc_id: str = "doc_01",
        lang: str = "tr",
    ) -> StandardAgentOutput:
        path = Path(file_path)
        ext = path.suffix.lower()

        pages = self._pdf_pages(path) if ext == ".pdf" else [("", cv2.imread(file_path))]
        texts = []
        stamp = signature = False
        unreadable = []
        for number, (text, image) in enumerate(pages, 1):
            if image is not None and np.min(image) < 248:
                boxes = self._run_ocr_on_image(image)
                scanned = "\n".join(box[4] for box in boxes).strip()
                if not scanned:
                    unreadable.append(number)
                elif text and text not in scanned:
                    text += "\n" + scanned
                else:
                    text = scanned
                has_stamp, has_signature = VisionDetector.detect_stamp_and_signature([image])
                stamp |= has_stamp
                signature |= has_signature
            texts.append(text.strip())

        if unreadable:
            raise ValueError("Analiz tamamlanamadı. Okunamayan sayfalar: " +
                             ", ".join(map(str, unreadable)))
        if not any(texts):
            raise ValueError("Belge metni okunamadı.")
        metadata = DocumentRouter.parse_metadata(
            [line.strip() for page in texts for line in page.splitlines() if line.strip()]
        )
        return StandardAgentOutput(
            success=True,
            document_info=DocumentInfo(
                document_id=doc_id, file_name=path.name, file_type=ext.lstrip("."),
                page_count=len(texts), language=lang,
            ),
            input=StandardInput(
                clean_text="\f".join(self.post_processor.clean_text(t) for t in texts)
                           if ext == ".pdf" else texts[0],
                metadata=metadata,
                tables=[],
                vision=VisionInfo(has_signature=signature, has_stamp=stamp),
            ),
        )
