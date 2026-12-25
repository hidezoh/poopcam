// web-camera/settings.js のテスト。localStorage は偽物に差し替える。
// 実行: node --test tests/web/*.test.mjs
import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULTS, STORAGE_KEY, loadSettings, parseSound, parseTiles, saveSettings, settingsFromForm, tileOptions,
} from "../../web-camera/settings.js";

/** localStorage の偽物。getItem / setItem を投げるようにもできる (プライベートモードなど)。 */
function fakeStorage(initial = {}, { failGet = false, failSet = false } = {}) {
  const data = new Map(Object.entries(initial));
  return {
    data,
    getItem(k) { if (failGet) throw new Error("SecurityError"); return data.has(k) ? data.get(k) : null; },
    setItem(k, v) { if (failSet) throw new Error("QuotaExceededError"); data.set(k, String(v)); },
  };
}

const load = (stored, opts = {}) => {
  const storage = fakeStorage(stored === undefined ? {} : { [STORAGE_KEY]: JSON.stringify(stored) }, opts);
  return { s: loadSettings({ storage }), storage };
};

test("保存がなければ既定値", () => {
  const { s, storage } = load(undefined);
  assert.deepEqual(s, DEFAULTS);
  assert.equal(storage.data.size, 0); // 読むだけでは保存しない
});

test("選べない値は直す (タイルと音は既定、間隔は 1 秒以上)", () => {
  const { s } = load({ tiles: "9x9", sound: "bogus", interval: 0 });
  assert.equal(s.tiles, "4x2");
  assert.equal(s.sound, "zundamon");
  assert.equal(s.interval, 3);
  assert.equal(load({ interval: "2" }).s.interval, 2);
});

test("以前の既定のまま保存された「なし」(1x1) は、今の既定 (4x2) にする。今の「なし」はそのまま", () => {
  assert.equal(load({ tiles: "1x1" }).s.tiles, "4x2");
  assert.equal(load({ tiles: "none" }).s.tiles, "none");
});

test("選べる値はそのまま", () => {
  const { s } = load({ tiles: "3x2", sound: "alarm", facing: "user", backend: "wasm" });
  assert.deepEqual(s, { ...DEFAULTS, tiles: "3x2", sound: "alarm", facing: "user", backend: "wasm" });
});

test("以前の、家のサーバーで検出するための設定 (見張る場所・トークンなど) は読み捨てる", () => {
  const { s } = load({
    place: "server", source: "server", transport: "http", token: "abc", cameraId: "garden", maxSide: 1920, sound: "siren",
  });
  assert.deepEqual(s, { ...DEFAULTS, sound: "siren" });
});

test("「詳しく」を開いているかを覚える (true のときだけ開く)", () => {
  assert.equal(load({ showDetails: true }).s.showDetails, true);
  assert.equal(load({ showDetails: "yes" }).s.showDetails, false);
  assert.equal(load(undefined).s.showDetails, false);
});

test("壊れた保存・読めない localStorage (プライベートモードなど) は既定値", () => {
  assert.deepEqual(loadSettings({ storage: fakeStorage({ [STORAGE_KEY]: "{not json" }) }), DEFAULTS);
  assert.deepEqual(loadSettings({ storage: fakeStorage({ [STORAGE_KEY]: "null" }) }), DEFAULTS);
  assert.deepEqual(load({ sound: "siren" }, { failGet: true }).s, DEFAULTS);
});

test("保存できなくても例外にしない", () => {
  assert.doesNotThrow(() => saveSettings({ a: 1 }, fakeStorage({}, { failSet: true })));
});

test("値の正規化", () => {
  assert.deepEqual(["none", "3x2", "4x3", "5x5", undefined].map(parseTiles), ["none", "3x2", "4x3", "4x2", "4x2"]);
  assert.deepEqual(["siren", "off", "nope"].map(parseSound), ["siren", "off", "zundamon"]);
  assert.deepEqual(tileOptions("4x2"), { cols: 4, rows: 2, overlap: 0.2, full: true }); // 分けるときは全体も見る
  assert.deepEqual(tileOptions("none"), { cols: 1, rows: 1, overlap: 0.2, full: false });
});

test("設定の画面の入力から、保存する設定を作る", () => {
  const form = (v) => Object.fromEntries(Object.entries(v).map(([k, x]) => [k, { value: x }]));
  const base = { interval: "2", backend: "wasm", tiles: "4x2", facing: "user", sound: "siren" };
  assert.deepEqual(settingsFromForm(form(base)), {
    interval: 2, backend: "wasm", tiles: "4x2", facing: "user", sound: "siren", showDetails: false,
  });
  // 設定の画面にない値 (「詳しく」を開いているか) は、今の設定から引き継ぐ
  assert.equal(settingsFromForm(form(base), { ...DEFAULTS, showDetails: true }).showDetails, true);
  // 空の間隔、1 未満の間隔、選べない値
  const odd = settingsFromForm(form({ ...base, interval: "", tiles: "9x9", sound: "x" }));
  assert.equal(odd.interval, 3);
  assert.equal(odd.tiles, "4x2");
  assert.equal(odd.sound, "zundamon");
  assert.equal(settingsFromForm(form({ ...base, interval: "0.5" })).interval, 1);
});
