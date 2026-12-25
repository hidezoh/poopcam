// web-camera/app.js の状態の欄のテスト。app.js をそのまま Node で動かし、画面の部品・カメラ・通信は偽物にする
// (ブラウザがなくても、AI の読み込みとカメラの起動が重なったときの表示を確かめられる)。
// 実行: node --test tests/web/app-state.test.mjs
import assert from "node:assert/strict";
import test from "node:test";

import { IDLE_TEXT, PREPARING_TEXT } from "../../web-camera/format.js";

const DENIED_TEXT = "カメラを起動できません: NotAllowedError";
const INFO = { name: "test", version: 1, names: ["Poop"], target_classes: ["Poop"], url: "models/test.onnx" };

/** 画面の部品の偽物。app.js が使うものだけを持つ。 */
class FakeElement {
  constructor() {
    this.listeners = {};
    this.textContent = "";
    this.className = "";
    this.hidden = false;
    this.open = false;
    this.clientWidth = this.clientHeight = 100;
    this.videoWidth = this.videoHeight = 640;
    const classes = new Set();
    this.classList = {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
    };
  }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  click() { return this.listeners.click(); }
  removeAttribute() {}
  load() {}
  async play() {}
  pause() {}
  getContext() { return { setTransform() {}, clearRect() {} }; }
}

/** 待っている処理 (Promise の続き) をすべて進める。 */
const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };

let loads = 0;

/**
 * app.js を新しく読み込む。1 回目の model.json (開いたときの表示用) はすぐ返し、2 回目から (AI の読み込み) は
 * releaseAi() まで返さない。camera.error を入れると、カメラを起動できない。
 * saveData (データセーバー) なら、開いただけでは AI を読み込まない。
 */
async function loadApp(t, { saveData = false } = {}) {
  const elements = new Map();
  const $ = (id) => {
    if (!elements.has(id)) elements.set(id, new FakeElement());
    return elements.get(id);
  };
  const camera = { error: null };
  const waiting = [];
  let infoRequests = 0;
  const fakes = {
    document: { getElementById: $, addEventListener() {}, createElement: () => new FakeElement() },
    window: {
      isSecureContext: true,
      devicePixelRatio: 1,
      addEventListener() {},
      AudioContext: class { resume() {} },
    },
    navigator: {
      connection: { saveData },
      mediaDevices: {
        async getUserMedia() {
          if (camera.error) throw camera.error;
          return { getTracks: () => [{ stop() {} }] };
        },
      },
    },
    localStorage: { getItem: () => null, setItem() {} },
    fetch: async (url) => {
      assert.equal(url, "vendor/model.json"); // モデルまでは進まない (vendor/ の ONNX Runtime は、テストでは置かない)
      if (++infoRequests > 1) await new Promise((r) => waiting.push(r));
      return new Response(JSON.stringify(INFO));
    },
  };
  for (const [key, value] of Object.entries(fakes)) {
    const before = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
    t.after(() => (before ? Object.defineProperty(globalThis, key, before) : delete globalThis[key]));
  }
  await import(`../../web-camera/app.js?load=${++loads}`); // 状態を持つので、テストごとに読み込み直す
  await settle();
  return {
    camera,
    /** AI の読み込みを始めたか。 */
    aiRequested: () => infoRequests > 1,
    state: () => $("state").textContent,
    toggle: async () => { $("toggle").click(); await settle(); },
    /** AI の読み込みを次の段階に進める (「ONNX Runtime を読み込み中」が届く)。 */
    releaseAi: async () => {
      assert.ok(waiting.length > 0, "AI の読み込みが始まっていない");
      waiting.splice(0).forEach((r) => r());
      await settle();
    },
  };
}

const denied = () => Object.assign(new Error("denied"), { name: "NotAllowedError" });

test("押してから読み込むとき (データセーバー): AI の読み込み中にカメラを起動できなかったら、あとから読み込みが進んでも、失敗の表示を残す", async (t) => {
  const app = await loadApp(t, { saveData: true });
  await app.toggle(); // 監視を開始 (AI を読み込み始める)
  assert.equal(app.state(), PREPARING_TEXT);
  await app.toggle(); // 読み込みの途中で止める
  app.camera.error = denied();
  await app.toggle(); // もう一度開始したが、カメラを使えない
  assert.equal(app.state(), DENIED_TEXT);
  await app.releaseAi();
  assert.equal(app.state(), DENIED_TEXT);
});

test("押してから読み込むとき (データセーバー): AI の読み込み中に監視を止めたら、あとから読み込みが進んでも、「停止中」のまま", async (t) => {
  const app = await loadApp(t, { saveData: true });
  await app.toggle();
  await app.toggle();
  assert.equal(app.state(), IDLE_TEXT);
  await app.releaseAi();
  assert.equal(app.state(), IDLE_TEXT);
});

test("押してから読み込むとき (データセーバー): AI の読み込み中に監視を始め直したら、「準備しています」に戻る", async (t) => {
  const app = await loadApp(t, { saveData: true });
  await app.toggle();
  await app.toggle();
  assert.equal(app.state(), IDLE_TEXT);
  await app.toggle();
  assert.equal(app.state(), PREPARING_TEXT);
  await app.toggle(); // 検出の繰り返し (タイマー) を残さない
});

test("開いたらすぐ AI を読み込み始める", async (t) => {
  const app = await loadApp(t);
  assert.ok(app.aiRequested());
  assert.equal(app.state(), PREPARING_TEXT);
});

test("データセーバーなら、開いただけでは AI を読み込まない", async (t) => {
  const app = await loadApp(t, { saveData: true });
  assert.ok(!app.aiRequested());
  assert.equal(app.state(), IDLE_TEXT);
});

test("先読みの途中にカメラを起動できなかったら、あとから読み込みが進んでも、失敗の表示を残す", async (t) => {
  const app = await loadApp(t);
  app.camera.error = denied();
  await app.toggle();
  assert.equal(app.state(), DENIED_TEXT);
  await app.releaseAi();
  assert.equal(app.state(), DENIED_TEXT);
});

test("先読みの途中で監視を始めて止めたら、読み込みを続けていることを出す", async (t) => {
  const app = await loadApp(t);
  await app.toggle();
  await app.toggle();
  assert.equal(app.state(), PREPARING_TEXT);
});
