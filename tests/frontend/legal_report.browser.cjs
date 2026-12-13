/* Offline UI regression checks using Node 22 and an installed Chromium browser.
 * Run: node tests/frontend/legal_report.browser.cjs
 * Only a loopback fixture server is allowed; no live API, OCR or 3D app runs.
 * Screenshots are retained in the printed OS temporary directory.
 */
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const frontend = path.join(root, 'frontend');
const artifacts = fs.mkdtempSync(path.join(os.tmpdir(), 'biltek-legal-report-'));
const profile = path.join(artifacts, 'profile');
const chrome = process.env.CHROME_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(candidate => fs.existsSync(candidate));
const delay = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

class CDP {
  constructor(socket) {
    this.socket = socket;
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
    socket.addEventListener('message', event => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const entry = this.pending.get(message.id);
        if (!entry) return;
        this.pending.delete(message.id);
        clearTimeout(entry.timer);
        if (message.error) entry.reject(new Error(JSON.stringify(message.error)));
        else entry.resolve(message.result);
      } else {
        for (const listener of this.listeners.get(message.method) || []) {
          Promise.resolve(listener(message.params, message.sessionId)).catch(error => {
            if (this.socket.readyState === WebSocket.OPEN) console.error(error.message);
          });
        }
      }
    });
  }
  on(method, listener) {
    this.listeners.set(method, [...(this.listeners.get(method) || []), listener]);
  }
  send(method, params = {}, sessionId) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP timeout: ${method}`));
      }, 15000);
      this.pending.set(id, { resolve, reject, timer });
      this.socket.send(JSON.stringify({ id, method, params, ...(sessionId && { sessionId }) }));
    });
  }
}

const report = `# HUKUKİ GÖRÜŞ RAPORU

## KONU
Yıllık izin başvurusunun değerlendirilmesi.

## YÖNETİCİ ÖZETİ
Başvuru verilen kaynaklar çerçevesinde incelenmiştir.

## HUKUKİ DAYANAKLAR
- **657 sayılı Devlet Memurları Kanunu — Madde 102:** Yıllık izin süresi hizmet süresine göre değerlendirilir.
- **657 sayılı Devlet Memurları Kanunu — Madde 103:** İzinlerin kullanılması değerlendirilir.

## DETAYLI HUKUKİ DEĞERLENDİRME
Hizmet süresi mevcut belgeden doğrulanmalıdır.

1. Sunulan belgedeki tarihleri inceleyin.
2. Kaynakta bulunan koşulları somut olayla eşleştirin.

## RİSKLER VE EKSİKLİKLER
- Hizmet başlangıç tarihi bulunmamaktadır.
- Sonuç mevcut verilerle sınırlıdır.

## SONUÇ VE ÖNERİLEN İŞLEM
Hizmet kaydı tamamlandıktan sonra karar verilmesi önerilir.`;
const fixture = {
  id: 'browser-report', role: 'assistant', mode: 'expert', text: report,
  sources: [{ title: 'Devlet Memurları Kanunu', law_number: '657', article: 'Madde 102', content: 'Yıllık izin süresi hizmet süresine göre belirlenir.' }],
  raw: { route: 'question', rag: { answer: report } }, createdAt: 1,
};

async function main() {
  assert.ok(chrome, 'Set CHROME_PATH to an installed Chrome/Edge executable.');
  const allowedFiles = new Map([
    ['/', ['index.html', 'text/html; charset=utf-8']],
    ['/index.html', ['index.html', 'text/html; charset=utf-8']],
    ['/app.js', ['app.js', 'text/javascript; charset=utf-8']],
    ['/styles.css', ['styles.css', 'text/css; charset=utf-8']],
    ['/biltek-logo.jpg', ['biltek-logo.jpg', 'image/jpeg']],
  ]);
  const server = http.createServer((request, response) => {
    const entry = allowedFiles.get(new URL(request.url, 'http://127.0.0.1').pathname);
    if (!entry) { response.writeHead(204).end(); return; }
    response.writeHead(200, { 'Content-Type': entry[1], 'Cache-Control': 'no-store' });
    response.end(fs.readFileSync(path.join(frontend, entry[0])));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  let browser;
  let cdp;
  let browserLog = '';
  try {
    browser = spawn(chrome, [
      '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
      '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
      '--disable-component-update', '--disable-sync', '--disable-extensions',
      '--disable-features=OptimizationHints,MediaRouter', '--mute-audio', 'about:blank',
    ], { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] });
    browser.stderr.on('data', data => { browserLog = (browserLog + data).slice(-5000); });
    let spawnError;
    browser.on('error', error => { spawnError = error; });
    const portFile = path.join(profile, 'DevToolsActivePort');
    const deadline = Date.now() + 15000;
    while (!fs.existsSync(portFile)) {
      if (spawnError) throw spawnError;
      if (browser.exitCode !== null || Date.now() > deadline) throw new Error(`Chrome startup failed: ${browserLog}`);
      await delay(100);
    }
    const [port, socketPath] = fs.readFileSync(portFile, 'utf8').trim().split(/\r?\n/);
    const socket = new WebSocket(`ws://127.0.0.1:${port}${socketPath}`);
    await new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true });
      socket.addEventListener('error', reject, { once: true });
    });
    cdp = new CDP(socket);
    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    const send = (method, params) => cdp.send(method, params, sessionId);
    const errors = [];
    cdp.on('Runtime.exceptionThrown', params => errors.push(params.exceptionDetails.exception?.description || params.exceptionDetails.text));
    cdp.on('Fetch.requestPaused', async (params, pausedSession) => {
      const url = params.request.url;
      const local = url.startsWith(`${origin}/`) || url.startsWith('data:') || url === 'about:blank';
      await cdp.send(local ? 'Fetch.continueRequest' : 'Fetch.failRequest', local
        ? { requestId: params.requestId }
        : { requestId: params.requestId, errorReason: 'BlockedByClient' }, pausedSession);
    });
    await send('Page.enable');
    await send('Runtime.enable');
    await send('Fetch.enable', { patterns: [{ urlPattern: '*', requestStage: 'Request' }] });
    await send('Page.addScriptToEvaluateOnNewDocument', { source: `
      Object.defineProperty(window, 'EventSource', { value: undefined });
      window.fetch = async () => { throw new Error('Live API calls forbidden in offline test'); };
      Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
        writeText: async text => { window.__copiedReport = text; }
      }});
    ` });
    const evaluate = async expression => {
      const result = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      return result.result.value;
    };
    const waitFor = async expression => {
      const expires = Date.now() + 10000;
      while (!(await evaluate(expression))) {
        if (Date.now() > expires) throw new Error(`Timed out waiting for: ${expression}`);
        await delay(50);
      }
    };
    await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 1000, deviceScaleFactor: 1, mobile: false });
    await send('Page.navigate', { url: origin });
    await waitFor('document.readyState === "complete" && typeof renderAssistantMessage === "function"');
    assert.equal(await evaluate('typeof parseLegalReport'), 'function');
    assert.equal(await evaluate('typeof renderAnswerContent'), 'function');
    await evaluate(`
      window.__fixture = ${JSON.stringify(fixture)};
      window.__apiCalls = [];
      apiFetch = async (path, options) => {
        window.__apiCalls.push({ path, mode: options?.body?.get('mode') });
        return { ok: true, json: async () => ({ route: 'question', rag: {
          answer: window.__fixture.text, sources: window.__fixture.sources
        }}) };
      };
      currentMode = 'expert';
      updateModeUI();
      els.messages.innerHTML = '';
      renderAssistantMessage(window.__fixture);
    `);
    assert.equal(await evaluate('document.querySelectorAll(".legal-report-section").length'), 6);
    assert.deepEqual(await evaluate('[...document.querySelectorAll(".legal-report-section")].map(el => el.dataset.section)'),
      ['topic', 'summary', 'legal_basis', 'assessment', 'risks', 'conclusion']);
    assert.ok(await evaluate('document.querySelectorAll(".legal-basis-card").length > 0'));
    await evaluate('document.querySelector(".copy-report-btn").click()');
    await waitFor('typeof window.__copiedReport === "string"');
    assert.ok((await evaluate('window.__copiedReport')).includes('HUKUKİ DAYANAKLAR'));
    await evaluate('document.querySelector(".sources-btn").click()');
    assert.equal(await evaluate('els.modalBackdrop.classList.contains("hidden")'), false);
    assert.ok((await evaluate('els.modalBody.textContent')).includes('657'));
    await evaluate('els.modalCloseBtn.click()');
    assert.equal(await evaluate('els.modalBackdrop.classList.contains("hidden")'), true);

    const captureFixtureViewports = async () => {
      await delay(400); // Let the application's initial smooth scroll complete.
      for (const width of [1280, 390, 320]) {
      await send('Emulation.setDeviceMetricsOverride', { width, height: 1000, deviceScaleFactor: 1, mobile: false });
      await delay(350); // Let responsive sidebar transitions finish before visual QA.
      await evaluate('document.querySelector(".chat-stage").scrollTo({top: 0, behavior: "instant"})');
      await delay(100);
      const dimensions = await evaluate(`({ viewport: innerWidth, width: document.documentElement.scrollWidth,
        reportWidth: document.querySelector('.legal-report').scrollWidth,
        reportClient: document.querySelector('.legal-report').clientWidth,
        left: document.querySelector('.legal-report').getBoundingClientRect().left,
        right: document.querySelector('.legal-report').getBoundingClientRect().right })`);
      assert.ok(dimensions.width <= dimensions.viewport + 1, `Page overflows at ${width}px: ${JSON.stringify(dimensions)}`);
      assert.ok(dimensions.reportWidth <= dimensions.reportClient + 1, `Report overflows at ${width}px`);
      assert.ok(dimensions.left >= 0 && dimensions.right <= dimensions.viewport, `Report is clipped at ${width}px`);
      const { data } = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
      fs.writeFileSync(path.join(artifacts, `report-${width}.png`), Buffer.from(data, 'base64'));
      await evaluate('document.querySelector(".chat-stage").scrollTo({top: document.querySelector(".chat-stage").scrollHeight, behavior: "instant"})');
      const bottom = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
        fs.writeFileSync(path.join(artifacts, `report-${width}-bottom.png`), Buffer.from(bottom.data, 'base64'));
      }
    };

    const specialCases = await evaluate(`(() => {
      const fixture = window.__fixture;
      els.messages.innerHTML = '';
      const citizen = renderAssistantMessage({ ...fixture, id: 'citizen', mode: 'citizen', text: 'Sade yanıt. **Aynen korunur.**' });
      const citizenPlain = citizen.querySelector('.answer-text').textContent === 'Sade yanıt. **Aynen korunur.**' && !citizen.querySelector('.legal-report');
      const legacy = renderAssistantMessage({ ...fixture, id: 'legacy', raw: {}, text: '**ÖZET**\\nEski cevap.\\n\\n**YASAL DAYANAK**\\n657 sayılı Kanun Madde 102.' });
      const legacyVisible = legacy.querySelector('.answer-text').textContent.includes('Eski cevap.');
      window.__xss = undefined;
      const attack = fixture.text.replace('Hizmet süresi mevcut belgeden doğrulanmalıdır.', '<img src=x onerror="window.__xss=1"><script>window.__xss=2<\\/script> [zararlı](javascript:window.__xss=3)');
      const xss = renderAssistantMessage({ ...fixture, id: 'xss', raw: {}, text: attack });
      const escaped = !xss.querySelector('.answer-text img, .answer-text script, .answer-text iframe, .answer-text svg, .answer-text a[href^="javascript:"]') && window.__xss === undefined;
      const noSource = renderAssistantMessage({ ...fixture, id: 'no-source', sources: [], raw: {} });
      noSource.querySelector('.sources-btn').click();
      const emptySourceModal = !els.modalBackdrop.classList.contains('hidden') && /kaynak/i.test(els.modalBody.textContent);
      els.modalCloseBtn.click();
      const partial = document.createElement('div');
      renderAnswerContent(partial, { ...fixture, raw: {}, text: '## KONU\\nKısmi yanıt.\\n\\n## YÖNETİCİ Ö' });
      const unsafeUnit = { ...fixture, raw: {}, text: fixture.text + '\\n\\nİLGİLİ BİRİM\\nHayali Birim' };
      const unitRow = renderAssistantMessage(unsafeUnit);
      const unitExcluded = !unitRow.textContent.includes('Hayali Birim') && !legalReportCopyText(unsafeUnit).includes('Hayali Birim');
      const legacyRaw = renderAssistantMessage({ ...fixture, text: 'BELGE DEĞERLENDİRMESİ\\nYinelenen çerçeve.\\nİLGİLİ BİRİM\\nHayali Birim' });
      const rawPreferred = !legacyRaw.querySelector('.answer-text').textContent.includes('Yinelenen çerçeve.') && legacyRaw.querySelectorAll('.legal-report-section').length === 6;
      return { citizenPlain, legacyVisible, escaped, emptySourceModal, partialVisible: partial.textContent.includes('Kısmi yanıt.'), unitExcluded, rawPreferred };
    })()`);
    for (const [name, passed] of Object.entries(specialCases)) assert.equal(passed, true, name);

    const submitted = await evaluate(`(async () => {
      els.messageInput.value = 'Yıllık izin koşulları nelerdir?';
      currentMode = 'expert';
      await sendMessage();
      const message = currentConversation().messages.at(-1);
      return { call: window.__apiCalls.at(-1), mode: message.mode, text: message.text,
        sources: message.sources.length };
    })()`);
    assert.deepEqual(submitted, { call: { path: '/process', mode: 'expert' }, mode: 'expert', text: report, sources: 1 });

    const documentSubmissions = await evaluate(`(async () => {
      const results = [];
      for (const route of ['document', 'document_question']) {
        const data = { route, rag: { answer: window.__fixture.text, sources: window.__fixture.sources },
          evrak_analysis: { topic: 'Tekrar konu', purpose: 'Tekrar amaç', summary: 'Tekrar özet' },
          routing: { selected_department: 'Hayali Birim', confidence: 0.99 } };
        let call;
        apiFetch = async (path, options) => {
          call = { path, mode: options.body.get('mode'), fileName: options.body.get('file')?.name,
            question: options.body.get('question') };
          return { ok: true, json: async () => data };
        };
        currentMode = 'expert';
        selectedFile = new File(['offline fixture'], 'fixture.pdf', { type: 'application/pdf' });
        els.messageInput.value = route === 'document_question' ? 'Bu belgeyi değerlendir.' : '';
        await sendMessage();
        const message = currentConversation().messages.at(-1);
        const row = els.messages.lastElementChild;
        results.push({ route, call, text: message.text, rawRouting: message.raw.routing,
          sections: [...row.querySelectorAll('.legal-report-section')].map(section => section.dataset.section),
          noRepeatedWrapper: !/Tekrar konu|Tekrar amaç|Tekrar özet/.test(row.querySelector('.answer-text').textContent),
          noVisibleUnit: !row.querySelector('.answer-text').textContent.includes('Hayali Birim') });
      }
      return results;
    })()`);
    for (const result of documentSubmissions) {
      assert.deepEqual(result, {
        route: result.route,
        call: { path: '/process', mode: 'expert', fileName: 'fixture.pdf',
          question: result.route === 'document_question' ? 'Bu belgeyi değerlendir.' : null },
        text: report, rawRouting: { selected_department: 'Hayali Birim', confidence: 0.99 },
        sections: ['topic', 'summary', 'legal_basis', 'assessment', 'risks', 'conclusion'],
        noRepeatedWrapper: true, noVisibleUnit: true,
      });
    }

    const citizenSubmitted = await evaluate(`(async () => {
      const summary = '## Belge Özeti\\n**Vatandaş özeti önceliklidir.**';
      let call;
      apiFetch = async (path, options) => {
        call = { path, mode: options.body.get('mode'), fileName: options.body.get('file')?.name };
        return { ok: true, json: async () => ({ route: 'document',
          evrak_analysis: { summary }, rag: { answer: window.__fixture.text, sources: window.__fixture.sources } }) };
      };
      currentMode = 'citizen';
      selectedFile = new File(['offline fixture'], 'citizen.pdf', { type: 'application/pdf' });
      els.messageInput.value = '';
      await sendMessage();
      const message = currentConversation().messages.at(-1);
      const row = els.messages.lastElementChild;
      return { call, mode: message.mode, text: message.text,
        visible: row.querySelector('.answer-text').textContent,
        reportCount: row.querySelectorAll('.legal-report').length,
        rawSummary: message.raw.evrak_analysis.summary };
    })()`);
    assert.deepEqual(citizenSubmitted, {
      call: { path: '/process', mode: 'citizen', fileName: 'citizen.pdf' }, mode: 'citizen',
      text: 'Belge Özeti\nVatandaş özeti önceliklidir.', visible: 'Belge Özeti\nVatandaş özeti önceliklidir.',
      reportCount: 0, rawSummary: '## Belge Özeti\n**Vatandaş özeti önceliklidir.**',
    });

    const httpErrors = await evaluate(`(async () => {
      const results = [];
      const secret = 'PRIVATE_UPSTREAM_SECRET_NEVER_RENDER';
      const source = 'PRIVATE_UPSTREAM_SOURCE_NEVER_RENDER';
      const known = {
        504: 'Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin.',
        429: 'Mevzuat hizmetinin istek sınırına ulaşıldı. Lütfen bir süre sonra yeniden deneyin.',
        503: 'Mevzuat hizmetine şu anda ulaşılamıyor. Lütfen daha sonra yeniden deneyin.'
      };
      for (const status of [504, 429, 503]) {
        for (const body of ['known', 'unknown-json', 'unknown-html']) {
          let calls = 0;
          apiFetch = async () => {
            calls++;
            return { ok: false, status,
              json: async () => {
                if (body === 'unknown-html') throw new Error(secret);
                return { detail: body === 'known' ? known[status] : secret,
                  sources: [source], upstream_body: secret };
              },
              text: async () => '<html>' + secret + source + '</html>' };
          };
          conversations = [];
          currentConversationId = null;
          els.messages.innerHTML = '';
          currentMode = 'expert';
          selectedFile = null;
          els.messageInput.value = 'Hata durumunda güvenli yanıt testi';
          await sendMessage();
          const message = currentConversation().messages.at(-1);
          const rendered = els.messages.lastElementChild.querySelector('.answer-text').textContent;
          const stored = localStorage.getItem('biltek_conversations');
          const expected = body === 'known' || status !== 429 ? known[status]
            : 'Çok fazla istek gönderildi. Lütfen bir süre sonra yeniden deneyin.';
          results.push({ status, body, calls,
            exactSafeText: message.text === 'İşlem sırasında bir hata oluştu.\\n' + expected,
            visibleSafeText: rendered.includes(expected),
            separateErrorCard: !!els.messages.lastElementChild.querySelector('.request-error-card[role="alert"]') &&
              !els.messages.lastElementChild.querySelector('.legal-report') &&
              els.messages.lastElementChild.querySelector('.answer-actions').hidden && message.isError === true,
            restored: !activeRequest && !els.sendBtn.disabled && !document.getElementById('thinkingRow'),
            emptySources: message.sources.length === 0 && Object.keys(message.raw).length === 0,
            cleanDomAndHistory: ![document.body.textContent, stored].some(value => value.includes(secret) || value.includes(source)),
            singleAssistant: currentConversation().messages.filter(item => item.role === 'assistant').length === 1
          });
        }
      }
      return results;
    })()`);
    assert.equal(httpErrors.length, 9);
    for (const result of httpErrors) {
      assert.deepEqual(result, {
        status: result.status, body: result.body, calls: 1,
        exactSafeText: true, visibleSafeText: true, separateErrorCard: true, restored: true,
        emptySources: true, cleanDomAndHistory: true, singleAssistant: true,
      }, `HTTP ${result.status}, ${result.body}`);
    }

    const partialHttp = await evaluate(`(async () => {
      newConversation();
      currentMode = 'expert';
      selectedFile = new File(['fixture'], 'belge.pdf', { type: 'application/pdf' });
      els.messageInput.value = 'Bu belgenin amacı nedir?';
      const requests = [];
      apiFetch = async (path, { body }) => {
        requests.push({ hasFile: !!body.get('file'), token: body.get('document_token'), scope: body.get('document_scope'),
          hasTimer: activeRequest.timeout !== undefined });
        return new Response(JSON.stringify({
          detail: 'Belge analizi zaman sınırında tamamlanamadı.',
          document_reuse: 'private-test-credential',
          document_review: { outcome: 'partial', error_status: 504 },
          document_sources: [{ source_type: 'document', title: 'Belge', article: 'Sayfa 1' }],
          rag: { answer: window.__fixture.text, sources: [] }
        }), { status: 504, headers: { 'Content-Type': 'application/json' } });
      };
      await sendMessage();
      const first = els.messages.lastElementChild;
      const exposed = first.querySelector('.legal-report-title')?.textContent;
      els.messageInput.value = 'Bu belge nedir?';
      await sendMessage();
      return { exposed, hasErrorCard: !!first.querySelector('.request-error-card'),
        noDocumentTimer: requests.every(request => !request.hasTimer),
        reused: requests.length === 2 && requests[0].hasFile && !requests[1].hasFile &&
          requests[0].scope === requests[1].scope && requests[1].token === 'private-test-credential',
        credentialPersisted: localStorage.getItem('biltek_conversations').includes('private-test-credential') };
    })()`);
    assert.deepEqual(partialHttp, {
      exposed: 'Kısmi Değerlendirme', hasErrorCard: false, noDocumentTimer: true, reused: true, credentialPersisted: false,
    });

    const stopCases = await evaluate(`(async () => {
      const results = [];
      for (const mode of ['citizen', 'expert']) {
        for (const withFile of [false, true]) {
          newConversation();
          currentMode = mode;
          if (withFile) selectedFile = new File(['fixture'], 'belge.pdf', { type: 'application/pdf' });
          els.messageInput.value = 'Bu istek durdurulacak';
          let resolveLate;
          let resolveNext;
          let original;
          let cancelMatched = false;
          const response = answer => new Response(JSON.stringify({ rag: { answer, sources: [] } }));
          apiFetch = (path, options) => {
            if (path.endsWith('/cancel')) {
              cancelMatched = path === '/process/' + original.headers['X-Client-Request-ID'] + '/cancel' &&
                options.headers['X-Cancellation-Token'] === original.headers['X-Cancellation-Token'];
              return Promise.resolve(new Response(null, { status: 202 }));
            }
            if (!original) {
              original = options;
              return new Promise(resolve => { resolveLate = resolve; });
            }
            return new Promise(resolve => { resolveNext = resolve; });
          };
          const size = els.sendBtn.getBoundingClientRect();
          const first = sendMessage();
          const running = els.sendBtn.title === 'İşlemi durdur' &&
            els.sendBtn.getAttribute('aria-label') === els.sendBtn.title && !els.sendBtn.disabled &&
            els.sendBtn.getBoundingClientRect().width === size.width &&
            els.sendBtn.getBoundingClientRect().height === size.height &&
            !!document.getElementById('thinkingRow');
          els.sendBtn.click();
          const stopped = original.signal.aborted && els.sendBtn.title === 'Gönder' &&
            !document.getElementById('thinkingRow') &&
            currentConversation().messages.at(-1).text === 'İşlem kullanıcı tarafından durduruldu.';
          els.messageInput.value = 'Yeni soru';
          const next = sendMessage();
          resolveLate(response('Gecikmis yanit'));
          await first;
          const newRequestStillActive = els.sendBtn.classList.contains('is-stopping') &&
            !!document.getElementById('thinkingRow');
          resolveNext(response('Yeni yanit'));
          await next;
          const saved = currentConversation().messages;
          const historyOk = saved.map(message => message.role).join() === 'user,status,user,assistant' &&
            saved.at(-1).text === 'Yeni yanit' && !localStorage.getItem('biltek_conversations').includes('Gecikmis yanit');
          const successReset = els.sendBtn.title === 'Gönder' && !document.getElementById('thinkingRow');

          apiFetch = async () => new Response('{}', { status: 500 });
          els.messageInput.value = 'Hatali soru';
          await sendMessage();
          const errorReset = els.sendBtn.title === 'Gönder' && !document.getElementById('thinkingRow') &&
            currentConversation().messages.at(-1).isError === true;
          results.push({ mode, withFile, running, stopped, cancelMatched, newRequestStillActive, historyOk, successReset, errorReset });
        }
      }
      return results;
    })()`);
    for (const { mode, withFile, ...checks } of stopCases) {
      assert.ok(Object.values(checks).every(Boolean), JSON.stringify({ mode, withFile, ...checks }));
    }

    await evaluate(`
      currentMode = 'expert'; updateModeUI();
      els.messages.innerHTML = ''; renderAssistantMessage(window.__fixture);
    `);
    await captureFixtureViewports();

    await evaluate(`
      conversations = [{ id: 'browser-history', title: 'Tarayıcı testi', mode: 'expert',
        messages: [window.__fixture], createdAt: 1, updatedAt: 1 }];
      currentConversationId = 'browser-history';
      saveHistory();
    `);
    await send('Page.reload');
    await waitFor('document.readyState === "complete" && typeof renderAssistantMessage === "function"');
    await evaluate('loadConversation("browser-history")');
    assert.equal(await evaluate('currentConversation().messages[0].text'), report);
    assert.equal(await evaluate('document.querySelectorAll(".legal-report-section").length'), 6);
    assert.equal(await evaluate(`extractAnswer({route: 'question', rag: {answer: ${JSON.stringify(report)}}}, 'expert')`), report);
    assert.deepEqual(errors, [], 'Unhandled browser exceptions');
    console.log('PASS: 6 report sections, source cards/modal, copy, 1280/390/320px layout, citizen, legacy, XSS, empty sources, partial content, unit exclusion, mocked question/document/document_question/citizen submits, 9 safe HTTP error submits without retry, localStorage history, extraction and 4 stop/resubmit/late-response cases.');
    console.log(`Screenshots: ${artifacts}`);
  } finally {
    if (cdp && cdp.socket.readyState === WebSocket.OPEN) {
      await cdp.send('Browser.close').catch(() => {});
      cdp.socket.close();
    }
    if (browser && browser.exitCode === null) {
      await Promise.race([new Promise(resolve => browser.once('exit', resolve)), delay(2000)]);
      if (browser.exitCode === null) browser.kill();
    }
    await new Promise(resolve => server.close(resolve));
    // Only this run's own profile is removed; screenshot artifacts are retained.
    if (path.dirname(path.resolve(profile)) === path.resolve(artifacts)) {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
    }
  }
}

main().catch(error => { console.error(error.stack); process.exitCode = 1; });
