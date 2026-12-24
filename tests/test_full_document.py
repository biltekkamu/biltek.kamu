import unittest
from unittest.mock import Mock, patch

import numpy as np

from agents.ocr.main_pipeline import MultiPageOCRPipeline, OCRPostProcessor
from agents.evrak_analiz.agent import CHUNK_CHARS, EvrakAnalizAgent, page_chunks
from agents.evrak_analiz.schema import EvrakAnalysisResult


class FullDocumentTest(unittest.TestCase):
    def setUp(self):
        self.pipeline = object.__new__(MultiPageOCRPipeline)
        self.pipeline.post_processor = OCRPostProcessor()

    def test_mixed_pdf(self):
        scan = np.zeros((100, 100, 3), dtype=np.uint8)
        self.pipeline._pdf_pages = lambda path: [
            ("Metin", None), ("", scan), ("", 255 - scan), ("Son", None)]
        self.pipeline._run_ocr_on_image = Mock(return_value=[(0, 0, 0, 0, "Tarama")])
        with patch("agents.ocr.main_pipeline.VisionDetector.detect_stamp_and_signature",
                   return_value=(False, False)):
            result = self.pipeline.process_file("test.pdf")
            self.assertEqual(result.document_info.page_count, 4)
            self.assertEqual(result.input.clean_text.split("\f"), ["Metin", "Tarama", "", "Son"])
            self.pipeline._run_ocr_on_image.return_value = []
            with self.assertRaisesRegex(ValueError, "sayfalar: 2"):
                self.pipeline.process_file("test.pdf")

    def test_oversized_page(self):
        text = "test " * 8000
        chunks = list(page_chunks(text))
        self.assertTrue(all(len(body) <= CHUNK_CHARS for _, _, body in chunks))
        self.assertEqual("".join(body for _, _, body in chunks), text)

    def test_all_sections_reach_summary(self):
        documents = ["Page-%03d " % i + "a" * 1900 for i in range(1, 207)]
        model = Mock()
        contexts = []

        def respond(messages):
            contexts.append(messages[-1].content)
            return EvrakAnalysisResult(
                document_type={"label": "test", "confidence": 1},
                topic="Test", purpose="Test", intent="test",
                summary=f"Section {len(contexts)} " + "b" * 450, analysis_confidence=1,
                important_points=[f"Point {len(contexts)}"])

        model.with_structured_output.return_value.invoke.side_effect = respond
        result = EvrakAnalizAgent(model).analyze({"text": "\f".join(documents)})
        notes = result.key_information["page_summaries"]
        self.assertIn("206:", notes[-1])
        self.assertEqual(result.key_information["page_points"],
                         [[f"Point {i + 1}"] for i in range(len(notes))])
        self.assertGreater(len(contexts), len(notes) + 1)
        for page in documents:
            self.assertIn(page, "\n".join(contexts[:len(notes)]))
        for note in notes:
            self.assertIn(note, "\n".join(contexts[len(notes):]))


if __name__ == "__main__":
    unittest.main()
