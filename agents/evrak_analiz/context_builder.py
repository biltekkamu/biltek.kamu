from typing import Dict, Any

class ContextBuilder:
    @staticmethod
    def build_analysis_context(
        ocr_data: Dict[str, Any],
        classification_result: Dict[str, Any] = None,
        *,
        question: str | None = None,
        evidence: str | None = None,
        expert_report: bool = False,
    ) -> str:
        """
        دمج بيانات الـ OCR والتصنيف الأولي في سياق نصي موحد ومنظم للـ LLM
        """
        metadata = ocr_data.get("parsed_metadata") or {}
        clean_text = ocr_data.get("text", "").strip()
        text_heading = "### BELGE TAM METNİ (OCR CLEAN TEXT) ###"
        if expert_report:
            text_heading = "### BELGE METNİ VE KAYNAK KİMLİKLERİ ###"
            clean_text = evidence if evidence is not None else clean_text
        elif evidence is not None:
            text_heading = "### İNCELEME İÇİN SEÇİLEN BELGE METNİ ###"
            clean_text = evidence
        elif len(clean_text) > 12000:
            text_heading = "### BELGEDEN ALINTILAR (BELGENİN TAMAMI DEĞİL) ###"
            clean_text = (
                clean_text[:8000]
                + "\n\n[… belgenin orta bölümü bu analize dahil edilmedi …]\n\n"
                + clean_text[-4000:]
            )
            clean_text += (
                "\n\nDeğerlendirmeyi verilen alıntılarla sınırla; gösterilmeyen "
                "bölümler hakkında çıkarım yapma ve kapsamın sınırlı olduğunu özette belirt."
            )
        
        # معلومات التصنيف الأولي إذا كانت متوفرة من BERTurk
        bert_label = classification_result.get("label", "Belirtilmedi") if classification_result else "Belirtilmedi"
        bert_conf = classification_result.get("confidence", 0.0) if classification_result else 0.0

        context_blocks = [
            "### BELGE BİLGİLERİ VE METADATA ###",
            f"- Sayı / No: {metadata.get('sayi') or 'Mevcut Değil'}",
            f"- Belge Tarihi: {metadata.get('tarih') or 'Mevcut Değil'}",
            f"- Belge Konusu: {metadata.get('konu') or 'Mevcut Değil'}",
            f"- Muhatap / Alıcı (Recipient): {metadata.get('recipient') or 'Mevcut Değil'}",
            f"- Ön Sınıflandırma (BERTurk Öngörüsü): {bert_label} (Güven: {bert_conf:.2f})",
            "",
            text_heading,
            clean_text if clean_text else "[METİN BULUNAMADI]"
        ]
        if question:
            context_blocks.extend(("", "### KULLANICININ SORUSU ###", question if expert_report else question[:1000]))

        return "\n".join(context_blocks)
