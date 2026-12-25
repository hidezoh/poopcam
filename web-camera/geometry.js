// 検出の枠を画面に重ねる位置の計算。
// 読み込んだだけでは、画面の部品に触らない (Node のテストで読み込めるように)。

/**
 * 枠を画面に重ねるための変換。video / img は object-fit: contain なので、表示されている映像の
 * 余白 (offX, offY) と、検出した画像の座標から画面の座標への倍率 (k) を求める。
 * stage は表示の大きさ、media は映像そのものの大きさ、resultWidth は検出した画像の幅。
 */
export function overlayTransform(stageW, stageH, mediaW, mediaH, resultWidth) {
  const scale = Math.min(stageW / mediaW, stageH / mediaH);
  return {
    offX: (stageW - mediaW * scale) / 2,
    offY: (stageH - mediaH * scale) / 2,
    k: (mediaW / resultWidth) * scale,
  };
}

/** 検出の枠 [x1, y1, x2, y2] (検出した画像の座標) を、画面の座標の { x, y, w, h } にする。 */
export function boxToScreen([x1, y1, x2, y2], { offX, offY, k }) {
  return { x: offX + x1 * k, y: offY + y1 * k, w: (x2 - x1) * k, h: (y2 - y1) * k };
}

/**
 * 枠のラベルの位置と幅。画面の端で切れないように横は画面の中に収め、枠の上に置けないときは
 * 枠の中に置く。textWidth は文字の幅 (measureText の結果)。
 */
export function labelPosition(x, y, textWidth, stageW) {
  const w = textWidth + 10;
  return { x: Math.max(0, Math.min(x, stageW - w)), y: y > 22 ? y - 22 : y, w };
}

/**
 * タイル (行ごとに左から並ぶ。detectWindows のタイルの分) の、隣り合うタイルが重なる帯。
 * 画面にタイルの境目を描くのに使う。列の境目は vertical。box は画像の座標の [x1, y1, x2, y2]。
 */
export function tileSeams(windows, cols, width, height) {
  const rows = windows.length / cols;
  const out = [];
  for (let c = 1; c < cols; c++) {
    out.push({ vertical: true, box: [windows[c][0], 0, windows[c - 1][2], height] });
  }
  for (let r = 1; r < rows; r++) {
    out.push({ vertical: false, box: [0, windows[r * cols][1], width, windows[(r - 1) * cols][3]] });
  }
  return out;
}
