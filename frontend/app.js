const API_BASE = `${location.protocol === "https:" ? "https:" : "http:"}//${location.hostname || "127.0.0.1"}:8000`;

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
  setOffice3dOpen(false);

  currentConversationId = id;

  const conversation =
    currentConversation();

  if (!conversation) {
    return;
  }

  currentMode =
    conversation.mode ||
    "citizen";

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

        renderAssistantMessage(
          message
        );
      }
    }
  );

  scrollToBottom();
}


function newConversation() {
  setOffice3dOpen(false);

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

// The embedded office accepts agent IDs, not the stream's stage names.
const officeStages = {
  ocr: ["ocr", "Belge okunuyor"],
  classification: ["classification_agent", "Belge sınıflandırılıyor"],
  analysis: ["evrak_analiz", "Belge analiz ediliyor"],
  rag: ["mevzuat_rag", "Mevzuat araştırılıyor ve yanıt hazırlanıyor"],
  routing: ["birim_yonlendirme", "İlgili birim belirleniyor"],
  validation: ["dogrulama_agent", "Son kontroller yapılıyor"],
  writing: ["resmi_yazi", "Resmi yazı hazırlanıyor"]
};
const officeFrame = document.getElementById("office-3d-frame");
let officeReady = false;
let officeObserver;
const officePending = [];

function sendOfficeEvent(payload) {
  if (!officeReady) {
    officePending.push(payload);
    return;
  }
  officeFrame.contentWindow.postMessage(
    { type: "BILTEK_AGENT_EVENT", payload }, location.origin
  );
}

officeFrame.addEventListener("load", () => {
  officeReady = false;
  officeObserver?.disconnect();
  const doc = officeFrame.contentDocument;
  if (!doc || !doc.getElementById("root")) return;
  // The scene loads its models asynchronously after the iframe loads.
  function checkScene() {
    if (!doc.querySelector("canvas") || doc.querySelector('#root [role="status"], #root [role="alert"]')) return;
    officeObserver.disconnect();
    officeReady = true;
    officePending.splice(0).forEach(sendOfficeEvent);
  }
  officeObserver = new MutationObserver(checkScene);
  officeObserver.observe(doc.body, { childList: true, subtree: true });
  checkScene();
});

function startOfficeRun(request, stage) {
  if (!officeReady && !activeRequest) officePending.length = 0;
  request.pipelineId = uid();
  sendOfficeEvent({ pipeline_id: request.pipelineId, agent: "orchestrator",
    status: "delegating", task: "İşlem koordine ediliyor" });
  updateOfficeStage(request, stage);
}

function updateOfficeStage(request, stage) {
  if (!Object.hasOwn(officeStages, stage) || request.stage === stage) return;
  const pipeline_id = request.pipelineId;
  if (request.stage) {
    sendOfficeEvent({ pipeline_id, agent: officeStages[request.stage][0],
      status: "done", task: "Aşama tamamlandı" });
  }
  request.stage = stage;
  const [agent, task] = officeStages[stage];
  sendOfficeEvent({ pipeline_id, agent, task, status: "working" });
}

function finishOfficeRun(request, cancelled = false) {
  if (!request.pipelineId) return;
  const pipeline_id = request.pipelineId;
  if (!cancelled) {
    sendOfficeEvent({ pipeline_id, agent: officeStages[request.stage][0],
      status: "done", task: "Aşama tamamlandı" });
  }
  sendOfficeEvent({ pipeline_id, agent: "orchestrator",
    status: cancelled ? "cancelled" : "done",
    task: cancelled ? "İşlem durduruldu" : "İşlem tamamlandı" });
  request.pipelineId = null;
}

function setOffice3dOpen(open) {
  const view = document.getElementById("office3dView");
  const button = document.getElementById("office3dTabBtn");
  const frame = document.getElementById("office-3d-frame");
  document.querySelector(".chat-stage").classList.toggle("hidden", open);
  document.querySelector(".composer-wrap").classList.toggle("hidden", open);
  view.classList.toggle("hidden", !open);
  button.setAttribute("aria-expanded", String(open));
  button.textContent = open ? "💬 Sohbete Dön" : "🏢 3D Ajan Ofisi";
  if (open && !frame.hasAttribute("src")) frame.src = frame.dataset.src;
  els.sidebar.classList.remove("open");
}

document.getElementById("office3dTabBtn").onclick = () => {
  setOffice3dOpen(document.getElementById("office3dView").classList.contains("hidden"));
};

els.newChatBtn.onclick =
  newConversation;


els.clearHistoryBtn.onclick =
  () => {

    conversations = [];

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

document.getElementById("attachBtn").onclick = () => els.fileInput.click();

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

    els.fileInput.value = "";

    updateAttachment();
  };


function updateAttachment() {

  if (!selectedFile) {

    els.attachmentPreview
      .classList
      .add("hidden");

    return;
  }

  els.attachmentPreview.querySelector(".file-icon").textContent =
    selectedFile.name.split(".").pop().toUpperCase().slice(0, 4);
  els.fileName.textContent =
    selectedFile.name;

  els.fileSize.textContent =
    `${(
      selectedFile.size / 1024
    ).toFixed(1)} KB`;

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


function setActiveRequest(request) {
  activeRequest = request;
  const label = request ? "Yanıtı durdur" : "Gönder";
  els.sendBtn.classList.toggle("is-stopping", Boolean(request));
  els.sendBtn.textContent = request ? "" : "➜";
  els.sendBtn.title = label;
  els.sendBtn.setAttribute("aria-label", label);
}

function stopAnswer() {
  const request = activeRequest;
  if (!request) return;
  finishOfficeRun(request, true);
  setActiveRequest(null);
  request.controller.abort();
  request.row?.remove();

  const message = request.message || {
    id: uid(), role: "assistant", mode: request.mode, createdAt: Date.now()
  };
  const partial = message.text?.trim();
  message.text = partial ? partial + "\n\nYanıt durduruldu." : "İşlem durduruldu.";
  message.raw = {};
  message.sources = [];
  message.officialWriting = null;
  request.conversation.messages.push(message);
  if (currentConversation() === request.conversation) {
    renderAssistantMessage(message);
    els.messageInput.focus();
  }
  saveHistory();
}

els.sendBtn.onclick = () => activeRequest ? stopAnswer() : sendMessage();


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

  if (message.fileName) {
    const file = document.createElement("div");
    file.className = "sent-file";
    const type = document.createElement("span");
    type.className = "file-icon";
    type.textContent = message.fileName.match(/\.(pdf|png|jpe?g)$/i)?.[1].toUpperCase() || "DOC";
    const name = document.createElement("bdi");
    name.textContent = message.fileName;
    file.append(type, name);
    row.append(file);
  }

  if (message.text || !message.fileName) {
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubble.dir = "auto";
    bubble.textContent = message.text || "Belge gönderildi";
    row.append(bubble);
  }

  els.messages.appendChild(
    row
  );
}


/* ========================================
   ASSISTANT MESSAGE
======================================== */

function formatExpertAnswer(row, message) {
  if (message.mode !== "expert" || !message.text) return;
  const headings = new Map([
    ["ÖZET", "Özet"], ["YASAL DAYANAK", "Yasal dayanak"],
    ["HUKUKİ DAYANAK", "Hukuki dayanak"], ["DETAYLAR", "Detaylar"],
    ["HUKUKİ ANALİZ", "Hukuki analiz"], ["SONUÇ", "Sonuç"],
    ["SONUÇ VE KANAAT", "Sonuç ve kanaat"],
    ["BELGE DEĞERLENDİRMESİ", "Belge değerlendirmesi"],
    ["ÖNEMLİ NOKTALAR", "Önemli noktalar"],
    ["İLGİLİ BİRİM", "İlgili birim"], ["SAYFA ÖZETLERİ", "Sayfa özetleri"],
    ["KONU", "Konu"], ["AMAÇ", "Amaç"], ["MEVZUAT ANALİZİ", "Mevzuat analizi"]
  ]);
  const report = document.createElement("div");
  report.className = "legal-report";
  const analysisHeadings = new Set([
    "ÖZET", "YASAL DAYANAK", "HUKUKİ DAYANAK", "DETAYLAR",
    "HUKUKİ ANALİZ", "SONUÇ", "SONUÇ VE KANAAT"
  ]);
  let analysisGroup = null;
  let subCount = 0;
  let section = report;
  let count = 0;
  let list;
  for (const raw of message.text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const key = line.replace(/^(?:#{1,6}\s*)?(?:\d+[.)]\s*)?/, "")
      .replace(/\*\*/g, "").split(":")[0].trim().toLocaleUpperCase("tr-TR");
    let body = line;
    if (headings.has(key)) {
      if (!analysisHeadings.has(key)) analysisGroup = null;
      const parent = analysisGroup || report;
      section = document.createElement("section");
      if (key.startsWith("SONUÇ")) section.className = "legal-conclusion";
      const title = document.createElement(analysisGroup ? "h4" : "h3");
      title.dataset.number = analysisGroup
        ? count + "." + (++subCount)
        : String(++count).padStart(2, "0");
      title.textContent = headings.get(key);
      parent.append(section);
      if (key === "SAYFA ÖZETLERİ") {
        const details = document.createElement("details");
        const summary = document.createElement("summary");
        details.open = true;
        summary.dataset.number = title.dataset.number;
        summary.textContent = title.textContent;
        details.append(summary);
        section.append(details);
        section = details;
      } else {
        section.append(title);
        if (key === "MEVZUAT ANALİZİ") {
          section.className = "legal-analysis";
          analysisGroup = section;
          subCount = 0;
        }
      }
      list = null;
      body = line.includes(":") ? line.replace(/^[^:]+:(?:\*\*)?\s*/, "") : "";
      if (!body) continue;
    }
    if (section.tagName === "DETAILS" && list && raw.startsWith("  • ")) {
      const point = document.createElement("p");
      point.textContent = line;
      list.lastElementChild.append(point);
      continue;
    }
    const bullet = /^[-•*]\s+/.test(body);
    if (!bullet) list = null;
    if (bullet && !list) {
      list = document.createElement("ul");
      section.append(list);
    }
    const item = document.createElement(bullet ? "li" : "p");
    const note = body.startsWith("⚠");
    const content = body.replace(/^[-•*]\s+/, "");
    const label = bullet && !content.includes("**") && content.match(/^([^:]{1,45}:)\s+/);
    const parts = label ? ["", label[1], content.slice(label[1].length)] : content.split(/\*\*(.+?)\*\*/g);
    parts.forEach((part, index) => {
      if (index % 2 === 0) item.append(part);
      else {
        const strong = document.createElement("strong");
        strong.textContent = part;
        item.append(strong);
      }
    });
    if (note) {
      item.className = "legal-note";
      section = analysisGroup || report;
      section.append(item);
    } else (list || section).append(item);
  }
  if (!count) return;
  const pageList = report.querySelector("details");
  if (pageList) {
    const total = pageList.querySelectorAll("li").length;
    pageList.querySelector("summary").append(" (" + total + ")");
  }
  row.querySelector(".answer-text").replaceChildren(report);
}

function restoreExpertReport(message) {
  const data = message.raw;
  if (message.mode !== "expert" || !data?.evrak_analysis || data.route === "question") {
    return message;
  }
  // Rebuild older document views without changing the stored response or re-uploading.
  const sections = data.evrak_analysis.key_information?.page_summaries;
  if (!Array.isArray(sections) || !sections.length) return message;
  return { ...message, text: extractAnswer(data, message.mode) };
}

function renderAssistantMessage(
  message,
  live = false
) {
  if (!live) message = restoreExpertReport(message);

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
      ? "UZMAN DEĞERLENDİRMESİ"
      : "BİLTEK YANITI";

  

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

       <div class="answer-actions" style="display: ${live ? 'none' : 'flex'};">

       <button
            class="action-btn tts-btn"
            type="button"
          >
            🔊 Dinle
          </button>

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


        </div>

      </div>

    </div>
  `;

  row
    .querySelector(".answer-text")
    .textContent =
      message.text || "";

  if (!live) formatExpertAnswer(row, message);
  const ttsButton = row.querySelector(".tts-btn");
  if (ttsButton) {
    ttsButton.onclick = () => {
      const textToRead = message.mode === "expert" ? message.text : row.querySelector(".answer-text").textContent;
      playEdgeTTS(ttsButton, textToRead);
    };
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

function updatePendingStatus(answer, status) {
  let label = answer.querySelector(".pending-label");
  if (!label) {
    answer.innerHTML = '<span class="thinking" role="status"><span class="pending-label"></span><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span></span>';
    label = answer.querySelector(".pending-label");
  }
  label.textContent = status.replace(/(?:\.{3}|…)\s*$/, "");
}

function renderPendingAnswer(request, status) {
  request.message = {
    id: uid(),
    role: "assistant",
    text: "",
    mode: request.mode,
    sources: [],
    raw: {},
    createdAt: Date.now()
  };
  request.row = renderAssistantMessage(request.message, true);
  updatePendingStatus(request.row.querySelector(".answer-text"), status);
  scrollToBottom();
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

  // Question → RAG
  if (
    data.route === "question" &&
    data.rag?.answer
  ) {
    return data.rag.answer;
  }

  // Expert mode
  if (mode === "expert") {

    const analysis =
      data.evrak_analysis || {};

    const rag =
      data.rag || {};

    const routing =
      data.routing || {};

    const parts = [];


    const pageCount = data.document_info?.page_count;
    if (Number.isInteger(pageCount) && pageCount > 1) {
      parts.push("İşlenen sayfa sayısı: " + pageCount);
    }

    if (analysis.summary) {

      parts.push(
        `BELGE DEĞERLENDİRMESİ\n${analysis.summary}`
      );
    }


    if (analysis.topic) {

      const topic =
        typeof analysis.topic === "object"
          ? analysis.topic.value ||
            analysis.topic.label ||
            JSON.stringify(analysis.topic)
          : analysis.topic;

      parts.push(
        `KONU\n${topic}`
      );
    }


    if (analysis.purpose) {

      const purpose =
        typeof analysis.purpose === "object"
          ? analysis.purpose.value ||
            analysis.purpose.label ||
            JSON.stringify(analysis.purpose)
          : analysis.purpose;

      parts.push(
        `AMAÇ\n${purpose}`
      );
    }


    const points = analysis.important_points;
    if (Array.isArray(points) && points.length) {
      parts.push("ÖNEMLİ NOKTALAR\n" + points.map(point => "- " + point).join("\n"));
    }

    if (rag.answer?.trim()) {

      parts.push(
        `MEVZUAT ANALİZİ\n${rag.answer}`
      );
    } else if (data.rag && analysis.summary) {
      parts.push("MEVZUAT ANALİZİ\nBu yanıt için ayrı bir mevzuat değerlendirmesi alınamadı.");
    }

    const summaries = analysis.key_information?.page_summaries;
    if (Array.isArray(summaries) && summaries.length) {
      const pagePoints = analysis.key_information.page_points;
      const sections = summaries.map((note, index) => {
        const points = pagePoints?.[index];
        const lines = ["- " + String(note).replace(/\s+/g, " ")];
        if (Array.isArray(points)) {
          for (const point of points) lines.push("  • " + String(point).replace(/\s+/g, " "));
        }
        return lines.join("\n");
      });
      parts.push("SAYFA ÖZETLERİ\n" + sections.join("\n"));
    }

    if (
      routing.selected_department
    ) {

      let departmentText =
        `İLGİLİ BİRİM\n${routing.selected_department}`;

      if (routing.reason) {

        departmentText +=
          `\n${routing.reason}`;
      }

      parts.push(
        departmentText
      );
    }


    if (parts.length > 0) {

      return parts.join(
        "\n\n"
      );
    }


    return "Analiz tamamlandı.";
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

  if (!data) {
    return [];
  }

  if (
    Array.isArray(
      data.rag?.sources
    )
  ) {

    return data.rag.sources;
  }

  return [];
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
function speakText(text) {
  if (!("speechSynthesis" in window)) return;

  window.speechSynthesis.cancel();

  const message = new SpeechSynthesisUtterance(text);

  message.lang = "tr-TR";
  message.rate = 0.92;
  message.pitch = 1;
  message.volume = 1;

  const voices = window.speechSynthesis.getVoices();

  const turkishVoice = voices.find(
    voice =>
      voice.lang &&
      voice.lang.toLowerCase().startsWith("tr")
  );

  if (turkishVoice) {
    message.voice = turkishVoice;
  }

  window.speechSynthesis.speak(message);
}

/* ========================================
   SEND MESSAGE
======================================== */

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


  /* ========================================
     BILTEK GREETING
  ======================================== */

  if (
    !selectedFile &&
    text.toLowerCase() === "merhaba"
  ) {

    const reply =
      "Merhaba BİLTEK size nasıl yardımcı olabilir?";

    const conversation =
      ensureConversation(text);

    const userMessage = {
      id: uid(),
      role: "user",
      text: text
    };

    conversation.messages.push(
      userMessage
    );

    renderUserMessage(
      userMessage
    );

    const assistantMessage = {
      id: uid(),
      role: "assistant",
      text: reply,
      mode: currentMode,
      sources: []
    };

    conversation.messages.push(
      assistantMessage
    );

    renderAssistantMessage(
      assistantMessage
    );

    conversation.updatedAt =
      Date.now();

    saveHistory();

    els.messageInput.value = "";

    autoResize();


    return;
  }





  const conversation =
    ensureConversation(

      text ||

      selectedFile?.name ||

      "Belge Analizi"
    );


  const request = { controller: new AbortController(), conversation, mode: currentMode };
  const { signal } = request.controller;

  conversation.mode =
    currentMode;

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


  const fileForRequest =
    selectedFile;


  selectedFile =
    null;


  els.fileInput.value =
    "";


  updateAttachment();


  try {

    startOfficeRun(request, fileForRequest ? "ocr" : "rag");
    setActiveRequest(request);
    renderPendingAnswer(request, fileForRequest ? "Belge okunuyor..." : "Yanıt hazırlanıyor...");
    const streamed = fileForRequest
      ? await tryStreamingDocument(fileForRequest, text, request.mode, conversation, request)
      : await tryStreamingQuestion(text, conversation, request);
    if (streamed || signal.aborted) return;

    /* ========================================
       NORMAL /PROCESS
    ======================================== */

    const form =
  new FormData();

form.append(
  "mode",
  currentMode
);

if (text) {
  form.append(
    "question",
    text
  );
}


    if (fileForRequest) {

      form.append(
        "file",
        fileForRequest
      );
    }


    const response =
      await fetch(
        `${API_BASE}/process`,
        {
          signal,
          method: "POST",
          body: form
        }
      );


    if (!response.ok) {

      const detail =
        await response.text();


      throw new Error(

        detail ||

        `HTTP ${response.status}`
      );
    }


    const data =
      await response.json();

    if (signal.aborted) return;
    request.row?.remove();


    let answer =
      extractAnswer(data, request.mode);


    if (
      request.mode ===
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
        request.mode,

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


    renderAssistantMessage(
      assistantMessage
    );


    saveHistory();

  }

  catch (error) {
    if (signal.aborted) return;
    finishOfficeRun(request, true);
    request.row?.remove();


    const errorMessage = {

      id: uid(),

      role:
        "assistant",

      mode:
        currentMode,

      text:
        `İşlem sırasında bir hata oluştu.\n${error.message}`,

      sources: [],

      raw: {},

      createdAt:
        Date.now()
    };


    conversation.messages.push(
      errorMessage
    );


    renderAssistantMessage(
      errorMessage
    );


    saveHistory();

  }

  finally {

    if (activeRequest === request) {
      finishOfficeRun(request);
      setActiveRequest(null);
      scrollToBottom();
    }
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
  conversation,
  request
) {
  const { signal } = request.controller;

  const { row, message: assistantMessage } = request;
  const answerElement = row.querySelector(".answer-text");

  let response;

  try {

    response =
      await fetch(
        `${API_BASE}/chat/stream`,
        {
          method: "POST",
          signal,

          headers: {
            "Content-Type":
              "application/json"
          },

          body: JSON.stringify({
            text: text,
            mode: currentMode
          })
        }
      );

  } catch (error) {
    if (signal.aborted) return true;

    return false;
  }


  if (signal.aborted) return true;
  if (
    !response.ok ||
    !response.body
  ) {


    return false;
  }


  const reader =
    response.body.getReader();


  const decoder =
    new TextDecoder();


  let completeText = "";

  let carry = "";

  while (true) {
    const { value, done } = await reader.read();
    if (signal.aborted) return true;
    carry += decoder.decode(value, { stream: !done });
    const lines = carry.split("\n");
    carry = done ? "" : lines.pop();

    for (const line of lines) {
      if (!line.startsWith("data:")) continue;
      const payload = line.slice(5).trim();
      if (!payload || payload === "[DONE]") continue;

      let event;
      try {
        event = JSON.parse(payload);
      } catch {
        throw new Error("Sunucudan geçersiz yanıt verisi geldi.");
      }
      if (event.type === "error") {
        throw new Error(event.detail || event.text || "Yanıt akışı kesildi.");
      }
      if (Array.isArray(event.sources)) assistantMessage.sources = event.sources;
      if (event.type && event.type !== "token") continue;
      const token = event.token ?? event.content ?? event.text;
      if (typeof token !== "string" || !token) continue;

      completeText += token;
      if (!assistantMessage.text && !token.trim()) continue;
      assistantMessage.text = completeText;
      answerElement.textContent = request.mode === "citizen"
        ? simpleCitizenText(completeText)
        : completeText;
      scrollToBottom();
    }
    if (done) break;
  }

  if (!completeText.trim()) {
    throw new Error("Sunucu yanıt metni göndermeden akışı sonlandırdı.");
  }

  assistantMessage.text =
    currentMode === "citizen"
      ? simpleCitizenText(
          completeText
        )
      : completeText;


  formatExpertAnswer(row, assistantMessage);
  conversation.messages.push(
    assistantMessage
  );


  conversation.updatedAt =
    Date.now();


  saveHistory();


  const actionsEl =
    row.querySelector(
      ".answer-actions"
    );


  if (actionsEl) {

    actionsEl.style.display =
      "flex";
  }


  return true;
}

/* ========================================
   DOCUMENT + QUESTION STREAMING
======================================== */

async function tryStreamingDocument(
  file,
  text,
  mode,
  conversation,
  request
) {
  const { signal } = request.controller;

  let response;

  try {

    const formData =
      new FormData();

    formData.append(
      "file",
      file
    );

    formData.append(
      "question",
      text || ""
    );

    formData.append(
      "mode",
      mode || "citizen"
    );


    response =
      await fetch(
        `${API_BASE}/process/stream`,
        {
          method: "POST",
          signal,
          body: formData
        }
      );

  } catch (error) {
    if (signal.aborted) return true;
    console.error(
      "Document streaming connection error:",
      error
    );

    return false;
  }


  if (signal.aborted) return true;
  if (
    !response.ok ||
    !response.body
  ) {

    console.error(
      "Document streaming unavailable:",
      response.status
    );

    return false;
  }


  const { row, message: assistantMessage } = request;
  const answerElement = row.querySelector(".answer-text");

  const reader =
    response.body.getReader();


  const decoder =
    new TextDecoder(
      "utf-8"
    );


  let completeText = "";

  let carry = "";
  let firstToken = true;

  let finalResult = null;


  while (true) {

    const {
      value,
      done
    } =
      await reader.read();
    if (signal.aborted) return true;


    if (done) {
      break;
    }


    carry +=
      decoder.decode(
        value,
        {
          stream: true
        }
      );


    const events =
      carry.split(
        "\n\n"
      );


    carry =
      events.pop() || "";


    for (
      const event
      of events
    ) {

      const lines =
        event.split("\n");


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


        let parsed;


        try {

          parsed =
            JSON.parse(
              payload
            );

        } catch (error) {

          console.warn(
            "Invalid SSE payload:",
            payload
          );

          continue;
        }


        /* ========================================
           ERROR
        ======================================== */

        if (
          parsed.type === "error"
        ) {

          throw new Error(
            parsed.detail ||
            parsed.text ||
            "Streaming hatası"
          );
        }


        /* ========================================
           STATUS
        ======================================== */

        if (
          parsed.type === "status"
        ) {
          updateOfficeStage(request, parsed.stage);

          if (
            !completeText
          ) {

            updatePendingStatus(answerElement, parsed.text || "Belge işleniyor...");
          }

          continue;
        }


        /* ========================================
           TOKEN
        ======================================== */

        if (
          parsed.type === "token"
        ) {

          completeText +=
            parsed.token ??
            parsed.content ??
            parsed.text ??
            "";


          if (!completeText.trim()) continue;
          assistantMessage.text =
            completeText;


          if (
            currentMode === "citizen"
          ) {

            answerElement.textContent =
              simpleCitizenText(
                completeText
              );

          } else {

            answerElement.textContent =
              completeText;
          }


          scrollToBottom();

          continue;
        }


        /* ========================================
           DONE
        ======================================== */

        if (
          parsed.type === "done"
        ) {

          assistantMessage.sources =
            Array.isArray(
              parsed.sources
            )
              ? parsed.sources
              : [];


          if (
            parsed.result &&
            typeof parsed.result ===
              "object"
          ) {

            finalResult =
              parsed.result;


            assistantMessage.raw =
              finalResult;


            const extractedSources =
              extractSources(
                finalResult
              );


            if (
              extractedSources.length
            ) {

              assistantMessage.sources =
                extractedSources;
            }


            assistantMessage.officialWriting =
              finalResult.official_writing ||
              null;
          }


          continue;
        }
      }
    }
  }


  /* ========================================
     FINAL RESULT
  ======================================== */

  if (!finalResult) {
    throw new Error("Belge analizi tamamlanmadan bağlantı kesildi.");
  }

  if (
    finalResult
  ) {

    let finalAnswer =
      extractAnswer(
        finalResult, assistantMessage.mode
      );


    if (
      assistantMessage.mode === "citizen"
    ) {

      finalAnswer =
        simpleCitizenText(
          finalAnswer
        );
    }


    if (
      finalAnswer
    ) {

      completeText =
        finalAnswer;


      assistantMessage.text =
        finalAnswer;


      answerElement.textContent =
        finalAnswer;
    }
  }


  /* ========================================
     SAVE FINAL MESSAGE
  ======================================== */

  assistantMessage.text =

    assistantMessage.mode === "citizen"

      ? simpleCitizenText(
          assistantMessage.text ||
          completeText
        )

      : (
          assistantMessage.text ||
          completeText
        );


  formatExpertAnswer(row, assistantMessage);
  conversation.messages.push(
    assistantMessage
  );


  conversation.updatedAt =
    Date.now();


  saveHistory();

  const actionsEl = row.querySelector(".answer-actions");
  if (actionsEl) {
    actionsEl.style.display = "flex";
  }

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

          const title =
            source.title ||
            source.law_title ||
            source.law_number ||
            "Mevzuat Kaynağı";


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


      const writingRun = {};
      startOfficeRun(writingRun, "writing");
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
          await fetch(
            `${API_BASE}/official-writing`,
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

          const errorText =
            await response.text();

          throw new Error(
            errorText ||
            `HTTP ${response.status}`
          );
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


        finishOfficeRun(writingRun);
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

        finishOfficeRun(writingRun, true);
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
            `Hata: ${error.message}`;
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


  
}


/* ========================================
   INITIALIZE
======================================== */

renderHistory();

updateModeUI();
/* ========================================
   EDGE-TTS AUDIO PLAYER
======================================== */
let currentAudio = null;

async function playEdgeTTS(buttonElement, text) {

  if (currentAudio && !currentAudio.paused) {
    currentAudio.pause();
    currentAudio = null;
    buttonElement.textContent = "🔊 Dinle";
    return;
  }

  const originalText = buttonElement.textContent;
  buttonElement.textContent = "⏳ Hazırlanıyor...";
  buttonElement.disabled = true;

  try {
    const response = await fetch(`${API_BASE}/audio/tts`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        text: text,
        voice: "tr-TR-AhmetNeural"
      })
    });

    if (!response.ok) {
      throw new Error("Ses üretilemedi.");
    }

    const blob = await response.blob();
    const audioUrl = URL.createObjectURL(blob);

    currentAudio = new Audio(audioUrl);

    currentAudio.onplay = () => {
      buttonElement.textContent = "⏹️ Durdur";
      buttonElement.disabled = false;
    };

    currentAudio.onended = () => {
      buttonElement.textContent = "🔊 Dinle";
      currentAudio = null;
    };

    await currentAudio.play();

  } catch (error) {
    console.error("TTS Hatası:", error);
    alert("Ses çalınırken bir hata oluştu.");
    buttonElement.textContent = originalText;
    buttonElement.disabled = false;
  }
}

/* ========================================
   SPEECH TO TEXT (STT) - MIKROFON KAYIT
======================================== */
let mediaRecorder = null;
let audioChunks = [];
const micBtn = document.getElementById("micBtn");
const messageInput = document.getElementById("messageInput");

function setMicState(state) {
  const labels = {
    idle: "Ses kaydını başlat",
    requesting: "Mikrofon izni bekleniyor",
    recording: "Kaydı durdur ve metne dönüştür",
    processing: "Ses metne dönüştürülüyor"
  };
  micBtn.dataset.state = state;
  micBtn.disabled = state === "requesting" || state === "processing";
  micBtn.title = labels[state];
  micBtn.setAttribute("aria-label", labels[state]);
  micBtn.setAttribute("aria-busy", String(micBtn.disabled));
}

if (micBtn) {
  micBtn.onclick = async () => {
    
    if (mediaRecorder && mediaRecorder.state === "recording") {
      mediaRecorder.stop();
      setMicState("processing");
      return;
    }

    let stream;
    setMicState("requesting");
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaRecorder = new MediaRecorder(stream);
      audioChunks = [];

      mediaRecorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          audioChunks.push(event.data);
        }
      };

      mediaRecorder.onstop = async () => {
        
        stream.getTracks().forEach((track) => track.stop());

        const audioBlob = new Blob(audioChunks, { type: "audio/webm" });
        const formData = new FormData();
        formData.append("file", audioBlob, "voice_input.webm");

        try {
         const response = await fetch(`${API_BASE}/audio/stt`, {
            method: "POST",
            body: formData,
          });

          if (!response.ok) {
            throw new Error("STT sunucu hatası");
          }

          const data = await response.json();

          if (data.text && messageInput) {
            
            const currentVal = messageInput.value.trim();
            messageInput.value = currentVal ? `${currentVal} ${data.text}` : data.text;
            messageInput.focus();
            
            messageInput.dispatchEvent(new Event("input"));
          }
        } catch (err) {
          console.error("STT Hatası:", err);
          alert("Ses metne dönüştürülürken bir hata oluştu.");
        } finally {
          setMicState("idle");
        }
      };

      mediaRecorder.start();
      setMicState("recording");
    } catch (err) {
      stream?.getTracks().forEach(track => track.stop());
      setMicState("idle");
      console.error("Mikrofon erişim hatası:", err);
      alert("Mikrofon erişim izni verilmedi veya mikrofon bulunamadı.");
    }
  };
}
