const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const src = fs.readFileSync(__dirname + "/../frontend/app.js", "utf8");
const bridge = new Function("document", "location", "MutationObserver", "uid", "activeRequest",
  src.slice(src.indexOf("const officeStages"),src.indexOf("function setOffice3dOpen")) +
  "return {startOfficeRun, updateOfficeStage, finishOfficeRun}");

test("late 3D load replays document stages, skips heartbeats and handles cancellation", () => {
  let ready = false, load, changed, id = 0;
  const events = [];
  const frame = {
    addEventListener(name, fn) { load = fn; },
    contentDocument: {
      body: {}, getElementById: () => ({}),
      querySelector: selector => selector === "canvas" || !ready
    },
    contentWindow: {postMessage(event, origin) {
      assert.equal(origin, "http://localhost:5500");
      assert.equal(event.type, "BILTEK_AGENT_EVENT");
      events.push(event.payload);
    }}
  };
  class Observer {
    constructor(fn) { changed = fn; }
    observe() {}
    disconnect() {}
  }
  const api = bridge({getElementById:()=>frame}, {origin:"http://localhost:5500"}, Observer, () => ++id, null);
  const doc = {};
  api.startOfficeRun(doc, "ocr");
  api.updateOfficeStage(doc, "classification");
  load();
  api.updateOfficeStage(doc, "analysis");
  api.updateOfficeStage(doc, "analysis");
  assert.equal(events.length, 0);
  ready = true;
  changed();
  assert.equal(events.at(-1).agent, "evrak_analiz");
  for (const stage of ["rag","routing","validation"]) api.updateOfficeStage(doc, stage);
  api.finishOfficeRun(doc);
  assert.deepEqual(events.filter(e=>e.status==="working").map(e=>e.agent),
    ["ocr","classification_agent","evrak_analiz","mevzuat_rag","birim_yonlendirme","dogrulama_agent"]);
  assert.equal(events.at(-1).status,"done");
  assert.equal(events.at(-1).agent,"orchestrator");
  assert.ok(events.every(e => e.pipeline_id === 1));
  const question = {};
  api.startOfficeRun(question,"rag");
  api.finishOfficeRun(question,true);
  api.finishOfficeRun(question);
  assert.equal(events.at(-1).status,"cancelled");
  assert.equal(events.at(-1).pipeline_id,2);
});
