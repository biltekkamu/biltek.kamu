const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const src = fs.readFileSync(__dirname + "/../frontend/app.js", "utf8");

function renderReport(text) {
  const document = {
    createElement(tagName) {
      return {
        tagName, dataset:{}, children:[],
        append(child) { this.children.push(child); },
        querySelector() { return null; }
      };
    }
  };
  const format = new Function("document",
    src.slice(src.indexOf("function formatExpertAnswer"), src.indexOf("function restoreExpertReport")) +
    "return formatExpertAnswer;"
  )(document);
  const title = document.createElement("div");
  const answer = {replaceChildren(child) { this.content = child; }};
  format({querySelector: selector => selector === ".answer-text" ? answer : title},
    {text, mode:"expert"});
  assert.equal(title.children.length, 0, "No view switch in the report title");
  return answer.content;
}

test("analysis owns its four subheadings and ends before routing", () => {
  const report = renderReport([
    "BELGE DEĞERLENDİRMESİ", "KONU", "AMAÇ", "ÖNEMLİ NOKTALAR",
    "MEVZUAT ANALİZİ", "**ÖZET**", "Metin", "### Yasal dayanak",
    "- Dayanak", "DETAYLAR", "Bilgi", "Sonuç", "Karar", "⚠️ Not",
    "İLGİLİ BİRİM", "Hukuk İşleri Birimi"
  ].join("\n"));
  const group = report.children[4];
  assert.equal(group.className, "legal-analysis");
  assert.equal(group.children[0].dataset.number, "05");
  assert.deepEqual(group.children.slice(1,5).map(section => {
    const heading = section.children[0];
    assert.equal(heading.tagName, "h4");
    return heading.dataset.number;
  }), ["5.1","5.2","5.3","5.4"]);
  assert.equal(group.children[4].className, "legal-conclusion");
  assert.equal(group.children[5].className, "legal-note");
  assert.equal(report.children[5].children[0].dataset.number, "06");
});

test("plain analysis and independent expert questions keep their own headings", () => {
  const fallback = renderReport("MEVZUAT ANALİZİ\nDeğerlendirme alınamadı.");
  assert.equal(fallback.children[0].children[1].tagName, "p");
  const question = renderReport("ÖZET\nMetin\nSONUÇ\nKarar");
  assert.equal(question.children[1].children[0].tagName, "h3");
});
const restore = new Function(
  src.slice(src.indexOf("function restoreExpertReport"), src.indexOf("function renderAssistantMessage")) +
  src.slice(src.indexOf("function extractAnswer"), src.indexOf("function extractSources")) +
  "return restoreExpertReport;"
)();

test("rebuild a previously stored expert document with all 35 summaries", () => {
  const summaries = Array.from({length:35}, (_,i) => "Sayfa " + i + ": bölüm");
  summaries[34] = "Sayfa 202–206: son bölüm";
  const raw = {
    document_info:{page_count:206}, rag:{answer:""},
    evrak_analysis:{summary:"Genel", important_points:["Önemli"],
      key_information:{page_summaries:summaries}}
  };
  const old = {text:"Genel",mode:"expert",raw};
  const report = restore(old).text;
  assert.equal(old.text,"Genel");
  assert.equal(report.match(/- Sayfa /g).length,35);
  assert.match(report,/İşlenen sayfa sayısı: 206/);
  assert.match(report,/202–206: son bölüm/);
  assert.match(report,/değerlendirmesi alınamadı/);
  assert.equal(restore({...old,mode:"citizen"}).text,"Genel");
  raw.rag.answer = "Mevzuat metni";
  raw.evrak_analysis.key_information.page_points = [["birinci ayrıntı"]];
  assert.match(restore(old).text,/Mevzuat metni/);
  assert.match(restore(old).text,/• birinci ayrıntı/);
});
