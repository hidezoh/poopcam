// PWA の設定 (端末の localStorage に保存する)。値の正規化と、読み込み・保存をまとめる。
// 読み込んだだけでは、画面の部品にもストレージにも触らない (Node のテストで読み込めるように)。

import { ALERT_SOUNDS } from "./sounds.js";

export const STORAGE_KEY = "poop-camera-settings";
export const DEFAULTS = {
  interval: 3, backend: "auto", tiles: "4x2", facing: "environment", sound: "zundamon", showDetails: false,
};
// ブラウザ内検出のタイル分割で選べる「列x行」と「なし」。分けるときは、画像全体も 1 回見る。
// 既定の 4x2 は、高い所に置いたカメラの映像 (4K・縮めた録画・画面写真) で小さなフンが見つかる分け方。
// 「なし」は以前 "1x1" だった。以前の既定のまま保存された "1x1" は、選び直したのか区別できないので、
// 今の既定 (4x2) にする
export const TILE_LAYOUTS = ["none", "2x2", "3x2", "4x2", "4x3"];
const TILE_OVERLAP = 0.2; // 隣り合うタイルを重ねる割合 (training/video_tiles.py の既定と同じ)

export const parseSound = (v) => (ALERT_SOUNDS.includes(v) ? v : DEFAULTS.sound);
export const parseTiles = (v) => (TILE_LAYOUTS.includes(v) ? v : DEFAULTS.tiles);

/** ブラウザ内検出に渡すタイルの分け方。分けるときは、画像全体も 1 回見る (full)。 */
export function tileOptions(tiles) {
  if (tiles === "none") return { cols: 1, rows: 1, overlap: TILE_OVERLAP, full: false };
  const [cols, rows] = tiles.split("x").map(Number);
  return { cols, rows, overlap: TILE_OVERLAP, full: true };
}

/**
 * 保存した設定を読む。テストでは storage を差し替える (既定はブラウザのもの)。
 * storage は try の中で取り出す: 使えない環境 (プライベートモードなど) では、localStorage を
 * 読むだけで例外になることがある。
 * 今はない項目 (以前の、家のサーバーで検出するための設定など) は読み捨てる。
 */
export function loadSettings({ storage } = {}) {
  let saved = {};
  try {
    saved = JSON.parse((storage ?? globalThis.localStorage).getItem(STORAGE_KEY) || "{}");
  } catch { /* 初回・プライベートモード */ }
  const s = { ...DEFAULTS };
  for (const k of Object.keys(DEFAULTS)) {
    if (saved && Object.hasOwn(saved, k)) s[k] = saved[k];
  }
  s.interval = Math.max(1, Number(s.interval) || DEFAULTS.interval);
  s.tiles = parseTiles(s.tiles);
  s.sound = parseSound(s.sound);
  s.showDetails = s.showDetails === true; // 状態の欄の「詳しく」を開いているか
  return s;
}

/** 設定を保存する (保存できなくても動かす)。 */
export function saveSettings(s, storage) {
  try {
    (storage ?? globalThis.localStorage).setItem(STORAGE_KEY, JSON.stringify(s));
  } catch { /* 保存できなくても動かす */ }
}

/**
 * 設定の画面の入力 (form.elements) から、保存する設定を作る。
 * 設定の画面にない値 (「詳しく」を開いているか) は、今の設定 current から引き継ぐ。
 */
export function settingsFromForm(f, current = DEFAULTS) {
  return {
    ...current,
    interval: Math.max(1, Number(f.interval.value) || DEFAULTS.interval),
    backend: f.backend.value,
    tiles: parseTiles(f.tiles.value),
    facing: f.facing.value,
    sound: parseSound(f.sound.value),
  };
}
