"""Offline checks that expose report wording changes in the current router.

The neutral-case change is an EXPECTED DETECTION of a known regression,
not a claim that the new routing is correct. No production module is imported:
the real route_unit function is compiled from its AST with a lightweight result
object so these checks need neither Pydantic nor any model, database or network.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROUTER_FILE = PROJECT_ROOT / "agents" / "birim_yonlendirme" / "agent.py"

# EXPERT_SYSTEM_PROMPT headings in the pre-report HEAD, in their original order.
OLD_HEADINGS = ("ÖZET", "YASAL DAYANAK", "DETAYLAR", "SONUÇ")
REPORT_HEADINGS = (
    "KONU",
    "YÖNETİCİ ÖZETİ",
    "HUKUKİ DAYANAKLAR",
    "DETAYLI HUKUKİ DEĞERLENDİRME",
    "RİSKLER VE EKSİKLİKLER",
    "SONUÇ VE ÖNERİLEN İŞLEM",
)
NEUTRAL_BODY = "Başvuru mevcut metin üzerinden incelenmiştir. Mevcut veriler yeterli değildir."


def load_real_router():
    tree = ast.parse(ROUTER_FILE.read_text(encoding="utf-8-sig"))
    route_function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "route_unit"
    )
    isolated_module = ast.Module(body=[route_function], type_ignores=[])
    namespace = {"Any": Any, "BirimYonlendirmeResult": SimpleNamespace}
    exec(compile(isolated_module, str(ROUTER_FILE), "exec"), namespace)
    return namespace["route_unit"]


def analysis_for(topic: str) -> dict:
    return {
        "document_type": {"label": "belge", "confidence": 0.90},
        "topic": topic,
        "purpose": "Başvurunun değerlendirilmesi",
        "intent": "genel_basvuru",
        "summary": "Belge genel bir başvuru içermektedir.",
    }


def old_answer(body: str = NEUTRAL_BODY) -> str:
    return "\n\n".join(f"**{heading}**\n{body}" for heading in OLD_HEADINGS)


def report_answer(body: str = NEUTRAL_BODY) -> str:
    return "# HUKUKİ GÖRÜŞ RAPORU\n\n" + "\n\n".join(
        f"## {heading}\n{body}" for heading in REPORT_HEADINGS
    )


SCENARIOS = (
    ("nötr", "Genel başvuru", None, "Hukuk İşleri Birimi"),
    ("personel", "Personel yıllık izin talebi", "İnsan Kaynakları Birimi", "İnsan Kaynakları Birimi"),
    ("ceza", "Hırsızlık olayının değerlendirilmesi", "Ceza İşleri Birimi", "Ceza İşleri Birimi"),
    ("mali", "Ödeme talebinin değerlendirilmesi", "Mali Hizmetler Birimi", "Mali Hizmetler Birimi"),
    ("teknik", "Sunucu bakım talebi", "Bilgi İşlem Birimi", "Bilgi İşlem Birimi"),
    ("itiraz", "Karara itiraz talebi", "Hukuk İşleri Birimi", "Hukuk İşleri Birimi"),
)


class LegalReportRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.route = staticmethod(load_real_router())

    def department(self, topic: str, answer: str):
        return self.route(analysis_for(topic), {"answer": answer}).selected_department

    def test_expected_detection_neutral_report_changes_routing(self):
        """Known regression: headings alone turn an unrouted case into legal routing."""
        self.assertIsNone(self.department("Genel başvuru", old_answer()))
        self.assertEqual(
            self.department("Genel başvuru", report_answer()),
            "Hukuk İşleri Birimi",
        )

    def test_expected_detection_each_legal_heading_changes_neutral_routing(self):
        for heading in ("HUKUKİ DAYANAKLAR", "DETAYLI HUKUKİ DEĞERLENDİRME"):
            with self.subTest(heading=heading):
                self.assertEqual(
                    self.department("Genel başvuru", f"## {heading}\n{NEUTRAL_BODY}"),
                    "Hukuk İşleri Birimi",
                )

    def test_report_heading_comparison_for_six_document_scenarios(self):
        for name, topic, expected_old, expected_report in SCENARIOS:
            with self.subTest(scenario=name):
                self.assertEqual(self.department(topic, old_answer()), expected_old)
                self.assertEqual(self.department(topic, report_answer()), expected_report)

    def test_expected_detection_negated_risks_override_neutral_routing(self):
        negated_risks = (
            ("Ceza sorumluluğu saptanmamıştır.", "Ceza İşleri Birimi"),
            ("Personel işlemi söz konusu değildir.", "İnsan Kaynakları Birimi"),
            ("Ağ hizmetiyle ilgili bir talep bulunmamaktadır.", "Bilgi İşlem Birimi"),
        )
        for negated_text, expected_department in negated_risks:
            with self.subTest(negated_text=negated_text):
                self.assertEqual(
                    self.department("Genel başvuru", report_answer() + "\n" + negated_text),
                    expected_department,
                )


def print_comparison_table():
    route = load_real_router()
    print("\nEXPECTED DETECTION: nötr rapor başlıkları mevcut yönlendirmeyi değiştirir.")
    print("Senaryo | Önce | Rapor başlıklarıyla")
    for name, topic, _, _ in SCENARIOS:
        analysis = analysis_for(topic)
        before = route(analysis, {"answer": old_answer()}).selected_department
        after = route(analysis, {"answer": report_answer()}).selected_department
        print(f"{name} | {before or 'Belirlenemedi'} | {after or 'Belirlenemedi'}")


if __name__ == "__main__":
    print_comparison_table()
    unittest.main(verbosity=2)
