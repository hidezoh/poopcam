# poopcam — エージェント向けの決まり

使っていない古いスマホをペットカメラにして、犬のフンをブラウザの中で見つけ、音とバイブで知らせる PWA と、モデルの学習・公開の道具。
Claude Code (`CLAUDE.md` から読み込む) と Codex (持ち主が頼んだときの PR のレビュー) で共通の決まり。毎回読み込まれるので、短く保つ。

**古いスマホのペットカメラ (PWA のブラウザ内検出。家のサーバーなし) だけを扱う** (2026-12-03〜、`docs/decisions.md` の 35・37)。
ラズパイモード・LINE / FCM の通知は別のリポジトリに移り、家のサーバー (`poopcam-server`)・RTSP のカメラは消した。
Tapo は別のリポジトリ (hidezoh/poopcam-ipcam) で開発を続ける。新しい機能は、古いスマホの PWA と Cloudflare Workers (`deploy/cloudflare/`) に足す。

## 構成

- `web-camera/` — スマホ用 PWA (ビルドなしの素の HTML / JS)。静的ファイルを変えたら `sw.js` の VERSION を上げる
- `web-camera/detector.js` — ブラウザ内検出 (ONNX Runtime Web)。後処理とタイル分割は `detector.py` と同じ手順に保ち、
  変えたら `python tests/web/make_parity_fixture.py` で固定データを作り直して `node --test tests/web/detector.test.mjs`
- `web-camera/settings.js`・`format.js`・`geometry.js` — `app.js` から切り出した、状態を持たない部分 (設定・表示の文字列・
  画像の大きさと枠の位置の計算)。画面の部品に触らず、`tests/web/` でテストする。開始・停止・検出のループは `app.js` に置く
- `web-camera/alarm.js` — 検出したときの音を、見えている間鳴らし続ける・止める判定 (画面の部品に触らない。時計を差し替えてテストする)
- `scripts/prepare_web.py` — `web-camera/vendor/` (ONNX Runtime Web + モデル、Git 管理外) を作る
- `models/latest.json` — 配る「最新のモデル」を決める一覧ファイル (PR で更新する)。読む処理は `src/poopcam/model_manifest.py`、
  書式は `docs/publish-model.md`
- `src/poopcam/detector.py` — YOLOv8 ONNX 推論 (前処理 letterbox、後処理 + numpy NMS)。`TiledDetector` が範囲の切り出しと
  タイル分割をかぶせる。ブラウザ内検出と同じ手順を Python で持ち、動画での評価 (`training/video_tiles.py`) と固定データに使う
- `deploy/cloudflare/` — 公開版の PWA (Cloudflare Workers) の `_headers`・`wrangler.jsonc` と、公開用のフォルダを作る
  `build-site.sh`。`main` で `.github/workflows/deploy-pwa.yml` が公開し直す (secret がなければ飛ばす)。
  公開版の確認は `scripts/check_pwa.py`。アカウントに紐づく URL を Actions のログに出さない
- `training/` — ultralytics での学習と ONNX エクスポート (PC 用。`src/` から import しない)。
  `video_tiles.py` は固定カメラの動画からタイルの学習データを作る・評価する

## 守ること

- **`src/` に PyTorch / ultralytics を依存させない。** 推論は ONNX Runtime + numpy + OpenCV のみ。
- 外部 API 呼び出しは `requests.Session` を注入できる形にし、テストは偽セッションで行う (実 API を叩かない)。
- 秘密情報 (`.env`、`secrets/`) と `*.onnx` (`poop.onnx` だけは例外) / `*.pt` / 学習画像 / `web-camera/vendor/` はコミットしない。
- 古いスマホの CPU・電池・発熱が限られる前提で書く (間隔をあけた推論、タイルの数)。
- PWA は HTTPS (secure context) 前提。実行時に外部 CDN を読まない (ONNX Runtime Web は `vendor/` に固定ハッシュで置く)。
  古いスマホのブラウザで動く範囲で書く。映像は端末の外に出さない。
- **公開リポジトリ。** メールアドレス・アカウントに紐づく URL・ローカルの絶対パス・家の映像と、そこから作ったデータや
  モデルは、コミット・PR・Issue のどこにも書かない。ONNX を公開するときは `training/strip_onnx_metadata.py` でパスを消す。

## 開発コマンド

```bash
uv venv && uv pip install -e ".[dev]"   # または python -m venv .venv && pip install -e ".[dev]"
pytest                                  # テスト
ruff check .                            # lint
node --test tests/web/*.test.mjs       # ブラウザ内検出の後処理・タイル分割、検出したときの音と鳴らし続ける判定
python scripts/prepare_web.py           # web-camera/vendor/ を作る (一覧ファイルの版のモデル)
python -m http.server 8000 -d web-camera  # PWA を http://localhost:8000 で試す
```

CI (`.github/workflows/ci.yml`) が PR ごとに上の 3 つ (ruff・pytest・node) を動かし、スキップしたテストがあると失敗にする。
Python と Node の準備・版は `.github/actions/` にまとめてある。

## 規約

- Python 3.11+。型ヒントを付ける。行長 100。
- コメント・ドキュメント・コミットメッセージ・PR・Issue は日本語。コミットは `種別: 要約` で、目的ごとに分ける。
- 検出モデルの差し替えはコード変更なし (一覧ファイル `models/latest.json` の更新) で済む状態を保つ。

## 作業の進め方

- 不具合は、直す前のコードで再現してから直し、直したあとと比べる。ブラウザは Playwright で確かめる (カメラは canvas の映像で代用)。
- PR は `main` に対して作り、`main` へ直接 push しない。前の PR の上に作るときは下書きにし、前の PR のマージ直後に
  ベースを `main` に替える (積んだ PR の修正が `main` に入らなかったことがある)。
- PR を出したら、CI を見張る。**Codex の自動レビューは止めた** (2026-12-05)。持ち主が `@codex review` と
  頼んだときだけ Codex の指摘が来る (エージェントからは頼まない)。指摘は、再現 → 修正 → 指摘ごとに返信。
  未対応の指摘があるうちは「マージできる」と言わない (GitHub の MERGEABLE は、衝突がないことしか表さない)。
- 複数のファイルにまたがるリファクタリングは、先に計画 (どのファイルを、どの順で変えるか、各段階で何を確かめるか、
  戻し方) を出して、承認を得てから着手する。Claude Code では `/refactor-plan` で作る (出典は `NOTICE.md`)。
  既存のテスト (`pytest`・`node --test tests/web/*.test.mjs`) が通ることを、各段階で確かめる。
- 次にやることは GitHub の Issue に、決めたことの理由と計測の記録は `docs/decisions.md` に書く。ここには書かない。
- **自律的な開発 (autodev)**: GitHub Actions の `autodev-*.yml` で、Claude が計画 (Issue) → 実装 (PR) →
  指摘への対応を回す。動かすのも (手動のみ)、マージも持ち主。指示は `.github/autodev/`、仕組みは `docs/autodev.md`。
  Claude は `.github/workflows/` と `.github/autodev/` を変えない。

## 参照

- 決めたことと理由・計測の記録: `docs/decisions.md`。次にやること: GitHub の Issue
- 学習・追加学習・評価: `training/README.md`。モデルの公開: `docs/publish-model.md`
- 自律的な開発 (計画 → 実装 → 対応を回す GitHub Actions): `docs/autodev.md`
- 競合調査: `docs/competitors.md`。Cloudflare での公開: `docs/deploy-cloudflare.md`。用意するもの: `docs/hardware.md`
