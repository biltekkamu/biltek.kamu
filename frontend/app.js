const API_HOST =
  window.location.hostname === "localhost"
    ? "localhost"
    : "127.0.0.1";

const API_BASE = `http://${API_HOST}:8000`;
const FALLBACK_API_BASE =
  API_HOST === "localhost"
    ? "http://127.0.0.1:8000"
    : "http://localhost:8000";

async function apiFetch(path, options = {}) {
  try {
    return await fetch(`${API_BASE}${path}`, options);
  } catch (primaryError) {
    if (options.signal?.aborted) throw primaryError;
    try {
      return await fetch(`${FALLBACK_API_BASE}${path}`, options);
    } catch {
      throw primaryError;
    }
  }
}

function knownApiErrorMessage(message) {
  const safeMessages = [
    "Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin.",
    "Mevzuat hizmetinin istek sınırına ulaşıldı. Lütfen bir süre sonra yeniden deneyin.",
    "Mevzuat hizmetine şu anda ulaşılamıyor. Lütfen daha sonra yeniden deneyin.",
    "Mevzuat hizmeti isteği işleyemedi. Lütfen daha sonra yeniden deneyin.",
    "Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin.",
    "Yanıtın hukuki dayanakları kaynaklarla doğrulanamadı. Lütfen sorunuzu netleştirerek yeniden deneyin.",
    "İşlem sırasında sunucu hatası oluştu. Lütfen yeniden deneyin.",
    "Soru işlenirken sunucu hatası oluştu. Lütfen yeniden deneyin.",
    "Yanıt akışı başlatılamadı. Lütfen yeniden deneyin.",
    "Çok fazla istek gönderildi. Lütfen bir süre sonra yeniden deneyin.",
    "Gönderilen bilgiler işlenemedi. Lütfen girişinizi kontrol edin.",
    "Belge oturumu sona erdi. Lütfen belgeyi yeniden yükleyin.",
    "Belgeden okunabilir metin çıkarılamadı. Lütfen okunabilir bir kopya yükleyin.",
    "Belge sorusu en fazla 4000 karakter olabilir.",
    "Belge analizi tamamlanamadı ve güvenilir bir kısmi değerlendirme oluşturulamadı.",
    "Belge analizi zaman sınırında tamamlanamadı.",
    "Belge analizi bütünüyle doğrulanamadı.",
    "Belge ve kaynaklar modelin bağlam sınırını aşıyor.",
    "Hukuki rapor modelin çıktı sınırında kesildi.",
    "Anlamsal doğrulama tamamlanamadı. Doğrulanamayan mevzuat yorumları gösterilmiyor.",
    "Hukuki inceleme zaman sınırında tamamlanamadı.",
    "Soruyu yanıtlamak için gerekli mevzuat kaynağı bulunamadı.",
    "Hukuki soruya yanıt veren mevzuat kaynağı bulunamadı.",
    "Hukuki sonuçlar verilen mevzuatla doğrulanamadı.",
    "Rapordaki hukuki dayanaklar getirilen mevzuat kaynaklarıyla doğrulanamadı.",
    "Hukuki raporun gerekli bölümleri tamamlanamadı.",
    "Güvenilir hukuki değerlendirme oluşturulamadı.",
    "İstek bekleme süresini aştı.",
    "İşlem tamamlanamadı. Lütfen daha sonra yeniden deneyin."
  ];
  return typeof message === "string" && safeMessages.includes(message) ? message : null;
}

async function apiErrorMessage(response) {
  try {
    const payload = await response.json();
    const knownMessage = knownApiErrorMessage(payload?.detail);
    if (knownMessage) return knownMessage;
  } catch {
    // Never display an unknown backend body, proxy page, or parse exception.
  }
  const fallback = {
    429: "Çok fazla istek gönderildi. Lütfen bir süre sonra yeniden deneyin.",
    502: "Mevzuat hizmeti isteği işleyemedi. Lütfen daha sonra yeniden deneyin.",
    503: "Mevzuat hizmetine şu anda ulaşılamıyor. Lütfen daha sonra yeniden deneyin.",
    504: "Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin.",
    422: "Gönderilen bilgiler işlenemedi. Lütfen girişinizi kontrol edin.",
    500: "İşlem sırasında sunucu hatası oluştu. Lütfen yeniden deneyin."
  };
  return fallback[response.status] || "İşlem tamamlanamadı. Lütfen daha sonra yeniden deneyin.";
}

const els = {
  messages: document.getElementById("messages"),
  welcome: document.getElementById("welcome"),
  messageInput: document.getElementById("messageInput"),
  sendBtn: document.getElementById("sendBtn"),
  fileInput: document.getElementById("fileInput"),
  attachmentPreview: document.getElementById("attachmentPreview"),
  fileName: document.getElementById("fileName"),
  fileSize: document.getElementById("fileSize"),
  removeFileBtn: document.getElementById("removeFileBtn"),
  historyList: document.getElementById("historyList"),
  newChatBtn: document.getElementById("newChatBtn"),
  clearHistoryBtn: document.getElementById("clearHistoryBtn"),

  modeBtns: [
    ...document.querySelectorAll(".mode-btn")
  ],

  quickBtns: [
    ...document.querySelectorAll(".quick")
  ],

  modalBackdrop:
    document.getElementById("modalBackdrop"),

  modalCloseBtn:
    document.getElementById("modalCloseBtn"),

  modalBody:
    document.getElementById("modalBody"),

  modalTitle:
    document.getElementById("modalTitle"),

  modalEyebrow:
    document.getElementById("modalEyebrow"),

  sidebar:
    document.getElementById("sidebar"),

  mobileMenuBtn:
    document.getElementById("mobileMenuBtn")
};


/* ========================================
   STATE
======================================== */

let selectedFile = null;
// Reuse credentials stay in memory and belong to one conversation.
const documentSessions = new Map();

let currentMode = "citizen";

let activeRequest = null;

let conversations = JSON.parse(
  localStorage.getItem("biltek_conversations") || "[]"
);

let currentConversationId = null;


/* ========================================
   HELPERS
======================================== */

function uid() {

  if (crypto.randomUUID) {
    return crypto.randomUUID();
  }

  return `${Date.now()}-${Math.random()}`;
}


function saveHistory() {

  localStorage.setItem(
    "biltek_conversations",
    JSON.stringify(conversations)
  );

  renderHistory();
}


function currentConversation() {

  return conversations.find(
    conversation =>
      conversation.id === currentConversationId
  );
}


function ensureConversation(
  firstText = "Yeni Sohbet"
) {

  if (
    currentConversationId &&
    currentConversation()
  ) {
    return currentConversation();
  }

  const conversation = {

    id: uid(),

    title:
      (firstText || "Yeni Sohbet")
        .slice(0, 44),

    createdAt: Date.now(),

    updatedAt: Date.now(),

    mode: currentMode,

    messages: []
  };

  conversations.unshift(conversation);

  currentConversationId =
    conversation.id;

  saveHistory();

  return conversation;
}


/* ========================================
   HISTORY
======================================== */
function renderHistory() {

  els.historyList.innerHTML = "";

  const sorted =
    [...conversations]
      .sort(
        (a, b) =>
          b.updatedAt - a.updatedAt
      );


  sorted.forEach(
    conversation => {

      const row =
        document.createElement("div");

      row.className =
        "history-row";


      const button =
        document.createElement("button");

      button.className =
        "history-item" +
        (
          conversation.id ===
          currentConversationId
            ? " active"
            : ""
        );

      button.textContent =
        conversation.title ||
        "Sohbet";


      button.onclick = () => {

        loadConversation(
          conversation.id
        );
      };


      const deleteButton =
        document.createElement("button");

      deleteButton.className =
        "history-delete-btn";

      deleteButton.innerHTML =
        "×";

      deleteButton.title =
        "Sohbeti sil";


      deleteButton.onclick =
        event => {

          event.stopPropagation();

          deleteConversation(
            conversation.id
          );
        };


      row.appendChild(
        button
      );

      row.appendChild(
        deleteButton
      );

      els.historyList.appendChild(
        row
      );
    }
  );
}
function deleteConversation(
  id
) {

  const isCurrent =
    currentConversationId === id;


  if (activeRequest?.conversation.id === id) stopGeneration(false);
  documentSessions.delete(id);
  conversations =
    conversations.filter(
      conversation =>
        conversation.id !== id
    );


  if (isCurrent) {

    currentConversationId =
      null;

    selectedFile =
      null;

    els.fileInput.value =
      "";

    updateAttachment();

    els.messages.innerHTML =
      "";

    els.welcome
      .classList
      .remove(
        "hidden"
      );
  }


  saveHistory();
}

function loadConversation(id) {

  closeOffice3dView();

  currentConversationId = id;

  const conversation =
    currentConversation();

  if (!conversation) {
    return;
  }

  currentMode =
    conversation.mode ||
    "citizen";

  selectedFile = null;
  els.fileInput.value = "";
  updateAttachment();
  updateModeUI();

  renderConversation(
    conversation
  );

  renderHistory();

  els.sidebar.classList.remove(
    "open"
  );
}


function renderConversation(
  conversation
) {

  els.messages.innerHTML = "";

  els.welcome.classList.toggle(
    "hidden",
    conversation.messages.length > 0
  );

  conversation.messages.forEach(
    message => {

      if (message.role === "user") {

        renderUserMessage(
          message
        );

      } else {

        if (message.role === "status") renderRequestStatus(message);
        else renderAssistantMessage(message);
      }
    }
  );

  if (activeRequest?.conversation === conversation) renderThinking();
  scrollToBottom();
}


function newConversation() {

  closeOffice3dView();

  currentConversationId = null;

  selectedFile = null;

  els.fileInput.value = "";

  updateAttachment();

  els.messages.innerHTML = "";

  els.welcome.classList.remove(
    "hidden"
  );

  renderHistory();

  els.messageInput.focus();
}


/* ========================================
   MODE
======================================== */

function updateModeUI() {

  els.modeBtns.forEach(
    button => {

      button.classList.toggle(
        "active",
        button.dataset.mode ===
        currentMode
      );
    }
  );
}


els.modeBtns.forEach(
  button => {

    button.addEventListener(
      "click",
      () => {

        const nextMode =
          button.dataset.mode;

        // Aynı mod seçildiyse hiçbir şey yapma
        if (nextMode === currentMode) {
          return;
        }

        currentMode = nextMode;

        updateModeUI();

        // Seçilen moda ait son konuşmayı bul
        const modeConversation =
          conversations
            .filter(
              conversation =>
                (conversation.mode || "citizen") ===
                currentMode
            )
            .sort(
              (a, b) =>
                (b.updatedAt || 0) -
                (a.updatedAt || 0)
            )[0];

        // Daha önce bu modda konuşma varsa aç
        if (modeConversation) {

          loadConversation(
            modeConversation.id
          );

        } else {

          // Bu mod için henüz konuşma yoksa
          // boş yeni sohbet göster
          newConversation();
        }
      }
    );
  }
);

/* ========================================
   QUICK QUESTIONS
======================================== */

els.quickBtns.forEach(
  button => {

    button.onclick = () => {

      els.messageInput.value =
        button.dataset.prompt || "";

      autoResize();

      els.messageInput.focus();
    };
  }
);


/* ========================================
   SIDEBAR BUTTONS
======================================== */

els.newChatBtn.onclick =
  newConversation;


els.clearHistoryBtn.onclick =
  () => {

    if (activeRequest) stopGeneration(false);
    conversations = [];
    documentSessions.clear();

    currentConversationId = null;

    saveHistory();

    newConversation();
  };


els.mobileMenuBtn.onclick =
  () => {

    els.sidebar.classList.toggle(
      "open"
    );
  };


/* ========================================
   FILE UPLOAD
======================================== */

els.fileInput.addEventListener(
  "change",
  event => {

    selectedFile =
      event.target.files?.[0] ||
      null;

    updateAttachment();
  }
);


els.removeFileBtn.onclick =
  () => {

    selectedFile = null;
    documentSessions.delete(currentConversationId);

    els.fileInput.value = "";

    updateAttachment();
  };


function updateAttachment() {

  const attached = currentMode === "expert" && documentSessions.get(currentConversationId);
  if (!selectedFile && !attached) {

    els.attachmentPreview
      .classList
      .add("hidden");

    return;
  }

  els.fileName.textContent =
    selectedFile ? selectedFile.name : attached.name;

  els.fileSize.textContent =
    selectedFile ? `${(
      selectedFile.size / 1024
    ).toFixed(1)} KB` : "Takip soruları için bağlı";

  els.attachmentPreview
    .classList
    .remove("hidden");
}


/* ========================================
   TEXTAREA
======================================== */

function autoResize() {

  els.messageInput.style.height =
    "auto";

  els.messageInput.style.height =
    Math.min(
      els.messageInput.scrollHeight,
      150
    ) + "px";
}


els.messageInput.addEventListener(
  "input",
  autoResize
);


els.messageInput.addEventListener(
  "keydown",
  event => {

    if (
      event.key === "Enter" &&
      !event.shiftKey
    ) {

      event.preventDefault();

      sendMessage();
    }
  }
);


els.sendBtn.onclick = () => {
  if (activeRequest) stopGeneration();
  else sendMessage();
};


/* ========================================
   USER MESSAGE
======================================== */

function renderUserMessage(
  message
) {

  els.welcome.classList.add(
    "hidden"
  );

  const row =
    document.createElement("div");

  row.className =
    "message-row user";

  row.innerHTML = `
    <div class="bubble"></div>
  `;

  row
    .querySelector(".bubble")
    .textContent =

      message.text ||

      (
        message.fileName
          ? `📎 ${message.fileName}`
          : "Belge gönderildi"
      );

  els.messages.appendChild(
    row
  );
}


/* ========================================
   ASSISTANT MESSAGE
======================================== */

// Report text remains plain Markdown in history and API payloads. Only this
// small, explicit subset is rendered; model HTML and links are always text.
function parseLegalReport(text) {
  const definitions = [
    ["topic", "KONU", ["KONU"]],
    ["summary", "YÖNETİCİ ÖZETİ", ["YÖNETİCİ ÖZETİ", "ÖZET", "BELGE DEĞERLENDİRMESİ"]],
    ["legal_basis", "HUKUKİ DAYANAKLAR", ["HUKUKİ DAYANAKLAR", "YASAL DAYANAK", "HUKUKİ DAYANAK"]],
    ["assessment", "DETAYLI HUKUKİ DEĞERLENDİRME", ["DETAYLI HUKUKİ DEĞERLENDİRME", "DETAYLAR", "AMAÇ"]],
    ["risks", "RİSKLER VE EKSİKLİKLER", ["RİSKLER VE EKSİKLİKLER"]],
    ["conclusion", "SONUÇ VE ÖNERİLEN İŞLEM", ["SONUÇ VE ÖNERİLEN İŞLEM", "SONUÇ"]]
  ];
  const content = new Map();
  const preamble = [];
  let currentKey = null;
  let omitUnit = false;

  for (const line of String(text || "").replace(/\r\n?/g, "\n").split("\n")) {
    const trimmed = line.trim();
    const clean = trimmed
      .replace(/^#{1,6}\s+/, "")
      .replace(/\*\*/g, "")
      .replace(/^\d+[.)]\s+/, "");
    const colon = clean.indexOf(":");
    const originalLabel = (colon < 0 ? clean : clean.slice(0, colon)).trim().normalize("NFC");
    const label = originalLabel.toLocaleUpperCase("tr-TR");
    const inlineContent = colon < 0 ? "" : clean.slice(colon + 1).trim();
    // Ordinary prose such as "Sonuç: tarih eksik" inside a risk paragraph
    // must not silently move the rest of that paragraph to another section.
    const isHeading = /^#{1,2}\s+/.test(trimmed) ||
      (!inlineContent && /^\*\*.+\*\*\s*:?$/.test(trimmed)) || originalLabel === label;
    const definition = isHeading ? definitions.find(item => item[2].includes(label)) : null;

    // Legacy records may contain a department appended by extractAnswer().
    // Neither a model suggestion nor the current routing confidence proves
    // institutional authority, so that block is excluded from the report.
    if (label === "İLGİLİ BİRİM") {
      omitUnit = true;
      continue;
    }
    if (definition) {
      omitUnit = false;
      currentKey = definition[0];
      if (!content.has(currentKey)) content.set(currentKey, []);
      if (inlineContent) content.get(currentKey).push(inlineContent);
      continue;
    }
    if (omitUnit) {
      // Preserve a separately headed legacy appendix after a unit block.
      if (/^#{1,6}\s+/.test(trimmed)) omitUnit = false;
      else continue;
    }
    if (label === "HUKUKİ GÖRÜŞ RAPORU" || label === "MEVZUAT ANALİZİ") continue;
    // The report has a single, application-owned AI notice at its end.
    if (/^(?:⚠️?\s*)?Bu rapor,? yapay zek[âa]/iu.test(clean)) continue;
    (currentKey ? content.get(currentKey) : preamble).push(line);
  }

  return {
    preamble: preamble.join("\n").trim(),
    sections: definitions.filter(item => content.get(item[0])?.some(line => line.trim())).map(item => ({
      key: item[0],
      title: item[1],
      content: content.get(item[0]).join("\n").trim()
    }))
  };
}

function appendReportInline(element, text) {
  const source = String(text || "");
  const bold = /\*\*([^*]+)\*\*/g;
  let offset = 0;
  for (const match of source.matchAll(bold)) {
    element.appendChild(document.createTextNode(source.slice(offset, match.index)));
    const strong = document.createElement("strong");
    strong.textContent = match[1];
    element.appendChild(strong);
    offset = match.index + match[0].length;
  }
  element.appendChild(document.createTextNode(source.slice(offset)));
}

function appendReportBlocks(container, text) {
  let paragraph = [];
  let list = null;
  let lastItem = null;
  const flushParagraph = () => {
    if (!paragraph.length) return;
    const element = document.createElement("p");
    appendReportInline(element, paragraph.join(" "));
    container.appendChild(element);
    paragraph = [];
  };

  for (const line of String(text || "").split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) {
      flushParagraph();
      list = null;
      lastItem = null;
      continue;
    }
    const heading = trimmed.match(/^#{3,6}\s+(.+)$/);
    const item = trimmed.match(/^(?:([-*•])\s+|\d+[.)]\s+)(.+)$/);
    if (heading) {
      flushParagraph();
      list = null;
      lastItem = null;
      const element = document.createElement("h4");
      appendReportInline(element, heading[1]);
      container.appendChild(element);
    } else if (item) {
      flushParagraph();
      const type = item[1] ? "ul" : "ol";
      if (!list || list.tagName.toLowerCase() !== type) {
        list = document.createElement(type);
        container.appendChild(list);
      }
      lastItem = document.createElement("li");
      appendReportInline(lastItem, item[2]);
      list.appendChild(lastItem);
    } else if (lastItem && /^\s+/.test(line)) {
      lastItem.appendChild(document.createTextNode(" "));
      appendReportInline(lastItem, trimmed);
    } else {
      list = null;
      lastItem = null;
      paragraph.push(trimmed);
    }
  }
  flushParagraph();
}

function appendLegalBasisCards(container, text) {
  const cards = [];
  let lines = [];
  for (const line of String(text || "").split("\n")) {
    const startsCard = /^(?:[-*•]\s+|\d+[.)]\s+|#{3,6}\s+)/.test(line);
    if (startsCard && lines.some(value => value.trim())) {
      cards.push(lines.join("\n").trim());
      lines = [];
    }
    lines.push(line);
  }
  if (lines.some(value => value.trim())) cards.push(lines.join("\n").trim());
  for (const textBlock of cards) {
    const card = document.createElement("article");
    card.className = "legal-basis-card";
    const [firstLine, ...remaining] = textBlock.split("\n");
    const title = document.createElement("p");
    title.className = "legal-basis-title";
    appendReportInline(title, firstLine.replace(/^(?:[-*•]\s+|\d+[.)]\s+|#{3,6}\s+)/, ""));
    card.appendChild(title);
    appendReportBlocks(card, remaining.join("\n"));
    container.appendChild(card);
  }
}

function legalReportText(message) {
  const answer = message.raw?.rag?.answer;
  // Reuse the original RAG answer when reopening older document messages,
  // rather than their duplicated frontend wrappers and unverified unit.
  return typeof answer === "string" && answer.trim() ? answer : String(message.text || "");
}

function legalReportNotice() {
  return "Bu rapor yapay zekâ destekli bir değerlendirmedir. Nihai işlem öncesinde kaynaklar ve somut olay yetkili uzman tarafından doğrulanmalıdır.";
}

function legalReportCopyText(message) {
  const report = parseLegalReport(legalReportText(message));
  return [
    "HUKUKİ GÖRÜŞ RAPORU",
    report.preamble,
    ...report.sections.map(section => `${section.title}\n${section.content}`),
    legalReportNotice()
  ].filter(Boolean).join("\n\n");
}

async function copyLegalReport(message, button) {
  const text = legalReportCopyText(message);
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const input = document.createElement("textarea");
      input.value = text;
      input.setAttribute("readonly", "");
      input.style.position = "fixed";
      input.style.opacity = "0";
      document.body.appendChild(input);
      try {
        input.select();
        if (!document.execCommand("copy")) throw new Error("Copy unavailable");
      } finally {
        input.remove();
      }
    }
    button.textContent = "Kopyalandı";
  } catch {
    button.textContent = "Kopyalanamadı; metni seçebilirsiniz";
  }
}

function renderAnswerContent(container, message) {
  container.replaceChildren();
  const isError = message.isError === true || /^İşlem sırasında bir hata oluştu\.\n/.test(message.text || "");
  if (isError) {
    container.classList.remove("legal-report-content");
    const card = document.createElement("div");
    card.className = "request-error-card";
    card.setAttribute("role", "alert");
    const title = document.createElement("h3");
    title.textContent = "İşlem tamamlanamadı";
    const body = document.createElement("p");
    const detail = String(message.text || "").replace(/^İşlem sırasında bir hata oluştu\.\n/, "");
    body.textContent = knownApiErrorMessage(detail) || "İşlem tamamlanamadı. Lütfen daha sonra yeniden deneyin.";
    card.appendChild(title);
    card.appendChild(body);
    container.appendChild(card);
    return;
  }
  const expert = message.mode === "expert";
  container.classList.toggle("legal-report-content", expert);
  if (!expert) {
    container.textContent = message.text || "";
    return;
  }

  const report = parseLegalReport(legalReportText(message));
  const article = document.createElement("article");
  article.className = "legal-report";
  article.setAttribute("aria-label", "Hukuki Görüş Raporu");
  const header = document.createElement("header");
  header.className = "legal-report-header";
  const kicker = document.createElement("p");
  kicker.className = "legal-report-kicker";
  kicker.textContent = "BİLTEK KAMU · HUKUKÇU MODU";
  const title = document.createElement("h2");
  title.className = "legal-report-title";
  const partial = (message.raw?.document_review || message.raw?.report_review)?.outcome === "partial";
  title.textContent = partial ? "Kısmi Değerlendirme" : "Hukuki Görüş Raporu";
  const meta = document.createElement("p");
  meta.className = "legal-report-meta";
  const sources = Array.isArray(message.sources) ? message.sources : [];
  const documentCount = sources.filter(source => source.source_type === "document").length;
  const legislationCount = sources.length - documentCount;
  const counts = [
    documentCount ? `${documentCount} belge alıntısı` : "",
    legislationCount ? `${legislationCount} mevzuat kaynağı` : ""
  ].filter(Boolean);
  meta.textContent = counts.length ? [...counts, "Kaynaklar ayrıca incelenebilir"].join(" · ") : "Kaynak bilgisi sunulmadı";
  header.appendChild(kicker);
  header.appendChild(title);
  header.appendChild(meta);
  article.appendChild(header);

  if (partial) {
    const note = document.createElement("p");
    note.className = "legal-report-source-note";
    note.textContent = "Kısmi değerlendirme. Tamamlanamayan kontroller ve inceleme sınırları raporda belirtilmiştir.";
    article.appendChild(note);
  }
  if (!counts.length && legalReportText(message).trim()) {
    const note = document.createElement("p");
    note.className = "legal-report-source-note";
    note.textContent = "Görüntülenebilir mevzuat kaynağı bulunmuyor. Bu içerik kesin hukuki sonuç olarak kullanılmamalıdır.";
    article.appendChild(note);
  }
  if (report.preamble) {
    const preamble = document.createElement("div");
    preamble.className = "legal-report-preamble";
    appendReportBlocks(preamble, report.preamble);
    article.appendChild(preamble);
  }
  if (!report.preamble && !report.sections.length) {
    const pending = document.createElement("p");
    pending.textContent = "Rapor hazırlanıyor…";
    article.appendChild(pending);
  }

  const titles = {
    topic: "Konu", summary: "Yönetici Özeti", legal_basis: "Hukuki Dayanaklar",
    assessment: "Detaylı Hukuki Değerlendirme", risks: "Riskler ve Eksiklikler",
    conclusion: "Sonuç ve Önerilen İşlem"
  };
  for (const section of report.sections) {
    const block = document.createElement("section");
    block.className = `legal-report-section legal-report-section--${section.key}`;
    block.dataset.section = section.key;
    const heading = document.createElement("h3");
    const number = document.createElement("span");
    number.className = "legal-report-section-number";
    number.setAttribute("aria-hidden", "true");
    number.textContent = String(Object.keys(titles).indexOf(section.key) + 1).padStart(2, "0");
    heading.appendChild(number);
    heading.appendChild(document.createTextNode(titles[section.key]));
    block.appendChild(heading);
    if (section.key === "legal_basis") appendLegalBasisCards(block, section.content);
    else appendReportBlocks(block, section.content);
    article.appendChild(block);
  }
  const notice = document.createElement("p");
  notice.className = "legal-report-notice";
  notice.textContent = legalReportNotice();
  article.appendChild(notice);
  container.appendChild(article);
}

function renderAssistantMessage(
  message,
  live = false
) {

  els.welcome.classList.add(
    "hidden"
  );

  const row =
    document.createElement("div");

  row.className =
    `message-row assistant ${
      message.mode === "expert"
        ? "expert"
        : ""
    }`;

  row.dataset.messageId =
    message.id || "";

  const title =
    message.mode === "expert"
      ? "HUKUKÇU MODU"
      : "BİLTEK YANITI";

  const technicalButton =
    message.mode === "expert"
      ? `
        <button
          class="action-btn details-btn"
        >
          Teknik Detaylar
        </button>
      `
      : "";

  row.innerHTML = `

    <div class="avatar">
      BT
    </div>

    <div class="bubble">

      <div class="answer-card">

        <div class="answer-title">
          ${title}
        </div>

        <div class="answer-text"></div>

        <div class="answer-actions">

          <button
            class="action-btn sources-btn"
          >
            Kaynakları Gör
          </button>

          <button
            class="action-btn primary official-btn"
          >
            Resmi Yazı Oluştur
          </button>

          ${technicalButton}

        </div>

      </div>

    </div>
  `;

  renderAnswerContent(row.querySelector(".answer-text"), message);
  if (message.isError === true || /^İşlem sırasında bir hata oluştu\.\n/.test(message.text || "")) {
    row.classList.add("request-failed");
    row.querySelector(".answer-actions").hidden = true;
    row.querySelector(".answer-title").textContent = "İŞLEM HATASI";
  }

  if (message.mode === "expert") {
    const copyButton = document.createElement("button");
    copyButton.className = "action-btn copy-report-btn";
    copyButton.type = "button";
    copyButton.textContent = "Raporu Kopyala";
    copyButton.setAttribute("aria-live", "polite");
    copyButton.onclick = () => copyLegalReport(message, copyButton);
    row.querySelector(".answer-actions").appendChild(copyButton);
  }


  row
    .querySelector(".sources-btn")
    .onclick =
      () => {

        openSources(
          message.sources || []
        );
      };


  row
    .querySelector(".official-btn")
    .onclick =
      () => {

        openOfficialWriting(
          message
        );
      };


  const detailsButton =
    row.querySelector(
      ".details-btn"
    );


  if (detailsButton) {

    detailsButton.onclick =
      () => {

        openDetails(
          message.raw || {}
        );
      };
  }


  els.messages.appendChild(
    row
  );


  if (!live) {
    scrollToBottom();
  }


  return row;
}


/* ========================================
   THINKING ANIMATION
======================================== */

function renderThinking() {

  const row =
    document.createElement("div");

  row.className =
    "message-row assistant";

  row.id =
    "thinkingRow";

  row.innerHTML = `

    <div class="avatar">
      BT
    </div>

    <div class="thinking">

      <span id="requestProgress" role="status" aria-live="polite">İstek işleniyor</span>

      <span class="dots">
        <i></i>
        <i></i>
        <i></i>
      </span>

    </div>
  `;

  els.messages.appendChild(
    row
  );

  scrollToBottom();
}


function removeThinking() {

  document
    .getElementById(
      "thinkingRow"
    )
    ?.remove();
}


/* ========================================
   SCROLL
======================================== */

function scrollToBottom() {

  const stage =
    document.querySelector(
      ".chat-stage"
    );

  requestAnimationFrame(
    () => {

      stage.scrollTo({

        top:
          stage.scrollHeight,

        behavior:
          "smooth"

      });
    }
  );
}
/* ========================================
   EXTRACT DATA FROM BACKEND
======================================== */

function extractAnswer(data, mode = currentMode) {

  if (!data) {
    return "Yanıt alınamadı.";
  }

  // A report already contains its subject and sections. Keep that single
  // backend answer instead of wrapping it in a second document report.
  if (mode === "expert") {
    if (typeof data.rag?.answer === "string" && data.rag.answer.trim()) {
      return data.rag.answer;
    }
    const analysis = data.evrak_analysis || {};
    const fieldText = value => typeof value === "string" ? value :
      (typeof value?.value === "string" ? value.value :
        (typeof value?.label === "string" ? value.label : ""));
    const topic = fieldText(analysis.topic) || "İletilen soru veya belge";
    const summary = fieldText(analysis.summary);
    const summaryLabel = analysis.analysis_confidence === 0 ? "" : "Belge özeti: ";
    return [
      `## KONU\n${topic}`,
      `## YÖNETİCİ ÖZETİ\n${summary ? `${summaryLabel}${summary}\n\n` : ""}Mevcut veriyle kaynak temelli bir hukuki görüş oluşturulamadı.`,
    ].join("\n\n");
  }

  // An explicit question should keep its answer even when a document is attached.
  if (
    (data.route === "question" || data.route === "document_question") &&
    data.rag?.answer
  ) {
    return data.rag.answer;
  }

  // Citizen mode
  const analysis =
    data.evrak_analysis || {};


  if (analysis.summary) {

    return analysis.summary;
  }


  if (data.rag?.answer) {

    return data.rag.answer;
  }


  if (
    data.official_writing?.body
  ) {

    return data.official_writing.body;
  }


  return "Belge analizi tamamlandı.";
}


/* ========================================
   SOURCES
======================================== */

function extractSources(data) {
  return [
    ...(Array.isArray(data?.document_sources) ? data.document_sources : []),
    ...(Array.isArray(data?.rag?.sources) ? data.rag.sources : [])
  ];
}


/* ========================================
   SIMPLE CITIZEN VIEW
======================================== */

function simpleCitizenText(text) {

  if (!text) {
    return text;
  }

  return String(text)

    .replace(
      /\*\*/g,
      ""
    )

    .replace(
      /^#{1,6}\s*/gm,
      ""
    )

    .trim();
}


/* ========================================
   SEND MESSAGE
======================================== */

function randomRequestCredential() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte =>
    byte.toString(16).padStart(2, "0")).join("");
}

function setSendButtonRunning(running) {
  const label = running ? "İşlemi durdur" : "Gönder";
  els.sendBtn.title = label;
  els.sendBtn.setAttribute("aria-label", label);
  els.sendBtn.classList.toggle("is-stopping", running);
  els.sendBtn.textContent = running ? "" : "➜";
}

function renderRequestStatus(message) {
  const row = document.createElement("div");
  row.className = "request-status";
  row.setAttribute("role", "status");
  row.textContent = message.text;
  els.messages.appendChild(row);
  scrollToBottom();
}

function finishGeneration(request) {
  if (activeRequest !== request) return;
  activeRequest = null;
  clearTimeout(request.timeout);
  removeThinking();
  setSendButtonRunning(false);
}

function stopGeneration(showNotice = true) {
  const request = activeRequest;
  if (!request) return;

  // Invalidate before aborting so a late response cannot write to this chat
  // or reset controls now owned by a subsequent request.
  finishGeneration(request);
  request.controller.abort();
  void apiFetch(`/process/${request.id}/cancel`, {
    method: "POST",
    headers: { "X-Cancellation-Token": request.secret },
    keepalive: true
  }).catch(() => { /* A closed chat connection is also observed by the backend. */ });

  if (!showNotice) return;
  const message = {
    id: uid(), role: "status", text: "İşlem kullanıcı tarafından durduruldu.", createdAt: Date.now()
  };
  request.conversation.messages.push(message);
  request.conversation.updatedAt = Date.now();
  if (currentConversationId === request.conversation.id) renderRequestStatus(message);
  saveHistory();
}

async function sendMessage() {

  if (activeRequest) {
    return;
  }


  const text =
    els.messageInput
      .value
      .trim();


  if (
    !text &&
    !selectedFile
  ) {

    return;
  }


  // Keep the response in the mode in which this request was submitted.
  const requestMode = currentMode;


  const conversation =
    ensureConversation(

      text ||

      selectedFile?.name ||

      "Belge Analizi"
    );


  const request = {
    id: randomRequestCredential(),
    secret: randomRequestCredential(),
    controller: new AbortController(),
    conversation
  };
  activeRequest = request;
  if (requestMode === "expert" && !selectedFile && !documentSessions.has(conversation.id)) {
    request.timeout = setTimeout(() => {
      request.controller.abort(new DOMException("Request timed out", "TimeoutError"));
    }, 660000);
  }
  setSendButtonRunning(true);

  conversation.mode =
    requestMode;

  conversation.updatedAt =
    Date.now();


  const userMessage = {

    id: uid(),

    role: "user",

    text: text,

    fileName:
      selectedFile?.name ||
      null,

    createdAt:
      Date.now()
  };


  conversation.messages.push(
    userMessage
  );


  renderUserMessage(
    userMessage
  );


  saveHistory();


  els.messageInput.value =
    "";

  autoResize();


  renderThinking();


  const fileForRequest =
    selectedFile;
  const attachment = requestMode === "expert" ? documentSessions.get(conversation.id) : null;
  let documentScope = attachment?.scope;
  if (!documentScope && requestMode === "expert" && fileForRequest) {
    documentScope = randomRequestCredential();
  }


  selectedFile =
    null;


  els.fileInput.value =
    "";


  updateAttachment();


  try {

    /* ========================================
       NORMAL /PROCESS
    ======================================== */

    const form =
  new FormData();

form.append(
  "mode",
  requestMode
);

if (text) {
  form.append(
    "question",
    text
  );
}

    if (documentScope && (text || fileForRequest)) {
      form.append("document_scope", documentScope);
      if (!fileForRequest && attachment) form.append("document_token", attachment.token);
    }

    if (fileForRequest) {

      form.append(
        "file",
        fileForRequest
      );
    }


    const response =
      await apiFetch(
        "/process",
        {
          method: "POST",
          body: form,
          signal: request.controller.signal,
          headers: { "X-Client-Request-ID": request.id, "X-Cancellation-Token": request.secret }
        }
      );


    if (activeRequest !== request) return;

    let partialPayload;
    if (!response.ok) {
      if (response.status === 410) {
        documentSessions.delete(conversation.id);
        updateAttachment();
      }
      if (requestMode === "expert" &&
          [429, 502, 503, 504].includes(response.status) && typeof response.clone === "function") {
        const candidate = await response.clone().json().catch(() => null);
        const review = candidate?.document_review || candidate?.report_review;
        if (review?.outcome === "partial" &&
            review.error_status === response.status &&
            typeof candidate.rag?.answer === "string" && candidate.rag.answer.trim() &&
            knownApiErrorMessage(candidate.detail)) {
          partialPayload = candidate;
        }
      }
      if (!partialPayload) throw new Error(await apiErrorMessage(response));
    }


    const responseData = partialPayload || await response.json();
    if (activeRequest !== request) return;
    if (request.controller.signal.aborted) throw request.controller.signal.reason;
    const { document_reuse: reuseToken, ...data } = responseData;
    if (fileForRequest && documentSessions.get(conversation.id) === (attachment || undefined)) {
      documentSessions.delete(conversation.id);
      if (reuseToken && documentScope && conversations.includes(conversation)) {
        documentSessions.set(conversation.id, { token: reuseToken, scope: documentScope, name: fileForRequest.name });
      }
      updateAttachment();
    }


    removeThinking();


    let answer =
      extractAnswer(data, requestMode);


    if (
      requestMode ===
      "citizen"
    ) {

      answer =
        simpleCitizenText(
          answer
        );
    }


    const assistantMessage = {

      id: uid(),

      role:
        "assistant",

      text:
        answer,

      mode:
        requestMode,

      sources:
        extractSources(data),

      raw:
        data,

      officialWriting:
        data.official_writing ||
        null,

      createdAt:
        Date.now()
    };


    conversation.messages.push(
      assistantMessage
    );


    conversation.updatedAt =
      Date.now();


    if (currentConversationId === conversation.id) renderAssistantMessage(assistantMessage);


    saveHistory();

  }

  catch (error) {
    if (activeRequest !== request) return;
    removeThinking();


    const errorMessage = {
      isError: true,
      id: uid(),

      role:
        "assistant",

      mode:
        requestMode,

      text:
        `İşlem sırasında bir hata oluştu.\n${error?.name === "TimeoutError" ? "İstek bekleme süresini aştı." : knownApiErrorMessage(error?.message) || "İşlem tamamlanamadı. Lütfen daha sonra yeniden deneyin."}`,

      sources: [],

      raw: {},

      createdAt:
        Date.now()
    };


    conversation.messages.push(
      errorMessage
    );


    if (currentConversationId === conversation.id) renderAssistantMessage(errorMessage);


    saveHistory();

  }

  finally {
    finishGeneration(request);
  }
}


/* ========================================
   STREAMING
======================================== */

/*
Backend'te:

POST /chat/stream

varsa bu fonksiyon cevabı
parça parça gösterecek.

Endpoint henüz yoksa otomatik olarak
/process endpoint'ine geri döner.
*/

async function tryStreamingQuestion(
  text,
  conversation
) {

  const requestMode = currentMode;
  let response;


  try {

    response =
      await apiFetch(
        "/chat/stream",
        {

          method:
            "POST",

          headers: {

            "Content-Type":
              "application/json"
          },

          body:
            JSON.stringify({

              text:
                text,

              mode:
                requestMode
            })
        }
      );

  }

  catch (error) {

    return false;
  }


  if (
    !response.ok ||
    !response.body
  ) {

    return false;
  }


  removeThinking();


  const assistantMessage = {

    id: uid(),

    role:
      "assistant",

    text:
      "",

    mode:
      requestMode,

    sources:
      [],

    raw:
      {},

    createdAt:
      Date.now()
  };


  const row =
    renderAssistantMessage(
      assistantMessage,
      true
    );


  const answerElement =
    row.querySelector(
      ".answer-text"
    );


  const reader =
    response.body
      .getReader();


  const decoder =
    new TextDecoder();


  let completeText =
    "";


  let carry =
    "";


  while (true) {

    const {
      value,
      done
    } =
      await reader.read();


    if (done) {
      break;
    }


    const chunk =
      decoder.decode(
        value,
        {
          stream: true
        }
      );


    carry += chunk;


    /* ========================================
       SSE FORMAT
       data: ...
    ======================================== */

    if (
      carry.includes(
        "data:"
      )
    ) {

      const lines =
        carry.split("\n");


      carry =
        lines.pop() || "";


      for (
        const line
        of lines
      ) {

        if (
          !line.startsWith(
            "data:"
          )
        ) {

          continue;
        }


        const payload =
          line
            .slice(5)
            .trim();


        if (
          !payload ||
          payload === "[DONE]"
        ) {

          continue;
        }


        try {

          const parsed =
            JSON.parse(
              payload
            );


          const token =

            parsed.token ??

            parsed.content ??

            parsed.text ??

            "";


          completeText +=
            token;


          if (
            parsed.sources
          ) {

            assistantMessage.sources =
              parsed.sources;
          }

        }

        catch {

          completeText +=
            payload;
        }
      }
    }

    else {

      completeText +=
        carry;


      carry =
        "";
    }


    assistantMessage.text =
      completeText;


    renderAnswerContent(answerElement, {
      ...assistantMessage,
      text: requestMode === "citizen" ? simpleCitizenText(completeText) : completeText
    });


    scrollToBottom();
  }


  assistantMessage.text =

    requestMode ===
    "citizen"

      ? simpleCitizenText(
          completeText
        )

      : completeText;


  conversation.messages.push(
    assistantMessage
  );


  conversation.updatedAt =
    Date.now();


  saveHistory();


  return true;
}


/* ========================================
   MODAL
======================================== */

function openModal(
  title,
  eyebrow,
  html
) {

  els.modalTitle.textContent =
    title;


  els.modalEyebrow.textContent =
    eyebrow;


  els.modalBody.innerHTML =
    html;


  els.modalBackdrop
    .classList
    .remove(
      "hidden"
    );
}


function closeModal() {

  els.modalBackdrop
    .classList
    .add(
      "hidden"
    );
}


els.modalCloseBtn.onclick =
  closeModal;


els.modalBackdrop
  .addEventListener(
    "click",
    event => {

      if (
        event.target ===
        els.modalBackdrop
      ) {

        closeModal();
      }
    }
  );


/* ========================================
   HTML ESCAPE
======================================== */

function escapeHtml(
  value = ""
) {

  return String(value)

    .replaceAll(
      "&",
      "&amp;"
    )

    .replaceAll(
      "<",
      "&lt;"
    )

    .replaceAll(
      ">",
      "&gt;"
    )

    .replaceAll(
      '"',
      "&quot;"
    );
}


/* ========================================
   SOURCES POPUP
======================================== */

/* ========================================
   SOURCES POPUP
======================================== */

function openSources(
  sources
) {

  if (
    !sources ||
    !sources.length
  ) {

    openModal(
      "Kullanılan Kaynaklar",
      "KAYNAKLAR",
      `
        <p>
          Bu yanıt için görüntülenecek
          kaynak bulunamadı.
        </p>
      `
    );

    return;
  }


  const html =
    sources
      .map(
        (source, index) => {

          const isDocument = source.source_type === "document";
          const sectionStart = index === 0 ||
            isDocument !== (sources[index - 1].source_type === "document");
          const section = sectionStart && sources.some(item => item.source_type === "document")
            ? `<h3>${isDocument ? "Belge Alıntıları" : "Mevzuat Kaynakları"}</h3>`
            : "";
          const title =
            source.title ||
            source.law_title ||
            source.law_number ||
            (isDocument ? "Yüklenen belge" : "Mevzuat Kaynağı");


          const info = [

            source.law_number,

            source.article,

            source.article_number

          ]
            .filter(Boolean)
            .join(" • ");


          /*
            Backend'ten gelen gerçek
            mevzuat / madde metni.
          */

          const content =
            source.content ||
            source.text ||
            source.page_content ||
            "";


          return `

            ${section}
            <div
              class="source-item"
              style="
                display:block;
                padding:18px 0;
              "
            >

              <!-- KAYNAK BAŞLIĞI -->

              <button
                type="button"

                class="source-toggle"

                data-source-index="${index}"

                style="
                  width:100%;

                  border:none;

                  background:none;

                  padding:0;

                  color:inherit;

                  cursor:pointer;

                  text-align:left;

                  display:flex;

                  align-items:center;

                  justify-content:
                    space-between;

                  gap:16px;
                "
              >


                <div
                  style="
                    flex:1;
                    min-width:0;
                  "
                >

                  <strong
                    style="
                      display:block;

                      margin-bottom:8px;

                      font-size:15px;
                    "
                  >

                    ${index + 1}.

                    ${escapeHtml(
                      title
                    )}

                  </strong>


                  <span
                    style="
                      color:#8fa9c2;

                      font-size:12px;
                    "
                  >

                    ${escapeHtml(
                      info
                    )}

                  </span>

                </div>


                <!-- OK -->

                <span
                  class="source-arrow"

                  style="
                    font-size:18px;

                    color:#6cbcff;

                    flex:
                      0 0 auto;
                  "
                >

                  ▼

                </span>

              </button>


              <!-- GERÇEK KAYNAK METNİ -->

              <div
                class="source-content"

                data-source-content="${index}"

                style="
                  display:none;

                  margin-top:18px;

                  padding:
                    18px
                    20px;

                  border-radius:10px;

                  background:
                    rgba(
                      255,
                      255,
                      255,
                      0.04
                    );

                  border:
                    1px solid
                    rgba(
                      255,
                      255,
                      255,
                      0.08
                    );

                  white-space:
                    pre-wrap;

                  line-height:1.75;

                  color:#c8d8e7;

                  font-size:13px;
                "
              >

                ${
                  content

                    ? escapeHtml(
                        content
                      )

                    : `
                      Kaynak metni
                      bulunamadı.
                    `
                }

              </div>

            </div>

          `;
        }
      )

      .join("");


  /* ========================================
     MODAL AÇ
  ======================================== */

  openModal(
    "Kullanılan Kaynaklar",
    "KAYNAKLAR",
    html
  );


  /* ========================================
     KAYNAĞA TIKLAMA
  ======================================== */

  document
    .querySelectorAll(
      ".source-toggle"
    )
    .forEach(
      button => {

        button.onclick =
          () => {

            const index =
              button
                .dataset
                .sourceIndex;


            const content =
              document.querySelector(

                `[data-source-content="${index}"]`

              );


            const arrow =
              button.querySelector(
                ".source-arrow"
              );


            if (!content) {

              return;
            }


            const isOpen =

              content.style.display ===
              "block";


            /* ========================================
               AÇ / KAPAT
            ======================================== */

            content.style.display =

              isOpen
                ? "none"
                : "block";


            /* ========================================
               OK İŞARETİ
            ======================================== */

            if (arrow) {

              arrow.textContent =

                isOpen
                  ? "▼"
                  : "▲";
            }

          };
      }
    );
}
/* ========================================
   ON-DEMAND RESMI YAZI
======================================== */

function openOfficialWriting(message) {

  const raw = message.raw || {};
  const analysis = raw.evrak_analysis || {};
  const entities = analysis.entities || {};

  const ocrMetadata =
    raw.ocr?.input?.metadata ||
    raw.ocr?.parsed_metadata ||
    {};

  /* ========================================
     BELGE ANALIZI KONTROL
  ======================================== */

  if (
    !raw.evrak_analysis ||
    Object.keys(raw.evrak_analysis).length === 0
  ) {

    openModal(
      "Resmi Yazı",
      "RESMİ YAZI",
      `
        <p>
          Resmi yazı oluşturmak için
          önce bir belge analizi yapılmalıdır.
        </p>
      `
    );

    return;
  }


  /* ========================================
     HELPER
  ======================================== */

  function textValue(value) {

    if (!value) {
      return "";
    }

    if (typeof value === "string") {
      return value.trim();
    }

    if (typeof value === "object") {

      return (
        value.value ||
        value.label ||
        value.text ||
        ""
      )
        .toString()
        .trim();
    }

    return String(value).trim();
  }


  /* ========================================
     DEFAULT MUHATAP
  ======================================== */

  const defaultRecipient =
    textValue(
      ocrMetadata.muhatap ||
      entities.muhatap
    );


  /* ========================================
     ÖNERİLEN YAZI TÜRÜ
  ======================================== */

  const suggestedType =
    message.officialWriting?.type ||
    raw.official_writing?.type ||
    "";


  /* ========================================
     FORM MODAL
  ======================================== */

  openModal(
    "Resmi Yazı Oluştur",
    "RESMİ YAZI",
    `
      <div
        style="
          max-width:620px;
          margin:auto;
        "
      >

        <div
          style="
            margin-bottom:24px;
            line-height:1.6;
            color:#bcd0e3;
          "
        >
          Oluşturmak istediğiniz resmi yazının
          türünü ve muhatabını belirleyebilirsiniz.
        </div>


        <!-- YAZI TÜRÜ -->

        <div
          style="
            margin-bottom:20px;
          "
        >

          <label
            for="officialWritingType"
            style="
              display:block;
              margin-bottom:8px;
              font-weight:700;
            "
          >
            Yazı Türü
          </label>


          <select
            id="officialWritingType"
            style="
              width:100%;
              box-sizing:border-box;
              padding:12px 14px;
              border-radius:9px;
              border:1px solid rgba(255,255,255,.15);
              background:#10283d;
              color:#ffffff;
              font-size:14px;
              outline:none;
            "
          >

            <option value="">
              Otomatik Belirle
            </option>

            <option
              value="talep_yazisi"
              ${
                suggestedType === "talep_yazisi"
                  ? "selected"
                  : ""
              }
            >
              Talep Yazısı
            </option>

            <option
              value="cevap_yazisi"
              ${
                suggestedType === "cevap_yazisi"
                  ? "selected"
                  : ""
              }
            >
              Cevap Yazısı
            </option>

            <option
              value="bilgilendirme_yazisi"
              ${
                suggestedType === "bilgilendirme_yazisi"
                  ? "selected"
                  : ""
              }
            >
              Bilgilendirme Yazısı
            </option>

            <option
              value="basvuru_cevabi"
              ${
                suggestedType === "basvuru_cevabi"
                  ? "selected"
                  : ""
              }
            >
              Başvuru Cevabı
            </option>

          </select>

        </div>


        <!-- MUHATAP -->

        <div
          style="
            margin-bottom:24px;
          "
        >

          <label
            for="officialWritingRecipient"
            style="
              display:block;
              margin-bottom:8px;
              font-weight:700;
            "
          >
            Muhatap
          </label>


          <input
            id="officialWritingRecipient"
            type="text"
            value="${escapeHtml(defaultRecipient)}"
            placeholder="Örn: İstanbul Büyükşehir Belediyesi"
            style="
              width:100%;
              box-sizing:border-box;
              padding:12px 14px;
              border-radius:9px;
              border:1px solid rgba(255,255,255,.15);
              background:#10283d;
              color:#ffffff;
              font-size:14px;
              outline:none;
            "
          >


          <div
            style="
              margin-top:7px;
              color:#7896b0;
              font-size:11px;
            "
          >
            Boş bırakırsanız belgede bulunan
            muhatap bilgisi kullanılır.
          </div>

        </div>


        <!-- OLUŞTUR BUTTON -->

        <div
          style="
            display:flex;
            justify-content:flex-end;
          "
        >

          <button
            id="createOfficialWritingBtn"
            type="button"
            class="action-btn primary"
            style="
              min-width:170px;
              padding:11px 18px;
            "
          >
            Resmi Yazı Oluştur
          </button>

        </div>


        <!-- STATUS -->

        <div
          id="officialWritingStatus"
          style="
            display:none;
            margin-top:18px;
            padding:12px;
            border-radius:8px;
            background:rgba(255,255,255,.04);
            color:#bcd0e3;
            font-size:13px;
          "
        >
        </div>

      </div>
    `
  );


  /* ========================================
     ELEMENTLER
  ======================================== */

  const createButton =
    document.getElementById(
      "createOfficialWritingBtn"
    );

  const typeSelect =
    document.getElementById(
      "officialWritingType"
    );

  const recipientInput =
    document.getElementById(
      "officialWritingRecipient"
    );

  const statusElement =
    document.getElementById(
      "officialWritingStatus"
    );


  if (!createButton) {
    return;
  }


  /* ========================================
     CREATE
  ======================================== */

  createButton.onclick =
    async () => {

      const writingType =
        typeSelect?.value ||
        null;

      const recipient =
        recipientInput?.value
          ?.trim() ||
        null;


      createButton.disabled = true;

      createButton.textContent =
        "Oluşturuluyor...";


      if (statusElement) {

        statusElement.style.display =
          "block";

        statusElement.textContent =
          "Resmi yazı hazırlanıyor...";
      }


      try {

        /* ========================================
           BACKEND
        ======================================== */

        const response =
          await apiFetch(
            "/official-writing",
            {
              method: "POST",

              headers: {
                "Content-Type":
                  "application/json"
              },

              body:
                JSON.stringify({

                  evrak_analysis:
                    raw.evrak_analysis,

                  ocr_result:
                    raw.ocr || null,

                  rag_result:
                    raw.rag || null,

                  routing_result:
                    raw.routing || null,

                  writing_type:
                    writingType,

                  recipient:
                    recipient

                })
            }
          );


        if (!response.ok) {
          throw new Error(await apiErrorMessage(response));
        }


        const data =
          await response.json();


        const generated =
          data.official_writing;


        if (
          !generated ||
          !generated.body
        ) {

          throw new Error(
            "Resmi yazı metni oluşturulamadı."
          );
        }


        /* ========================================
           MESSAGE'E KAYDET
        ======================================== */

        message.officialWriting =
          generated;

        message.officialRecipient =
          recipient ||
          defaultRecipient ||
          "";


        if (!message.raw) {
          message.raw = {};
        }


        message.raw.official_writing =
          generated;


        saveHistory();


        /* ========================================
           PREVIEW
        ======================================== */

        showOfficialWritingPreview(
          message,
          message.officialRecipient
        );

      }

      catch (error) {

        console.error(
          "Official writing error:",
          error
        );


        createButton.disabled =
          false;

        createButton.textContent =
          "Resmi Yazı Oluştur";


        if (statusElement) {

          statusElement.style.display =
            "block";

          statusElement.textContent =
            `Hata: ${knownApiErrorMessage(error?.message) || "İşlem tamamlanamadı. Lütfen daha sonra yeniden deneyin."}`;
        }
      }
    };
}


/* ========================================
   RESMI YAZI PREVIEW
======================================== */

function showOfficialWritingPreview(
  message,
  recipientOverride = ""
) {

  const officialWriting =
    message.officialWriting ||
    message.raw?.official_writing;


  if (!officialWriting?.body) {
    return;
  }


  const raw =
    message.raw || {};

  const analysis =
    raw.evrak_analysis || {};

  const entities =
    analysis.entities || {};

  const routing =
    raw.routing || {};

  const ocrMetadata =
    raw.ocr?.input?.metadata ||
    raw.ocr?.parsed_metadata ||
    {};


  /* ========================================
     HELPER
  ======================================== */

  function textValue(value) {

    if (!value) {
      return "";
    }

    if (typeof value === "string") {
      return value.trim();
    }

    if (typeof value === "object") {

      return (
        value.value ||
        value.label ||
        value.text ||
        ""
      )
        .toString()
        .trim();
    }

    return String(value).trim();
  }


  /* ========================================
     SUBJECT
  ======================================== */

  const subject =
    textValue(
      officialWriting.subject
    ) ||
    textValue(
      analysis.topic
    ) ||
    "Konu belirtilmedi";


  /* ========================================
     SAYI
  ======================================== */

  const rawSayi =
    textValue(
      ocrMetadata.sayi ||
      entities.sayi
    );


  const sayi =
    /\d/.test(rawSayi)
      ? rawSayi
      : "";


  /* ========================================
     TARİH
  ======================================== */

  const tarih =
    textValue(
      ocrMetadata.tarih ||
      entities.tarih
    );


  /* ========================================
     MUHATAP
  ======================================== */

  let recipient =
    textValue(
      recipientOverride ||
      message.officialRecipient ||
      ocrMetadata.muhatap ||
      entities.muhatap
    );


  /* ========================================
     BODY
  ======================================== */

  let body =
    textValue(
      officialWriting.body
    );


  /*
    Eğer muhatap body içinde
    "dikkatine" olarak geldiyse ayır.
  */

  if (
    !recipient &&
    body
  ) {

    const paragraphs =
      body
        .split(/\n\s*\n/)
        .map(
          item =>
            item.trim()
        )
        .filter(Boolean);


    if (
      paragraphs.length > 0 &&
      /\bdikkatine[;:.]?\s*$/i.test(
        paragraphs[0]
      )
    ) {

      recipient =
        paragraphs[0]
          .replace(
            /[;:.]\s*$/,
            ""
          )
          .trim();


      body =
        paragraphs
          .slice(1)
          .join("\n\n")
          .trim();
    }
  }


  /* ========================================
     ROUTING
  ======================================== */

  const selectedDepartment =
    textValue(
      routing.selected_department ||
      routing.recommended_unit
    );


  /* ========================================
     TYPE
  ======================================== */

  const typeLabels = {

    cevap_yazisi:
      "Cevap Yazısı",

    talep_yazisi:
      "Talep Yazısı",

    bilgilendirme_yazisi:
      "Bilgilendirme Yazısı",

    basvuru_cevabi:
      "Başvuru Cevabı"

  };


  const typeText =
    typeLabels[
      officialWriting.type
    ] ||
    officialWriting.type ||
    "Belirtilmedi";


  /* ========================================
     CONFIDENCE
  ======================================== */

  const confidence =
    officialWriting.confidence != null

      ? `%${Math.round(
          officialWriting.confidence *
          100
        )}`

      : "-";


  /* ========================================
     PREVIEW
  ======================================== */

  openModal(
    subject,
    "RESMİ YAZI",
    `
      <div
        style="
          max-width:760px;
          margin:auto;
        "
      >

        <!-- BAŞLIK -->

        <div
          style="
            text-align:center;
            font-weight:700;
            font-size:16px;
            margin-bottom:30px;
          "
        >
          RESMÎ YAZI TASLAĞI
        </div>


        <!-- SAYI -->

        ${
          sayi
            ? `
              <div
                style="
                  margin-bottom:10px;
                "
              >
                <strong>Sayı:</strong>
                ${escapeHtml(sayi)}
              </div>
            `
            : ""
        }


        <!-- TARİH -->

        ${
          tarih
            ? `
              <div
                style="
                  margin-bottom:10px;
                "
              >
                <strong>Tarih:</strong>
                ${escapeHtml(tarih)}
              </div>
            `
            : ""
        }


        <!-- KONU -->

        <div
          style="
            margin-bottom:10px;
          "
        >
          <strong>Konu:</strong>

          ${escapeHtml(subject)}
        </div>


        <!-- MUHATAP -->

        ${
          recipient
            ? `
              <div
                style="
                  margin-top:34px;
                  margin-bottom:30px;
                  text-align:center;
                "
              >

                <div
                  style="
                    font-size:12px;
                    color:#8fa9c2;
                    margin-bottom:7px;
                    font-weight:700;
                  "
                >
                  MUHATAP
                </div>


                <div
                  style="
                    font-weight:700;
                    font-size:15px;
                    line-height:1.5;
                  "
                >
                  ${escapeHtml(recipient)}
                </div>

              </div>
            `
            : ""
        }


        <!-- BODY -->

        <div
          style="
            white-space:pre-wrap;
            line-height:1.85;
            margin-top:30px;
          "
        >
          ${escapeHtml(body)}
        </div>


        <!-- META -->

        <div
          style="
            border-top:
              1px solid rgba(
                255,
                255,
                255,
                .12
              );

            margin-top:38px;

            padding-top:18px;

            color:#8fa9c2;

            font-size:12px;
          "
        >

          <div>

            <strong>
              Yazı Türü:
            </strong>

            ${escapeHtml(typeText)}

          </div>


          ${
            selectedDepartment
              ? `
                <div
                  style="
                    margin-top:6px;
                  "
                >

                  <strong>
                    Yönlendirilen Birim:
                  </strong>

                  ${escapeHtml(
                    selectedDepartment
                  )}

                </div>
              `
              : ""
          }


          <div
            style="
              margin-top:6px;
            "
          >

            <strong>
              Güven:
            </strong>

            ${escapeHtml(confidence)}

          </div>

        </div>


        <!-- BUTTONS -->

        <div
          style="
            margin-top:26px;
            display:flex;
            gap:10px;
            justify-content:flex-end;
            flex-wrap:wrap;
          "
        >


          <button
            id="editOfficialWritingBtn"
            class="action-btn"
            type="button"
          >
            Yeniden Oluştur
          </button>


          <button
            id="downloadOfficialPdfBtn"
            class="action-btn primary"
            type="button"
          >
            PDF Olarak İndir
          </button>


        </div>

      </div>
    `
  );


  /* ========================================
     PDF
  ======================================== */

  const pdfButton =
    document.getElementById(
      "downloadOfficialPdfBtn"
    );


  if (pdfButton) {

    pdfButton.onclick =
      () => {

        downloadOfficialWritingPdf({

          subject:
            subject,

          sayi:
            sayi,

          tarih:
            tarih,

          recipient:
            recipient,

          body:
            body,

          typeText:
            typeText

        });

      };
  }


  /* ========================================
     YENIDEN OLUŞTUR
  ======================================== */

  const editButton =
    document.getElementById(
      "editOfficialWritingBtn"
    );


  if (editButton) {

    editButton.onclick =
      () => {

        openOfficialWriting(
          message
        );

      };
  }
}

/* ========================================
   DOWNLOAD RESMI YAZI PDF
======================================== */
function downloadOfficialWritingPdf(
  data
) {

  const {
    subject,
    sayi,
    tarih,
    recipient,
    body,
    typeText
  } = data;


  if (
    typeof html2pdf ===
    "undefined"
  ) {

    alert(
      "PDF kütüphanesi yüklenemedi."
    );

    return;
  }


  const pdfContent =
    document.createElement(
      "div"
    );


  pdfContent.innerHTML = `

    <div
      style="
        box-sizing:border-box;
        width:190mm;
        padding:
          14mm
          16mm
          16mm
          16mm;

        background:#ffffff;
        color:#111111;

        font-family:
          Arial,
          Helvetica,
          sans-serif;

        font-size:11pt;
        line-height:1.7;
      "
    >


      <!-- BAŞLIK -->

      <div
        style="
          text-align:center;
          font-size:14pt;
          font-weight:700;
          margin-bottom:28px;
        "
      >
        RESMÎ YAZI TASLAĞI
      </div>


      <!-- SAYI + TARİH -->

      ${
        sayi || tarih
          ? `
            <div
              style="
                display:flex;
                justify-content:space-between;
                align-items:flex-start;
                margin-bottom:12px;
              "
            >

              <div>
                ${
                  sayi
                    ? `
                      <strong>Sayı:</strong>
                      ${escapeHtml(sayi)}
                    `
                    : ""
                }
              </div>


              <div
                style="
                  text-align:right;
                "
              >
                ${
                  tarih
                    ? escapeHtml(tarih)
                    : ""
                }
              </div>

            </div>
          `
          : ""
      }


      <!-- KONU -->

      <div
        style="
          margin-top:8px;
          margin-bottom:28px;
        "
      >

        <strong>
          Konu:
        </strong>

        ${escapeHtml(
          subject
        )}

      </div>


      <!-- MUHATAP -->

      ${
        recipient
          ? `
            <div
              style="
                text-align:center;
                font-weight:700;
                font-size:11.5pt;
                line-height:1.5;

                margin:
                  34px
                  20px
                  32px
                  20px;
              "
            >

              ${escapeHtml(
                recipient
              )}

            </div>
          `
          : ""
      }


      <!-- METİN -->

      <div
        style="
          white-space:pre-wrap;
          text-align:justify;
          line-height:1.8;
          margin-top:20px;
        "
      >

        ${escapeHtml(
          body
        )}

      </div>


      <!-- ALT BİLGİ -->

      <div
        style="
          margin-top:46px;
          padding-top:10px;

          border-top:
            1px solid #dddddd;

          font-size:8.5pt;
          color:#666666;
        "
      >

        Bu belge BİLTEK tarafından
        oluşturulmuş bir resmî yazı
        taslağıdır.

        ${
          typeText
            ? `
              <span>
                • Yazı Türü:
                ${escapeHtml(
                  typeText
                )}
              </span>
            `
            : ""
        }

      </div>


    </div>
  `;


  const safeName =
    (
      subject ||
      "resmi-yazi"
    )

      .replace(
        /[\\/:*?"<>|]/g,
        ""
      )

      .trim()

      .slice(
        0,
        60
      );


  const options = {

    margin:
      10,

    filename:
      `${safeName || "resmi-yazi"}.pdf`,

    image: {

      type:
        "jpeg",

      quality:
        0.98

    },

    html2canvas: {

      scale:
        2,

      useCORS:
        true,

      backgroundColor:
        "#ffffff"

    },

    jsPDF: {

      unit:
        "mm",

      format:
        "a4",

      orientation:
        "portrait"

    }

  };


  html2pdf()

    .set(
      options
    )

    .from(
      pdfContent
    )

    .save();
}
/* ========================================
   EXPERT TECHNICAL DETAILS
======================================== */

function openDetails(
  raw
) {

  const sections = [

    [
      "Belge Analizi",
      raw.evrak_analysis
    ],

    [
      "Sınıflandırma",
      raw.classification
    ],

    [
      "Mevzuat",
      raw.rag
    ],

    [
      "Yönlendirme",
      raw.routing
    ],

    [
      "Doğrulama",
      raw.validation
    ],

    [
      "Performans",
      raw.timing
    ]

  ].filter(
    ([name, value]) =>
      value
  );


  const html =
    sections
      .map(
        ([name, value]) => `

          <div class="source-item">

            <strong>
              ${escapeHtml(name)}
            </strong>

            <pre
              style="
                white-space:pre-wrap;
                color:#bcd0e3;
                font-size:12px;
                overflow:auto;
              "
            >${escapeHtml(
              JSON.stringify(
                value,
                null,
                2
              )
            )}</pre>

          </div>
        `
      )
      .join("");


  openModal(

    "Teknik Detaylar",

    "UZMAN MODU",

    html ||

    `
      <p>
        Teknik detay bulunamadı.
      </p>
    `
  );
}


/* ========================================
   3D AGENT OFFICE TAB & SSE TELEMETRY
======================================== */

const office3dTabBtn =
  document.getElementById("office3dTabBtn");

const office3dView =
  document.getElementById("office3dView");

const office3dFrame =
  document.getElementById("office-3d-frame");

const chatStageEl =
  document.querySelector(".chat-stage");

const composerWrapEl =
  document.querySelector(".composer-wrap");

let isOffice3dOpen = false;


function setOffice3dOpen(open) {

  isOffice3dOpen = Boolean(open);

  if (
    !office3dView ||
    !chatStageEl ||
    !composerWrapEl
  ) {
    return;
  }

  chatStageEl.classList.toggle(
    "hidden",
    isOffice3dOpen
  );

  composerWrapEl.classList.toggle(
    "hidden",
    isOffice3dOpen
  );

  office3dView.classList.toggle(
    "hidden",
    !isOffice3dOpen
  );

  if (office3dTabBtn) {
    office3dTabBtn.textContent =
      isOffice3dOpen
        ? "💬 Sohbete Dön"
        : "🏢 3D Ajan Ofisi";
  }
}


function closeOffice3dView() {

  if (isOffice3dOpen) {
    setOffice3dOpen(false);
  }
}


if (office3dTabBtn) {

  office3dTabBtn.onclick = () => {
    setOffice3dOpen(!isOffice3dOpen);
  };
}


function connectAgentTelemetryEvents(
  baseUrl = API_BASE,
  triedFallback = false
) {

  if (typeof EventSource === "undefined") {
    return;
  }

  try {

    const source = new EventSource(
      `${baseUrl}/events`
    );

    source.onmessage = event => {

      if (!event.data) {
        return;
      }

      try {

        const payload = JSON.parse(
          event.data
        );
        if (activeRequest && payload.client_request_id === activeRequest.id) {
          const progress = document.getElementById("requestProgress");
          const statuses = { working: "Çalışıyor", done: "Tamamlandı", skipped: "Atlandı", error: "Hata", fallback: "Kısmi sonuç" };
          if (progress && statuses[payload.status] && typeof payload.task === "string") {
            progress.textContent = `${statuses[payload.status]} · ${payload.task}`;
          }
        }

        office3dFrame?.contentWindow?.postMessage(
          {
            type: "BILTEK_AGENT_EVENT",
            payload: payload
          },
          "*"
        );
      } catch {
        // Ignore malformed event
      }
    };

    source.onerror = () => {

      if (!triedFallback) {
        source.close();
        connectAgentTelemetryEvents(
          FALLBACK_API_BASE,
          true
        );
      }
    };
  } catch {
    // Ignore SSE init errors
  }
}


/* ========================================
   INITIALIZE
======================================== */

renderHistory();

updateModeUI();

connectAgentTelemetryEvents();
