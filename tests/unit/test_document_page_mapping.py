"""Physical source mapping independent of model output and question wording."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pymupdf

from orkestrasyon.document_questions import select_document_evidence


def full_evidence(pages, question="Belgeyi açıkla."):
    return select_document_evidence(
        "\n\n".join(pages), question, page_count=len(pages), page_texts=pages, max_chars=None,
    )


class DocumentPageMappingTests(unittest.TestCase):
    def test_full_text_and_source_ids_do_not_depend_on_the_question(self):
        pages = [
            "KAYIT TALİMATI\nMadde 1 – Talimatın amacı kayıt tutmaktır.",
            "Madde 2 – " + ("Yazılı bildirim alınır. " * 710) + "Bildirim koşulu burada sona erer.",
            "Geçici Madde 1 – Devreden kayıtlar için önceki usul uygulanır.",
        ]
        evidence = full_evidence(pages, "Madde 1 ne diyor?")
        self.assertTrue(evidence.complete)
        self.assertEqual(evidence.excerpts, full_evidence(pages, "3. sayfa ne diyor?").excerpts)
        self.assertEqual([entry.source_id for entry in evidence.excerpts], ["P1", "P2", "P3", "P4"])
        self.assertEqual(evidence.excerpts[2].text, pages[1])
        self.assertIn(pages[-1], evidence.context)
        for page, original in enumerate(pages, 1):
            self.assertEqual("\n".join(e.text for e in evidence.excerpts if e.page == page), original)

    def test_page_boundaries_override_paragraph_spacing_and_reset_articles(self):
        pages = [
            "MADDE 6 / A – İlk fıkra.\n\nMadde 3 uyarınca ilgili belge eklenir.",
            "Ek açıklama metni\nGEÇİCİ MADDE\n1 – Eski kayıtlar.\nEK-1\nTarih ve imza",
            "Ek Madde 1 – Usul.\nMükerrer Madde 1 – İkinci koşul.",
        ]
        evidence = full_evidence(pages, "6/A maddesi ne anlatıyor?")
        self.assertEqual(evidence.requested_articles, ("Madde 6/A",))
        self.assertEqual([(e.page, e.article) for e in evidence.excerpts], [
            (1, "Madde 6/A"), (2, None), (2, "Geçici Madde 1"), (2, None),
            (3, "Ek Madde 1"), (3, "Mükerrer Madde 1"),
        ])
        self.assertEqual(evidence.excerpts[0].text, pages[0])

    def test_empty_or_inconsistent_pages_cannot_be_reported_complete(self):
        evidence = full_evidence(["İlk sayfa", "", "Son sayfa"])
        self.assertFalse(evidence.complete)
        self.assertIn("(2)", evidence.coverage_issue)
        self.assertEqual([e.page for e in evidence.excerpts], [1, 3])
        evidence = select_document_evidence(
            "Doğru metin", "", page_count=2, page_texts=["Başka", "bir metin"], max_chars=None,
        )
        self.assertFalse(evidence.complete)
        self.assertIsNone(evidence.excerpts[0].page)
        self.assertIn("Doğru metin", evidence.context)
        self.assertNotIn("Başka", evidence.context)

    def test_native_pdf_and_scanned_page_keep_literal_source_text_for_expert_only(self):
        # No model downloads. Only the scanned page uses the stub recognition engine.
        with patch.dict("sys.modules", {"paddleocr": SimpleNamespace(PaddleOCR=Mock)}):
            from agents.ocr.main_pipeline import MultiPageOCRPipeline
        pipeline = MultiPageOCRPipeline()
        images = [np.zeros((350, 480, 3), dtype=np.uint8) for _ in range(2)]
        pipeline._load_document_images = Mock(return_value=images)
        pipeline.ocr_engine.predict.return_value = [{
            "res": {"rec_texts": ["7A dosya kodu yapti"], "rec_boxes": [[12, 8, 140, 20]]},
        }]
        native = "3A belge kodu ve yapti kelimesi oldugu gibi kalir."
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((48, 70), native)
            pdf.new_page()
            data = pdf.tobytes()
        with patch.object(pymupdf, "open", side_effect=lambda _: pymupdf.Document(stream=data, filetype="pdf")):
            expert = pipeline.process_file("fixture.pdf", expert_document=True).model_dump()["input"]
            citizen = pipeline.process_file("fixture.pdf").model_dump()["input"]
        self.assertEqual(expert["page_texts"], [native, "7A dosya kodu yapti"])
        self.assertEqual(expert["clean_text"], "\n\n".join(expert["page_texts"]))
        self.assertNotIn("page_texts", citizen)
        self.assertIn("7. A dosya kodu yaptırım", citizen["clean_text"])
        self.assertEqual(pipeline.ocr_engine.predict.call_count, 2)
