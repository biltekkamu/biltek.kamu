/* Run offline with: node --test tests/frontend/legal_report.test.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const appPath = path.resolve(__dirname, '../../frontend/app.js');
const appSource = fs.readFileSync(appPath, 'utf8');

// Deliberately small DOM double: report content must use DOM text nodes.
// Browser integration and responsive layout need a real browser separately.
class Element {
  constructor(tagName = 'div', ownerDocument = null) {
    this.tagName = tagName.toUpperCase();
    this.ownerDocument = ownerDocument;
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.className = '';
    this.value = '';
    this._text = '';
    this.classList = {
      add: (...names) => this.setClasses([...this.classes(), ...names]),
      remove: (...names) => this.setClasses(this.classes().filter(name => !names.includes(name))),
      contains: name => this.classes().includes(name),
      toggle: (name, force) => {
        const include = force === undefined ? !this.classes().includes(name) : force;
        this.classList[include ? 'add' : 'remove'](name);
        return include;
      },
    };
  }

  classes() { return this.className.split(/\s+/).filter(Boolean); }
  setClasses(names) { this.className = [...new Set(names)].join(' '); }
  set textContent(value) { this._text = String(value ?? ''); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  set innerHTML(value) {
    assert.equal(value, '', 'Dynamic report content must not be inserted as HTML');
    this.replaceChildren();
  }
  get innerHTML() { throw new Error('The DOM double does not serialize HTML'); }
  appendChild(child) { this.children.push(child); child.parentNode = this; return child; }
  append(...children) {
    for (const child of children) {
      this.appendChild(typeof child === 'string' ? this.ownerDocument.createTextNode(child) : child);
    }
  }
  replaceChildren(...children) { this._text = ''; this.children = []; this.append(...children); }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === 'class') this.className = String(value);
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener() {}
  removeEventListener() {}
  focus() {}
  scrollIntoView() {}
  remove() {
    if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(child => child !== this);
  }
  querySelectorAll(selector) {
    const selectors = selector.split(',').map(value => value.trim());
    const matches = node => selectors.some(value => value.startsWith('.')
      ? node.classes().includes(value.slice(1))
      : node.tagName.toLowerCase() === value.toLowerCase());
    const found = [];
    const visit = node => {
      for (const child of node.children) {
        if (matches(child)) found.push(child);
        visit(child);
      }
    };
    visit(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

function loadApplication() {
  const nodes = new Map();
  const storage = new Map();
  const document = {
    createElement: tag => new Element(tag, document),
    createTextNode: text => { const node = new Element('#text', document); node.textContent = text; return node; },
    createDocumentFragment: () => new Element('#fragment', document),
    getElementById: id => {
      if (!nodes.has(id)) nodes.set(id, new Element('div', document));
      return nodes.get(id);
    },
    querySelectorAll: () => [],
    querySelector: () => new Element('div', document),
    addEventListener() {},
  };
  const context = vm.createContext({
    document,
    window: { location: { hostname: 'localhost' }, addEventListener() {} },
    localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
    crypto: { randomUUID: () => 'test-message-id' },
    console,
    TextDecoder,
    setTimeout: () => 0,
    clearTimeout() {},
    requestAnimationFrame: callback => callback(),
    navigator: { clipboard: { writeText: async () => {} } },
  });
  // Evaluate the actual application, including history initialization. No copy
  // of its parser, extraction rules, or renderer is embedded in these tests.
  vm.runInContext(appSource, context, { filename: appPath });
  return { context, document, nodes, storage };
}

function plain(value) { return JSON.parse(JSON.stringify(value)); }

const headings = [
  ['topic', 'Konu'],
  ['summary', 'Yönetici Özeti'],
  ['legal_basis', 'Hukuki Dayanaklar'],
  ['assessment', 'Detaylı Hukuki Değerlendirme'],
  ['risks', 'Riskler ve Eksiklikler'],
  ['conclusion', 'Sonuç ve Önerilen İşlem'],
];
const report = headings.map(([key, title]) => `## ${title}\n${key} açıklaması.`).join('\n\n');

test('canonical legal report has six sections in canonical order', () => {
  const { context } = loadApplication();
  const parsed = plain(context.parseLegalReport(report));
  assert.deepEqual(parsed.sections.map(section => section.key), headings.map(([key]) => key));
  for (const [key, title] of headings) {
    const section = parsed.sections.find(item => item.key === key);
    assert.equal(section.title.toLocaleUpperCase('tr-TR'), title.toLocaleUpperCase('tr-TR'));
    assert.equal(section.content.trim(), `${key} açıklaması.`);
  }
});

test('uploaded document excerpts and legislation keep distinct labels in expert reports', () => {
  const { context, document } = loadApplication();
  const uploaded = { source_type: 'document', title: 'Tutanak', article: 'Sayfa 7', content: 'Belge alıntısı.' };
  const law = { source_type: 'kanun', title: 'Türk Ceza Kanunu', law_number: '5237', article: 'Madde 141' };
  const sources = context.extractSources({ document_sources: [uploaded], rag: { sources: [law] } });
  assert.deepEqual(plain(sources), [uploaded, law]);
  const container = document.createElement('div');
  context.renderAnswerContent(container, { mode: 'expert', text: report, sources });
  assert.match(container.querySelector('.legal-report-meta').textContent, /1 belge alıntısı · 1 mevzuat kaynağı/);
  context.renderAnswerContent(container, { mode: 'expert', text: report, sources: [uploaded] });
  assert.match(container.querySelector('.legal-report-meta').textContent, /1 belge alıntısı/);
  assert.equal(container.querySelector('.legal-report-source-note'), null);
});

test('ordinary result prose inside risks does not create a conclusion section', () => {
  const { context } = loadApplication();
  const parsed = plain(context.parseLegalReport('## Riskler ve Eksiklikler\nTebliğ tarihi doğrulanmadı.\nSonuç: Tarih eksik.\nSüre hesabı için kayıt gereklidir.'));
  assert.deepEqual(parsed.sections.map(section => section.key), ['risks']);
  assert.match(parsed.sections[0].content, /Sonuç: Tarih eksik\./);
  assert.match(parsed.sections[0].content, /Süre hesabı için kayıt gereklidir/);
});

test('unknown Markdown appendix after an unverified unit remains readable', () => {
  const { context } = loadApplication();
  for (const unitHeading of ['## İlgili Birim', 'ilgili birim']) {
    const parsed = plain(context.parseLegalReport(`## Yönetici Özeti\nKısa özet.\n\n${unitHeading}\nKanıtlanmamış Birim\nModel gerekçesi.\n\n### Ek Açıklamalar\nBelgenin eki ayrıca incelenmelidir.`));
    const text = JSON.stringify(parsed);
    assert.doesNotMatch(text, /Kanıtlanmamış Birim|Model gerekçesi/);
    assert.match(text, /Ek Açıklamalar/);
    assert.match(text, /Belgenin eki ayrıca incelenmelidir/);
  }
});

test('bold numbered report headings map to all six canonical sections', () => {
  const { context } = loadApplication();
  const text = headings.map(([key, title], index) => `**${index + 1}. ${title}**\n${key} içeriği.`).join('\n\n');
  const parsed = plain(context.parseLegalReport(text));
  assert.deepEqual(parsed.sections.map(section => section.key), headings.map(([key]) => key));
  for (const section of parsed.sections) assert.equal(section.content, `${section.key} içeriği.`);
});

test('partial streaming report retains incomplete content and orders known sections', () => {
  const { context } = loadApplication();
  const parsed = plain(context.parseLegalReport('## Sonuç ve Önerilen İşlem\nİşlem.\n\n## Konu\nYarım **vurgu'));
  assert.deepEqual(parsed.sections.map(section => section.key), ['topic', 'conclusion']);
  assert.match(parsed.sections[0].content, /Yarım \*\*vurgu/);
});

test('legacy expert headings map to report sections without fabricating missing sections', () => {
  const { context } = loadApplication();
  const parsed = plain(context.parseLegalReport('ÖZET\nÖzet metni.\n\nYASAL DAYANAK\n657 sayılı Kanun.\n\nDETAYLAR\nİnceleme.\n\nSONUÇ\nÖneri.'));
  assert.deepEqual(parsed.sections.map(section => section.key), ['summary', 'legal_basis', 'assessment', 'conclusion']);
  assert.match(parsed.sections[1].content, /657/);
});

test('legacy document wrappers preserve analysis and remove unverified department', () => {
  const { context } = loadApplication();
  const text = 'BELGE DEĞERLENDİRMESİ\nBelge özeti.\n\nKONU\nBelge konusu.\n\nAMAÇ\nBelge amacı.\n\nMEVZUAT ANALİZİ\n## Hukuki Dayanaklar\nKaynak [1].\n\nİLGİLİ BİRİM\nUydurma Birim\nDoğrulanmamış neden.';
  const parsed = plain(context.parseLegalReport(text));
  assert.deepEqual(parsed.sections.map(section => section.key), ['topic', 'summary', 'legal_basis', 'assessment']);
  assert.match(JSON.stringify(parsed), /Belge amacı/);
  assert.doesNotMatch(JSON.stringify(parsed), /Uydurma Birim|Doğrulanmamış neden|MEVZUAT ANALİZİ/);
});

test('unstructured historical response remains readable, with unverified unit removed', () => {
  const { context } = loadApplication();
  const parsed = plain(context.parseLegalReport('Eski serbest yanıt.\n\nİLGİLİ BİRİM\nDoğrulanmamış Birim'));
  assert.deepEqual(parsed.sections, []);
  assert.match(parsed.preamble, /Eski serbest yanıt/);
  assert.doesNotMatch(parsed.preamble, /Doğrulanmamış Birim|İLGİLİ BİRİM/);
});

test('expert question and document extraction preserve backend answer verbatim', () => {
  const { context } = loadApplication();
  for (const route of ['question', 'document']) {
    const data = {
      route,
      rag: { answer: report },
      evrak_analysis: { summary: 'Tekrar edilmemeli', topic: 'Tekrar konu', purpose: 'Tekrar amaç' },
      routing: { selected_department: 'Doğrulanmamış birim', reason: 'Üretilmiş gerekçe' },
    };
    assert.equal(context.extractAnswer(data, 'expert'), report);
  }
});

test('expert no-source extraction uses only the two core sections', () => {
  const { context } = loadApplication();
  const text = context.extractAnswer({ route: 'document', evrak_analysis: { summary: 'Belge özeti', topic: { value: 'Belge konusu' } }, rag: { sources: [] } }, 'expert');
  const parsed = plain(context.parseLegalReport(text));
  assert.deepEqual(parsed.sections.map(section => section.key), ['topic', 'summary']);
  assert.match(text, /Belge konusu/);
  assert.doesNotMatch(text, /\[object Object\]|undefined/);
});

test('optional blank headings are omitted without losing later report content', () => {
  const { context } = loadApplication();
  const parsed = plain(context.parseLegalReport(
    '## KONU\nBaşvuru\n\n## YÖNETİCİ ÖZETİ\nÖzet.\n\n## HUKUKİ DAYANAKLAR\n\n## DETAYLI HUKUKİ DEĞERLENDİRME\nİnceleme.'
  ));
  assert.deepEqual(parsed.sections.map(section => section.key), ['topic', 'summary', 'assessment']);
});

test('citizen answer extraction retains existing route and summary priorities', () => {
  const { context } = loadApplication();
  assert.equal(context.extractAnswer({ route: 'question', rag: { answer: '**Yanıt**' }, evrak_analysis: { summary: 'Özet' } }, 'citizen'), '**Yanıt**');
  assert.equal(context.extractAnswer({ route: 'document', rag: { answer: 'Hukuki analiz' }, evrak_analysis: { summary: 'Belge özeti' } }, 'citizen'), 'Belge özeti');
  assert.equal(context.extractAnswer({ route: 'document_question', rag: { answer: 'Sorunun yanıtı' }, evrak_analysis: { summary: 'Belge özeti' } }, 'citizen'), 'Sorunun yanıtı');
  assert.equal(context.extractAnswer({ official_writing: { body: 'Yazı gövdesi' } }, 'citizen'), 'Yazı gövdesi');
  assert.equal(context.simpleCitizenText('## Başlık\n**Düz metin**'), 'Başlık\nDüz metin');
});

test('an incomplete document analysis is displayed as a status in both modes', () => {
  const { context } = loadApplication();
  const message = 'Belge metni okundu ancak belge analizi tamamlanamadı. Lütfen yeniden deneyin.';
  const response = { evrak_analysis: { summary: message, analysis_confidence: 0 } };
  assert.equal(context.extractAnswer(response, 'citizen'), message);
  const expert = context.extractAnswer(response, 'expert');
  assert.ok(expert.includes(message));
  assert.ok(!expert.includes(`Belge özeti: ${message}`));
});

test('citizen rendering remains literal regardless of current mode or raw RAG data', () => {
  const { context, document } = loadApplication();
  const container = document.createElement('div');
  const text = '## Başlık\n**Metin** <img src=x onerror=alert(1)>';
  vm.runInContext('currentMode = "expert"', context);
  context.renderAnswerContent(container, { mode: 'citizen', text, raw: { rag: { answer: report } } });
  assert.equal(container.textContent, text);
  assert.equal(container.querySelectorAll('section').length, 0);
  assert.equal(container.querySelectorAll('img,script,iframe').length, 0);
});

test('expert report renders section content as text and survives a partial rerender', () => {
  const { context, document } = loadApplication();
  const container = document.createElement('div');
  const payload = '<img src=x onerror=alert(1)><script>alert(1)</script>';
  context.renderAnswerContent(container, { mode: 'expert', text: report.replace('topic açıklaması.', payload), sources: [], raw: {} });
  assert.match(container.textContent, /<img src=x onerror=alert\(1\)>/);
  assert.equal(container.querySelectorAll('img,script,iframe').length, 0);
  for (const [, title] of headings) assert.ok(container.textContent.includes(title), title);
  context.renderAnswerContent(container, { mode: 'expert', text: '## Konu\nYeni parça', sources: [], raw: {} });
  assert.match(container.textContent, /Yeni parça/);
  assert.doesNotMatch(container.textContent, /topic açıklaması|summary açıklaması|<script>/);
});

test('plain historical expert message remains visible without inventing report content', () => {
  const { context, document } = loadApplication();
  const container = document.createElement('div');
  context.renderAnswerContent(container, { mode: 'expert', text: 'Önceden saklanan düz yanıt.', raw: {}, sources: [] });
  assert.match(container.textContent, /Önceden saklanan düz yanıt/);
});

test('historical document displays original RAG report instead of duplicated wrappers', () => {
  const { context, document } = loadApplication();
  const container = document.createElement('div');
  context.renderAnswerContent(container, {
    mode: 'expert',
    text: 'BELGE DEĞERLENDİRMESİ\nEski tekrar özet.\n\nMEVZUAT ANALİZİ\nEski rapor.\n\nİLGİLİ BİRİM\nEski Birim',
    raw: { rag: { answer: report } },
    sources: [],
  });
  assert.match(container.textContent, /assessment açıklaması/);
  assert.doesNotMatch(container.textContent, /Eski tekrar özet|Eski rapor|Eski Birim|MEVZUAT ANALİZİ/);
  assert.equal(container.querySelectorAll('section').length, 6);
});

test('routing scores and model reasoning never establish a trusted department', () => {
  const { context, document } = loadApplication();
  for (const confidence of [undefined, 0, 0.6, 0.99, 1]) {
    const container = document.createElement('div');
    context.renderAnswerContent(container, {
      mode: 'expert',
      text: `${report}\n\nİLGİLİ BİRİM\nKanıtlanmamış Birim\nModelin gerekçesi.`,
      sources: [{ title: 'Kaynak' }],
      raw: {
        routing: { selected_department: 'Kanıtlanmamış Birim', confidence, reason: 'Modelin gerekçesi.' },
        validation: { is_valid: true, warnings: [] },
      },
    });
    assert.doesNotMatch(container.textContent, /Kanıtlanmamış Birim|Modelin gerekçesi|İLGİLİ BİRİM/);
    assert.equal(container.querySelectorAll('section').length, 6);
  }
});

test('report supports readable lists, emphasis, and separate legal basis cards', () => {
  const { context, document } = loadApplication();
  const container = document.createElement('div');
  context.renderAnswerContent(container, {
    mode: 'expert',
    text: '## Hukuki Dayanaklar\n- **657 sayılı Kanun, Madde 1** [1]\n  Kapsam açıklaması.\n- **3071 sayılı Kanun, Madde 7** [2]\n  Süre açıklaması.\n\n## Sonuç ve Önerilen İşlem\n1. Belgeyi **inceleyin**.\n2. Eksik bilgileri tamamlayın.',
    sources: [{ title: '657' }, { title: '3071' }],
    raw: {},
  });
  assert.equal(container.querySelectorAll('.legal-basis-card').length, 2);
  assert.equal(container.querySelectorAll('ol').length, 1);
  assert.equal(container.querySelectorAll('li').length, 2);
  assert.ok(container.querySelectorAll('strong').some(node => node.textContent === 'inceleyin'));
  assert.match(container.textContent, /\[1\]/);
  assert.match(container.textContent, /\[2\]/);
  assert.match(container.textContent, /Kapsam açıklaması/);
});

test('copy exports original report, citations, and a single AI notice', async () => {
  const { context, document } = loadApplication();
  const message = {
    mode: 'expert',
    text: 'Eski tekrar özet.\n\nİLGİLİ BİRİM\nKanıtlanmamış Birim',
    raw: { rag: { answer: `${report.replace('legal_basis açıklaması.', '657 sayılı Kanun, Madde 1 [1].')}\n\nBu rapor yapay zekâ destekli bir değerlendirmedir.` } },
  };
  const text = context.legalReportCopyText(message);
  assert.match(text, /HUKUKİ GÖRÜŞ RAPORU/);
  assert.match(text, /657 sayılı Kanun, Madde 1 \[1\]/);
  assert.equal((text.match(/Bu rapor yapay zekâ/g) || []).length, 1);
  assert.doesNotMatch(text, /Eski tekrar özet|Kanıtlanmamış Birim|İLGİLİ BİRİM/);
  let copied;
  context.navigator.clipboard.writeText = async value => { copied = value; };
  const button = document.createElement('button');
  await context.copyLegalReport(message, button);
  assert.equal(copied, text);
  assert.equal(button.textContent, 'Kopyalandı');
});

test('copy failure gives clear feedback without losing report content', async () => {
  const { context, document } = loadApplication();
  context.navigator.clipboard.writeText = async () => { throw new Error('Denied'); };
  const message = { mode: 'expert', text: report, raw: {} };
  const button = document.createElement('button');
  await context.copyLegalReport(message, button);
  assert.match(button.textContent, /Kopyalanamadı/);
  assert.equal(message.text, report);
});

test('source modal escapes untrusted titles and source text while preserving fallback fields', () => {
  const { context } = loadApplication();
  let modal;
  context.captureModal = (...args) => { modal = args; };
  vm.runInContext('openModal = captureModal', context);
  context.openSources([{ title: '<img src=x onerror=alert(1)>', law_number: '657', article: 'Madde 1', content: '<script>alert(1)</script>' }]);
  assert.ok(modal);
  assert.match(modal[2], /&lt;img src=x onerror=alert\(1\)&gt;/);
  assert.match(modal[2], /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.doesNotMatch(modal[2], /<script>|<img/);
  assert.match(modal[2], /657/);
  assert.match(modal[2], /Madde 1/);
  context.openSources([{ law_title: 'Yedek başlık', article_number: '2', page_content: 'Yedek kaynak metni' }]);
  assert.match(modal[2], /Yedek başlık/);
  assert.match(modal[2], /Yedek kaynak metni/);
});

test('timeout and saved legacy errors render as alerts rather than legal reports', () => {
  const { context, document } = loadApplication();
  const detail = 'Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin.';
  for (const message of [
    { mode: 'expert', isError: true, text: detail },
    { mode: 'expert', text: 'İşlem sırasında bir hata oluştu.\n' + detail },
    { mode: 'citizen', isError: true, text: 'SECRET_UPSTREAM' },
  ]) {
    const container = document.createElement('div');
    context.renderAnswerContent(container, message);
    assert.equal(container.children[0].className, 'request-error-card');
    assert.equal(container.children[0].getAttribute('role'), 'alert');
    assert.doesNotMatch(container.textContent, /Hukuki Görüş Raporu|SECRET_UPSTREAM|yapay zekâ/);
  }
});

test('API errors display only recognized Turkish detail strings', async () => {
  const { context } = loadApplication();
  const messages = [
    [504, 'Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin.'],
    [429, 'Mevzuat hizmetinin istek sınırına ulaşıldı. Lütfen bir süre sonra yeniden deneyin.'],
    [503, 'Mevzuat hizmetine şu anda ulaşılamıyor. Lütfen daha sonra yeniden deneyin.'],
    [502, 'Mevzuat hizmeti isteği işleyemedi. Lütfen daha sonra yeniden deneyin.'],
    [502, 'Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin.'],
    [502, 'Yanıtın hukuki dayanakları kaynaklarla doğrulanamadı. Lütfen sorunuzu netleştirerek yeniden deneyin.'],
  ];
  for (const [status, message] of messages) {
    const response = {
      status,
      json: async () => ({ detail: message }),
      text: async () => { throw new Error('Raw backend text must never be read'); },
    };
    assert.equal(await context.apiErrorMessage(response), message);
    assert.equal(context.knownApiErrorMessage(message), message);
  }
});

test('unknown API detail strings, nested errors, and proxy HTML never reach users', async () => {
  const { context } = loadApplication();
  const unsafeDetails = [
    'SECRET_API_KEY upstream body',
    { message: 'SECRET_API_KEY', error: 'Raw upstream response' },
    [{ msg: 'SECRET_API_KEY' }],
    null,
  ];
  for (const detail of unsafeDetails) {
    const message = await context.apiErrorMessage({ status: 503, json: async () => ({ detail }) });
    assert.equal(message, 'Mevzuat hizmetine şu anda ulaşılamıyor. Lütfen daha sonra yeniden deneyin.');
    assert.doesNotMatch(message, /SECRET|upstream|Raw/);
  }
  const message = await context.apiErrorMessage({
    status: 504,
    json: async () => { throw new SyntaxError('<html>SECRET upstream proxy page</html>'); },
    text: async () => { throw new Error('Do not read raw response text'); },
  });
  assert.equal(message, 'Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin.');
  assert.equal(context.knownApiErrorMessage('SECRET raw exception'), null);
});

test('API status fallbacks remain readable when error detail is unavailable', async () => {
  const { context } = loadApplication();
  for (const status of [429, 500, 502, 503, 504, 422, 418]) {
    const message = await context.apiErrorMessage({ status, json: async () => ({}) });
    assert.equal(typeof message, 'string');
    assert.ok(context.knownApiErrorMessage(message), `Expected a safe message for HTTP ${status}`);
    assert.doesNotMatch(message, /HTTP|undefined|\[object Object\]/);
  }
});
