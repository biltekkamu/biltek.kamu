import json
from pathlib import Path
import unittest

from orkestrasyon.document_questions import (
    build_document_report,
    classify_document_question,
    grounded_document_findings,
    has_grounded_document_analysis,
    has_reliable_document_evidence,
    select_document_evidence,
)


class DocumentQuestionsTests(unittest.TestCase):
    def test_document_and_legal_intents(self):
        cases = {
            "Bu belge nedir?": "identity",
            "Bu belgenin amacı nedir?": "purpose",
            "BU BELGENİN AMACI NEDİR?": "purpose",
            "Bu belgeyi özetle.": "summary",
            "Bu belgeyi detaylı şekilde açıkla.": "summary",
            "": "summary",
            "Bu belge hangi konuları kapsıyor?": "scope",
            "Bu belgenin birinci maddesi ne anlatıyor?": "article",
            "Bu belgeye göre hangi işlemler yapılmalıdır?": "instructions",
            "Bu belge ne anlatıyor?": "summary",
            "Bu hukuki görüş raporunu özetle.": "summary",
            "Bu belge hukuka uygun mu?": "legal",
            "Bu belgeye itiraz edebilir miyim?": "legal",
            "Hukuki dayanağı nedir?": "legal",
            "Haklarım ve yükümlülüklerim nelerdir?": "legal",
            "Belgeyi özetle ve hukuki dayanağını belirt.": "legal",
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                self.assertEqual(classify_document_question(question), expected)

    def test_long_document_preserves_title_and_purpose_from_middle_page(self):
        pages = ["BAKIM TALİMATI\nGiriş bilgileri."] + ["Teknik veri. " * 420] * 21
        pages[13] = "Amaç\nBu talimatın amacı ekipman bakım sıklığını belirlemektir.\n" + pages[13]
        text = "\n\n".join(pages)
        question = "Bu belgenin amacı nedir?"
        evidence = select_document_evidence(text, question, page_count=len(pages))
        report = build_document_report(question, evidence)
        self.assertLessEqual(len(evidence.context), 6000)
        self.assertFalse(evidence.complete)
        self.assertEqual(evidence.title, "BAKIM TALİMATI")
        self.assertIn("ekipman bakım sıklığını belirlemektir", report)
        self.assertIn("Sayfa 14", report)
        self.assertIn("Belgenin tamamı incelenmedi.", report)
        self.assertNotIn("## HUKUKİ DAYANAKLAR", report)
        self.assertNotIn("## RİSKLER VE EKSİKLİKLER", report)
        self.assertNotIn("## SONUÇ VE ÖNERİLEN İŞLEM", report)
        self.assertTrue(all(source["source_type"] == "document" for source in evidence.sources))

    def test_explicit_page_prioritized_in_scoped_questions(self):
        pages = ["Birinci sayfa. " * 300] * 11 + ["Seçilen sayfada 572 birim stok gösteriliyor."]
        text = "\n\n".join(pages)
        evidence = select_document_evidence(text, "12. sayfa ne anlatıyor?", page_count=12, max_chars=1500)
        self.assertIn("572 birim", evidence.context)
        self.assertIn(12, [source["page"] for source in evidence.sources])

    def test_mismatched_page_splits_are_not_labeled(self):
        evidence = select_document_evidence("Başlık\nSatır 1\n\nSatır 2", "Bu belge nedir?", page_count=5)
        self.assertTrue(evidence.complete)
        self.assertTrue(all(source["page"] is None for source in evidence.sources))
        self.assertNotIn("Sayfa", evidence.context)

    def test_document_topic_from_an_actual_ocr_subject_line(self):
        question = "Bu belge nedir?"
        evidence = select_document_evidence(
            "T.C. İSTANBUL VALİLİĞİ\nKonu: Ekipman bakımı\nBakım çizelgesi ektedir.",
            question,
            page_count=1,
            metadata={"konu": "OCR üzerinde bulunmayan konu"},
        )
        self.assertEqual(evidence.title, "Ekipman bakımı")
        self.assertIn("Ekipman bakımı", build_document_report(question, evidence))

    def test_legal_degradation_preserves_document_evidence(self):
        evidence = select_document_evidence(
            "Konu: Başvuru\nMetinde 3005 sayılı Kanun atfı var.", "Belgenin hukuki dayanağı nedir?", page_count=1
        )
        report = build_document_report(
            "Belgenin hukuki dayanağı nedir?", evidence, legal_issue="Mevzuat atfı doğrulanamadı."
        )
        self.assertIn("Mevzuat atfı doğrulanamadı.", report)
        self.assertIn("3005 sayılı Kanun atfı var.", report)
        self.assertIn("Sayfa 1", report)
        self.assertNotIn("mevzuat incelemesi gerekmedi", report)

    def test_unreadable_document_displays_real_failure(self):
        evidence = select_document_evidence("\n   ", "Bu belge nedir?", page_count=1)
        self.assertEqual(evidence.sources, [])
        self.assertIn("OCR okunabilir metin üretmedi", build_document_report("Bu belge nedir?", evidence))

    def test_law_purpose_is_grounded_in_first_operative_clause_not_later_local_purpose(self):
        path = next((Path(__file__).resolve().parents[2] / "agents" / "mevzuat_rag" / "chunks").glob("1593_*.json"))
        corpus = json.loads(path.read_text(encoding="utf-8"))
        preamble = corpus[0]["text"].replace("\n\n", "\n")
        article1 = next(item["text"] for item in corpus if item["madde"] == "1")
        article100 = next(item["text"] for item in corpus if item["madde"] == "100")
        pages = [f"{preamble}\n{article1}"] + ["Bildirim ve ek kayıtlar. " * 300] * 23
        pages[16] = "Mücadele amacı:\nTrahom vakalarının bildirimi hedeflenir.\n" + article100
        text = "\n\n".join(pages)
        self.assertGreater(len(text), 113130)
        question = "Bu belgenin amacı nedir?"
        evidence = select_document_evidence(text, question, page_count=len(pages))
        self.assertEqual(evidence.title, "UMUMİ HIFZISSIHHA KANUNU")
        self.assertEqual(evidence.document_number, "1593")
        self.assertEqual(evidence.document_date, "24/4/1930")
        self.assertIn("Madde 1", [source["document_article"] for source in evidence.sources])
        self.assertEqual(evidence.sources[0]["page"], 1)
        report = build_document_report(question, evidence, analysis={"analysis_status": "timeout"})
        summary = report.split("## YÖNETİCİ ÖZETİ\n", 1)[1].split("\n\n## ", 1)[0]
        self.assertTrue(summary.startswith("“Madde 1"))
        self.assertIn("Memleketin sıhhi şartlarını", summary)
        self.assertIn("(Sayfa 1, Madde 1)", summary)
        self.assertIn("süre sınırında tamamlanamadı", summary)
        self.assertNotIn("dayanak olabilecek metin", summary)
        self.assertEqual(report.count("Memleketin sıhhi şartlarını"), 1)
        self.assertNotIn("trahom", report.lower())
        self.assertIn("Kısmi belge değerlendirmesi", report)
        self.assertLessEqual(len(evidence.context), 6000)

    def test_extended_and_transitional_articles_keep_independent_references(self):
        text = (
            "USUL KANUNU\nMadde 1 – Asıl düzenleme kapsamı belirler.\n\n"
            "Ek Madde 1 – Başvuruların kaydı kurum tarafından tutulur.\n\n"
            "Geçici Madde 1 – Bekleyen dosyalar ilk düzenleme kapsamında sürdürülür."
        )
        q = "Ek madde 1 ne anlatıyor?"
        evidence = select_document_evidence(text, q, page_count=3)
        self.assertEqual(evidence.requested_articles, ("Ek Madde 1",))
        self.assertTrue(has_reliable_document_evidence(q, evidence))
        self.assertIn("Başvuruların kaydı", build_document_report(q, evidence))
        self.assertNotIn("Bekleyen dosyalar", evidence.context)

    def test_semantic_paragraphs_require_exact_passage_anchor_and_numbers(self):
        question = "Bu belge hangi konuları kapsıyor?"
        evidence = select_document_evidence(
            "YAPIM SÖZLEŞMESİ\nMadde 1 – Yüklenici bakım kayıtlarını 20 gün içinde görevlilere teslim eder.",
            question, page_count=1,
        )
        source = next(excerpt for excerpt in evidence.excerpts if excerpt.article == "Madde 1")
        quote = "bakım kayıtlarını 20 gün içinde görevlilere teslim eder"
        generated = [
            {"section": key, "source_id": source.source_id, "text": text, "evidence_quote": quote}
            for key, text in (
                ("answer", "Sözleşme bakım kayıtlarının teslim düzenini kapsar."),
                ("basis", "Madde 1 teslim görevini yükleniciye bağlar."),
                ("analysis", "Bakım kayıtları, görevlilerin incelemesine iletilmesi gereken evraklardır."),
                ("risk", "20 günlük süreye uyulup uyulmadığı teslim kaydıyla kontrol edilebilir."),
                ("conclusion", "Teslim şartının yerine getirildiğinin belirlenmesi için kayıt tarihi önem taşır."),
            )
        ]
        analysis = {"document_findings": generated + [
            {"section": "risk", "source_id": source.source_id, "text": "Yüklenici dosyayı 90 gün sonra teslim eder.", "evidence_quote": quote},
            {"section": "risk", "source_id": "P999", "text": "Esaslar dosyanın yeni sisteme girilmesini gerektirir.", "evidence_quote": quote},
            {"section": "basis", "source_id": source.source_id, "text": "Yüklenici başvurunca bir sıfırlama süresi uygulanır.", "evidence_quote": "kaynakta yer almayan dayanak"},
        ]}
        self.assertTrue(has_grounded_document_analysis(analysis, evidence))
        self.assertEqual(len(grounded_document_findings(analysis, evidence)["risk"]), 1)
        report = build_document_report(question, evidence, analysis=analysis)
        self.assertIn("20 günlük süreye uyulup uyulmadığı", report)
        self.assertIn("Sayfa 1, Madde 1", report)
        self.assertNotIn("90 gün", report)
        self.assertNotIn("Kısmi belge değerlendirmesi", report)
