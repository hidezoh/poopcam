# 自律的な開発 (autodev)

Claude が、**次にやることを決めて Issue を立て、実装して PR を出し、レビューの指摘に対応する**までを、
GitHub Actions の上で進める仕組みです。**動かすのは持ち主で (手動の実行だけ)、マージも持ち主がします**
(定期の実行も、自動のマージもしません)。

レビューは、実装した Claude が PR を出す前に、新しいサブエージェントに頼みます。Codex の自動レビューは止めました
(2026-12-05)。持ち主が PR に `@codex review` と書いたときだけ Codex の指摘が来て、それには「対応」が応えます。

## 流れ

```mermaid
flowchart LR
  plan["autodev 計画 (手動)"] -->|Issue を立てる| ready["Issue: autodev:ready"]
  plan -->|人の手が要る| human["Issue: autodev:needs-human"]
  ready --> impl["autodev 実装 (手動)"]
  impl -->|サブエージェントのレビューのあと、PR を出す| pr["PR: autodev"]
  pr --> ci["CI と持ち主のコメント"]
  ci --> follow["autodev 対応 (手動)"]
  follow -->|直して push| ci
  pr --> owner["持ち主がマージ"]
```

| ワークフロー | いつ | すること | Claude を呼ばないとき |
|---|---|---|---|
| `autodev-plan.yml` (計画) | 手動 | 方針 (`docs/decisions.md`・README・持ち主の Issue) を読み、次にやることを多くても 2 件 Issue にする。終わったら実装を呼ぶ | 実装を待つ Issue が 3 件以上ある。autodev の開いた Issue が 8 件以上ある |
| `autodev-implement.yml` (実装) | 手動 (Issue の番号を指定できる)。計画が終わったときにも動く | `autodev:ready` の Issue を 1 つ選び、ブランチ `autodev/issue-<番号>` で実装し、テストを通し、サブエージェントのレビューを受けてから PR を出す | autodev の開いた PR が 2 件以上ある。実装できる Issue がない (前提の Issue が開いている、など) |
| `autodev-followup.yml` (対応) | 手動 (PR の番号を指定できる) | 持ち主 (と、持ち主が頼んだときの Codex) の新しい書き込み、CI の失敗、`main` との衝突に対応して push する | 対応することがない。同じ PR で 6 回対応した |

Claude を呼ぶかどうかは、先に `scripts/autodev.py` が GitHub の様子を見て決めます (Claude を使わないので、
費用はかかりません)。Claude への指示は `.github/autodev/` の `plan.md`・`implement.md`・`followup.md` です。

## ラベル

ワークフローが、なければ作ります。

| ラベル | 意味 | 付ける人 |
|---|---|---|
| `autodev` | Claude が自律的に扱う Issue・PR | Claude |
| `autodev:ready` | Claude が実装してよい。**外すと、実装しない** | Claude・持ち主 |
| `autodev:in-progress` | 実装している | ワークフロー |
| `autodev:needs-human` | 人の手か判断が要る。Claude は進めない | Claude・ワークフロー |
| `autodev:hold` | 持ち主が止めている。Claude は触らない | 持ち主 |

- 持ち主の Issue を Claude に任せたいときは、`autodev:ready` を付けます (次の実装で拾われます)。
- `autodev:needs-human` の Issue は、人の作業を済ませるか判断を書いてから、ラベルを `autodev:ready` に付け替えます。
- 実装が PR を出さずに終わったときは、ワークフローが `autodev:needs-human` にして、実行の記録へのリンクを書きます。

## 持ち主がすること

### はじめに 1 回

1. **Claude の GitHub App を、このリポジトリに入れる** (https://github.com/apps/claude)。Claude はこの App の
   トークンで push し、PR を作ります。`GITHUB_TOKEN` で作った PR では CI が動かないためです。
2. **Claude を動かす secret を置く** (Settings → Secrets and variables → Actions → Secrets)。どちらか 1 つ:
   - `CLAUDE_CODE_OAUTH_TOKEN`: Claude の Pro / Max のプランで動かす。手元で `claude setup-token` を実行して作る。
   - `ANTHROPIC_API_KEY`: API の従量課金で動かす。
3. **`main` を守る** (Settings → Rules → Rulesets)。`main` に、「PR を通さない変更を禁じる」と
   「force push を禁じる」を付けます。Claude には `main` への push とマージを許していませんが、
   禁じるコマンドの一覧には抜け道があり (`main` に切り替えてから push する、など)、トークンの権限でも
   止められないので、GitHub の側で止めるのが本命です。
4. **Codex の自動レビューを切る** (Codex の設定)。リポジトリのファイルには、自動レビューを入れる設定がありません。

### いつも

3 つとも、定期の実行はしません (Actions の時間を使わないため)。Actions の画面で、ワークフローを選んで
「Run workflow」を押すか、`gh workflow run` で動かします。

```bash
gh workflow run autodev-plan.yml                 # 計画 (終わると、実装も動く)
gh workflow run autodev-implement.yml -f issue=  # 実装 (番号を入れると、その Issue)
gh workflow run autodev-followup.yml -f pr=      # 対応 (番号を入れると、その PR)
```

- 出てきた PR を読み、マージするか決める。直してほしいことは、PR にコメントしてから「対応」を動かします。
- 止めたいときは、Issue・PR に `autodev:hold` を付ける。動かさなければ、何も進みません。
- 人の作業が要る Issue (`autodev:needs-human`) を片付ける。

## 設定 (Variables)

| 名前 | 既定 | 意味 |
|---|---|---|
| `AUTODEV_PLAN_COUNT` | 2 | 1 回の計画で立てる Issue の数の上限 |
| `AUTODEV_MAX_READY` | 3 | 実装を待つ Issue がこれより少ないときだけ計画する |
| `AUTODEV_MAX_OPEN_ISSUES` | 8 | autodev の開いた Issue がこれ以上なら計画しない |
| `AUTODEV_MAX_OPEN_PRS` | 2 | autodev の開いた PR がこれ以上なら、次の実装を始めない |
| `AUTODEV_MAX_FOLLOWUPS` | 6 | 1 つの PR で対応を繰り返す回数の上限 |
| `AUTODEV_OWNER` | リポジトリの持ち主 | 信じる人 (Issue の書き手・レビューする人) |
| `AUTODEV_BOTS` | `claude[bot]` | Claude の名前 (Claude が立てた Issue も扱う) |
| `AUTODEV_REVIEWERS` | `chatgpt-codex-connector[bot]` | 持ち主のほかに、指摘に対応するレビューの書き手 (持ち主が `@codex review` と頼んだときの Codex) |

置いていないとき (Actions は空の文字列で渡します) は、既定を使います。

## GitHub のトークン

既定では、Claude の GitHub App のトークンを使います (コミットと PR は `claude[bot]` の名前になります)。
持ち主の名前で書き込ませたいときは、このリポジトリだけに絞った fine-grained の個人のトークン
(Contents・Issues・Pull requests の読み書き) を secret `AUTODEV_GH_TOKEN` に置きます。置くと、Claude は持ち主の名前で書き込みます。Claude の書き込みは、
本文の `<!-- autodev -->` の印で見分けているので、どちらでも動きます。

## 安全のために決めたこと

- **信じる入力を絞る。** 公開リポジトリなので、誰でも Issue やコメントを書けます。扱う Issue は、持ち主か
  Claude が立てたものだけ。実装するのは `autodev:ready` (書き込みの権限がないと付けられない) のものだけ。
  PR への対応のきっかけにするのは、持ち主と (持ち主が頼んだときの) Codex の書き込みだけ。
- **信じない書き込みを、実装と対応の Claude に読ませない。** コメントに指示を書いて Claude を動かそうとする人が
  いるかもしれないためです。コメントは `python scripts/autodev.py comments <番号>` で、持ち主・Claude・
  `AUTODEV_REVIEWERS` のものだけを読ませます (書き手は名前で見分けます。`<!-- autodev -->` の印は誰でも書けます)。
  `gh pr view --comments` などは、禁じる一覧に入れてあります。計画の Claude は、ほかの人の Issue も材料として
  読みますが、そこから立てた Issue には `autodev:needs-human` を付け、持ち主が読んでから実装に回します。
- **マージ・承認・`main` への push・force push をさせない。** Claude に許すコマンドの一覧 (`--allowedTools`) に
  入れず、禁じる一覧 (`--disallowedTools`) にも入れます (`HEAD:main`・`+` の付いた push・後ろに付けた `--force`・
  `--all`・`--mirror` も)。push できるのは、実装では `autodev/issue-<番号>`、対応ではその PR のブランチの 1 つだけです (ほかの引数は付けられません)。
  `gh api` は許さず、行へのコメントへの返信は `python scripts/autodev.py reply <PR> <id> <ファイル>` で書かせます
  (対応している PR だけ)。
- **対応では、指示 (`followup.md`) と `scripts/autodev.py` を、ワークフローの版から写して使う。** 対応は PR の
  ブランチをチェックアウトするので、そのブランチのものは `main` より古いことがあります。Claude を呼ぶ前に
  `$RUNNER_TEMP/autodev/` (作業フォルダの外。PR にコミットされない) に写し、そちらを読ませ・動かさせます。
- **何でも動かせるコマンドを許さない。** `python`・`node`・`find` などを丸ごとは許さず、テスト・lint・決まった
  スクリプト (`python -m pytest`・`ruff check`・`node --test`・`python scripts/autodev.py comments` など) だけを
  許します。ただし、自分で書いたテストを pytest で動かすのは仕事のうちなので、コードを動かす道はなくせません。
  守りの本命は、信じない書き込みを読ませないこと・`main` の保護・持ち主がマージの前に読むこと、です。
  `tests/test_autodev_workflows.py` が、許す・禁じるコマンドの一覧を確かめます。
- **使う Action を、コミットの SHA で固定する** (`anthropics/claude-code-action@<SHA> # v1.0.290`)。
  版を上げるときは、公開から 2 週間以上たった版の SHA に書き換えます。調べ方 (注釈付きのタグは `^{}` の行):
  `git ls-remote https://github.com/anthropics/claude-code-action 'refs/tags/v1.*'`
- **Claude は自分の動き方を変えない。** `.github/workflows/` と `.github/autodev/` は変えず、要るときは人に渡します。
- **費用に上限を付ける。** 呼ぶ前に、要るかを確かめます。開いた PR と Issue の数、1 回の手数 (`--max-turns`)、
  時間 (`timeout-minutes`)、同じ PR での対応の回数に上限があります。
- Actions のログは誰でも読めるので、Claude の出力の全文は出しません (`show_full_output` は既定の `false`)。

## うまく動かないとき

- PR に CI が動かない: Claude の GitHub App が入っているか、`AUTODEV_GH_TOKEN` が正しいかを確かめます。
- Issue が `autodev:needs-human` になった: Issue のコメントの、実行の記録を読みます。
- 同じ PR で対応が止まった: 6 回対応して止まっています。PR を読んで、直すか、閉じるかを決めます。
