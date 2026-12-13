"""Claude が自律的に開発を回すための、GitHub の様子を見て次の仕事を決める処理 (docs/autodev.md)。

GitHub Actions の autodev-*.yml が、Claude を呼ぶ前に動かす。Claude を呼ぶかどうかと、
どの Issue・PR を渡すかを、ここで (Claude を使わずに) 決める。
呼ぶ必要がないときに、費用をかけないため。

    python scripts/autodev.py ensure-labels     # autodev のラベルがなければ作る
    python scripts/autodev.py plan-needed       # 計画 (Issue を立てる) を動かすか
    python scripts/autodev.py next-issue        # 次に実装する Issue の番号 (なければ空)
    python scripts/autodev.py followup-target   # 指摘・CI の失敗・衝突に対応する PR の番号
    python scripts/autodev.py comments 12       # Issue・PR の、信じる書き手の書き込みだけを出す
    python scripts/autodev.py reply 12 34 r.md  # PR #12 の行へのコメント 34 に、r.md で返信する

結果は標準出力と、GitHub Actions の出力 ($GITHUB_OUTPUT) に `名前=値` で書く (なければ値は空)。
理由は標準エラーに書く。`comments` と `reply` は、Claude を呼んだ後に Claude が動かす
(`comments` は、Claude が読むための文章を標準出力に書く。`reply` は、何でも呼べる `gh api` を
Claude に許さずに、行へのコメントに返信させるためのもの)。

信じる入力を絞る (公開リポジトリなので、誰でも Issue やコメントを書ける):
- Issue は、持ち主 (`AUTODEV_OWNER`) か Claude (`AUTODEV_BOTS`) が立てたものだけを扱う。
- 実装するのは、`autodev:ready` のラベルが付いたものだけ
  (ラベルは、書き込みの権限がある人しか付けられない)。
- PR への対応のきっかけにするのは、持ち主と、持ち主が頼んだときの Codex (`AUTODEV_REVIEWERS`)
  の書き込みだけ。
- Claude に読ませるコメントも、持ち主・Claude・`AUTODEV_REVIEWERS` のものだけ (`comments`)。
  ほかの人のコメントに書いた指示で、Claude を動かされないため。

設定 (環境変数。リポジトリの Variables から渡す):
- AUTODEV_MAX_READY (既定 3): 実装を待つ Issue がこの数より少ないときだけ、計画を動かす
- AUTODEV_MAX_OPEN_ISSUES (既定 8): autodev の開いた Issue がこの数以上なら、計画を動かさない
- AUTODEV_MAX_OPEN_PRS (既定 2): autodev の開いた PR がこの数以上なら、次の実装を始めない
- AUTODEV_MAX_FOLLOWUPS (既定 6): 1 つの PR で、指摘などへの対応をこの回数より多く繰り返さない
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import requests

TIMEOUT_SEC = 30
PER_PAGE = 100

# Claude が書いたコメント・Issue・PR の本文に入れる印。持ち主の書き込みと見分けるために使う
# (持ち主のトークンで動かしたときは、書いた人の名前では見分けられないため)。
MARK = "<!-- autodev -->"
# 指摘などへの対応を 1 回したときに、Claude が PR に残すコメントの印 (回数を数える)
FOLLOWUP_MARK = "<!-- autodev:followup -->"

LABEL_AUTODEV = "autodev"
LABEL_READY = "autodev:ready"
LABEL_IN_PROGRESS = "autodev:in-progress"
LABEL_NEEDS_HUMAN = "autodev:needs-human"
LABEL_HOLD = "autodev:hold"

LABELS: dict[str, tuple[str, str]] = {
    LABEL_AUTODEV: ("5319e7", "Claude が自律的に扱う Issue・PR"),
    LABEL_READY: ("0e8a16", "Claude が実装してよい (外すと実装しない)"),
    LABEL_IN_PROGRESS: ("fbca04", "Claude が実装している"),
    LABEL_NEEDS_HUMAN: ("d93f0b", "人の手か判断が要る。Claude は進めない"),
    LABEL_HOLD: ("b60205", "持ち主が止めている。Claude は触らない"),
}

# Issue・PR を、Claude が手を出さないものにするラベル
STOP_LABELS = {LABEL_HOLD, LABEL_NEEDS_HUMAN}

# 失敗を見ないチェック (autodev のワークフロー自身)
IGNORED_CHECK_PREFIXES = ("autodev",)
FAILED_CONCLUSIONS = {"failure", "timed_out", "startup_failure"}

# 対応のきっかけにしない書き込み (指摘がない、と言っているだけのもの・レビューを頼むだけのもの)
NO_ACTION_PATTERNS = (
    re.compile(r"Didn't find any major issues", re.IGNORECASE),
    re.compile(r"^\s*@codex\s+review\s*$", re.IGNORECASE),
)

# 「前提: #12、#34」の行。ほかのリポジトリの番号 (owner/repo#2) は数えない
PREREQ_LINE = re.compile(r"^\s*(?:\*\*)?前提(?:\*\*)?\s*[:：](.*)$", re.MULTILINE)
ISSUE_REF = re.compile(r"(?<![\w/])#(\d+)\b")
CLOSES_REF = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", re.IGNORECASE
)
BRANCH_ISSUE = re.compile(r"^autodev/issue-(\d+)(?:\b|-)")


@dataclass(frozen=True)
class Config:
    repo: str
    owner: str
    bots: frozenset[str]
    reviewers: frozenset[str]
    max_ready: int = 3
    max_open_issues: int = 8
    max_open_prs: int = 2
    max_followups: int = 6

    @property
    def trusted_authors(self) -> frozenset[str]:
        return frozenset({self.owner}) | self.bots

    @property
    def trusted_reviewers(self) -> frozenset[str]:
        return frozenset({self.owner}) | self.reviewers

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        repo = env.get("GITHUB_REPOSITORY", "")
        if "/" not in repo:
            raise SystemExit("GITHUB_REPOSITORY (owner/repo) がありません")
        return cls(
            repo=repo,
            owner=env.get("AUTODEV_OWNER") or repo.split("/", 1)[0],
            # 空でも既定を使う (Actions は、置いていない Variables を空の文字列で渡す)
            bots=_names(env.get("AUTODEV_BOTS") or "claude[bot]"),
            reviewers=_names(env.get("AUTODEV_REVIEWERS") or "chatgpt-codex-connector[bot]"),
            max_ready=_int(env, "AUTODEV_MAX_READY", 3),
            max_open_issues=_int(env, "AUTODEV_MAX_OPEN_ISSUES", 8),
            max_open_prs=_int(env, "AUTODEV_MAX_OPEN_PRS", 2),
            max_followups=_int(env, "AUTODEV_MAX_FOLLOWUPS", 6),
        )


def _names(value: str) -> frozenset[str]:
    return frozenset(n.strip() for n in value.split(",") if n.strip())


def _positive(raw: str) -> int:
    if not raw.isdigit() or int(raw) <= 0:
        raise argparse.ArgumentTypeError(f"1 以上の整数で書いてください (今は {raw!r})")
    return int(raw)


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise SystemExit(f"{key} は整数で書いてください (今は {raw!r})") from e
    if value < 0:
        raise SystemExit(f"{key} は 0 以上にしてください (今は {value})")
    return value


class GitHub:
    """GitHub の REST API を読む。テストでは偽のセッションを渡す (実際の API は叩かない)。"""

    def __init__(self, repo: str, token: str = "", *, api_url: str = "https://api.github.com",
                 session: requests.Session | None = None) -> None:
        self.repo = repo
        self.api_url = api_url.rstrip("/")
        self.session = session or requests.Session()
        self.headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            self.headers["Authorization"] = f"Bearer {token}"

    def _url(self, path: str) -> str:
        return f"{self.api_url}/repos/{self.repo}/{path.lstrip('/')}"

    def get(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        r = self.session.get(self._url(path), headers=self.headers, params=params,
                             timeout=TIMEOUT_SEC)
        r.raise_for_status()
        return r.json()

    def get_all(self, path: str, params: Mapping[str, Any] | None = None,
                key: str | None = None) -> list[Any]:
        """ページを順に読む。key があれば、各ページの JSON のその項目を並べる (check-runs など)。"""
        items: list[Any] = []
        page = 1
        while True:
            data = self.get(path, {**(params or {}), "per_page": PER_PAGE, "page": page})
            chunk = data.get(key, []) if key else data
            items.extend(chunk)
            if len(chunk) < PER_PAGE:
                return items
            page += 1

    def post(self, path: str, body: Mapping[str, Any]) -> Any:
        r = self.session.post(self._url(path), headers=self.headers, json=dict(body),
                              timeout=TIMEOUT_SEC)
        r.raise_for_status()
        return r.json()


# ---- 判断 (GitHub に触らない。テストで確かめる) ----


def label_names(item: Mapping[str, Any]) -> set[str]:
    return {lb["name"] for lb in item.get("labels", [])}


def is_pr(item: Mapping[str, Any]) -> bool:
    return "pull_request" in item


def author(item: Mapping[str, Any]) -> str:
    return (item.get("user") or {}).get("login", "")


def prerequisites(body: str | None) -> set[int]:
    """本文の「前提:」の行にある、このリポジトリの Issue の番号。"""
    nums: set[int] = set()
    for line in PREREQ_LINE.findall(body or ""):
        nums.update(int(n) for n in ISSUE_REF.findall(line))
    return nums


def issues_of_pr(pr: Mapping[str, Any]) -> set[int]:
    """PR が扱っている Issue の番号 (ブランチ名 autodev/issue-N と、本文の Closes #N)。"""
    nums = {int(n) for n in CLOSES_REF.findall(pr.get("body") or "")}
    head = (pr.get("head") or {}).get("ref", "")
    m = BRANCH_ISSUE.match(head)
    if m:
        nums.add(int(m.group(1)))
    return nums


def autodev_prs(open_items: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [i for i in open_items if is_pr(i) and LABEL_AUTODEV in label_names(i)]


def trusted_issues(open_items: Iterable[Mapping[str, Any]],
                   cfg: Config) -> list[Mapping[str, Any]]:
    return [i for i in open_items if not is_pr(i) and author(i) in cfg.trusted_authors]


def plan_needed(open_items: list[Mapping[str, Any]], cfg: Config) -> tuple[bool, str]:
    issues = trusted_issues(open_items, cfg)
    ready = [i for i in issues if label_names(i) & {LABEL_READY, LABEL_IN_PROGRESS}
             and not label_names(i) & STOP_LABELS]
    mine = [i for i in issues if LABEL_AUTODEV in label_names(i)]
    if len(mine) >= cfg.max_open_issues:
        return False, (f"autodev の開いた Issue が {len(mine)} 件 (上限 {cfg.max_open_issues})。"
                       "閉じるか、上限を上げるまで計画しない")
    if len(ready) >= cfg.max_ready:
        return False, (f"実装を待つ Issue が {len(ready)} 件ある "
                       f"(計画するのは {cfg.max_ready} 件未満のとき)")
    return True, f"実装を待つ Issue が {len(ready)} 件 (計画するのは {cfg.max_ready} 件未満のとき)"


def next_issue(open_items: list[Mapping[str, Any]], cfg: Config) -> tuple[int | None, str]:
    prs = autodev_prs(open_items)
    if len(prs) >= cfg.max_open_prs:
        return None, (f"autodev の開いた PR が {len(prs)} 件 (上限 {cfg.max_open_prs})。"
                      "マージか、閉じるのを待つ")
    open_numbers = {i["number"] for i in open_items}
    taken = set().union(*(issues_of_pr(p) for p in prs)) if prs else set()
    skipped: list[str] = []
    for issue in sorted(trusted_issues(open_items, cfg), key=lambda i: i["number"]):
        labels = label_names(issue)
        num = issue["number"]
        if LABEL_READY not in labels or labels & (STOP_LABELS | {LABEL_IN_PROGRESS}):
            continue
        if num in taken:
            skipped.append(f"#{num} (PR がある)")
            continue
        waiting = sorted(prerequisites(issue.get("body")) & open_numbers - {num})
        if waiting:
            skipped.append(f"#{num} (前提 {', '.join(f'#{n}' for n in waiting)} が開いている)")
            continue
        return num, f"#{num} を実装する" + _skipped(skipped)
    return None, "実装できる Issue がない" + _skipped(skipped)


def _skipped(skipped: list[str]) -> str:
    return f" (飛ばした: {'、'.join(skipped)})" if skipped else ""


@dataclass(frozen=True)
class PrState:
    """followup-target が見る、1 つの PR の様子。"""

    number: int
    labels: frozenset[str]
    head_committed_at: str  # ISO 8601 (UTC)。文字列のまま比べられる
    mergeable_state: str
    failed_checks: tuple[tuple[str, str], ...]  # (名前, 終わった時刻)
    # (書いた人, 時刻, 本文)。PR の会話のコメント・レビュー・行へのコメントをまとめたもの
    comments: tuple[tuple[str, str, str], ...]


def _needs_action(body: str) -> bool:
    return not any(p.search(body or "") for p in NO_ACTION_PATTERNS)


def followup_reason(pr: PrState, cfg: Config) -> tuple[bool, str]:
    if pr.labels & STOP_LABELS:
        return False, f"#{pr.number}: 止めるラベルが付いている"
    rounds = sum(1 for _, _, body in pr.comments if FOLLOWUP_MARK in (body or ""))
    if rounds >= cfg.max_followups:
        return False, f"#{pr.number}: 対応を {rounds} 回した (上限 {cfg.max_followups})。人が見る"
    # Claude が最後に動いた時刻 = 最後の push か、印のあるコメントの新しいほう
    marked = [at for _, at, body in pr.comments if MARK in (body or "")]
    last_claude = max([pr.head_committed_at, *marked])
    for who, at, body in sorted(pr.comments, key=lambda c: c[1]):
        if (who in cfg.trusted_reviewers and MARK not in (body or "") and _needs_action(body)
                and at > last_claude):
            return True, f"#{pr.number}: {who} の書き込み ({at}) に、まだ対応していない"
    for name, at in pr.failed_checks:
        if at > last_claude:
            return True, f"#{pr.number}: チェック「{name}」が失敗している"
    if pr.mergeable_state == "dirty" and max(marked, default="") < pr.head_committed_at:
        return True, f"#{pr.number}: main と衝突している"
    return False, f"#{pr.number}: 対応することはない"


def followup_target(states: list[PrState], cfg: Config) -> tuple[int | None, list[str]]:
    reasons = []
    for st in sorted(states, key=lambda s: s.number):
        ok, why = followup_reason(st, cfg)
        reasons.append(why)
        if ok:
            return st.number, reasons
    return None, reasons


# ---- GitHub から集める ----


def open_items(gh: GitHub) -> list[dict[str, Any]]:
    return gh.get_all("issues", {"state": "open"})


def pr_state(gh: GitHub, item: Mapping[str, Any]) -> PrState | None:
    num = item["number"]
    pr = gh.get(f"pulls/{num}")
    # フォークからの PR は扱わない (Claude が push できず、中身も信じられない)
    if (pr.get("head", {}).get("repo") or {}).get("full_name") != gh.repo:
        return None
    sha = pr["head"]["sha"]
    commit = gh.get(f"commits/{sha}")
    committed_at = commit["commit"]["committer"]["date"]
    runs = gh.get_all(f"commits/{sha}/check-runs", key="check_runs")
    failed = tuple(
        (r["name"], r.get("completed_at") or "")
        for r in runs
        if r.get("conclusion") in FAILED_CONCLUSIONS
        and not r["name"].lower().startswith(IGNORED_CHECK_PREFIXES)
    )
    comments: list[tuple[str, str, str]] = []
    for c in gh.get_all(f"issues/{num}/comments"):
        comments.append((author(c), c["created_at"], c.get("body") or ""))
    for c in gh.get_all(f"pulls/{num}/comments"):
        comments.append((author(c), c["created_at"], c.get("body") or ""))
    for r in gh.get_all(f"pulls/{num}/reviews"):
        if r.get("submitted_at"):
            comments.append((author(r), r["submitted_at"], r.get("body") or ""))
    return PrState(
        number=num,
        labels=frozenset(label_names(item)),
        head_committed_at=committed_at,
        mergeable_state=pr.get("mergeable_state") or "",
        failed_checks=failed,
        comments=tuple(comments),
    )


KIND_ISSUE_COMMENT = "会話のコメント"
KIND_REVIEW_COMMENT = "行へのコメント"
KIND_REVIEW = "レビュー"


@dataclass(frozen=True)
class Comment:
    kind: str
    id: int
    who: str
    at: str  # ISO 8601 (UTC)
    body: str
    where: str = ""  # 行へのコメントの「ファイル:行」と返信先、レビューの状態


def trusted_comments(gh: GitHub, num: int, cfg: Config) -> tuple[list[Comment], int]:
    """Issue・PR の書き込みのうち、信じる書き手のものを古い順に返す。

    信じる書き手は `AUTODEV_OWNER`・`AUTODEV_BOTS`・`AUTODEV_REVIEWERS`。

    2 つ目の値は、出さなかった (信じない書き手の) 書き込みの数。書き手は名前で見分ける
    (`<!-- autodev -->` の印は、誰でも本文に書けるので使わない)。
    """
    trusted = cfg.trusted_authors | cfg.trusted_reviewers
    found: list[Comment] = []
    for c in gh.get_all(f"issues/{num}/comments"):
        found.append(Comment(KIND_ISSUE_COMMENT, c["id"], author(c), c["created_at"],
                             c.get("body") or ""))
    if is_pr(gh.get(f"issues/{num}")):
        for c in gh.get_all(f"pulls/{num}/comments"):
            line = c.get("line") or c.get("original_line") or ""
            where = f"{c.get('path', '')}:{line}"
            if c.get("in_reply_to_id"):
                where += f" (返信先 id={c['in_reply_to_id']})"
            found.append(Comment(KIND_REVIEW_COMMENT, c["id"], author(c), c["created_at"],
                                 c.get("body") or "", where))
        for r in gh.get_all(f"pulls/{num}/reviews"):
            # 本文のない COMMENTED は、行へのコメントの入れ物なので出さない
            if r.get("submitted_at") and (r.get("body") or r.get("state") != "COMMENTED"):
                found.append(Comment(KIND_REVIEW, r["id"], author(r), r["submitted_at"],
                                     r.get("body") or "", r.get("state") or ""))
    kept = sorted((c for c in found if c.who in trusted), key=lambda c: c.at)
    return kept, len(found) - len(kept)


def format_comments(num: int, comments: list[Comment], skipped: int, cfg: Config) -> str:
    names = ", ".join(sorted(cfg.trusted_authors | cfg.trusted_reviewers))
    lines = [f"#{num} の書き込み (信じる書き手: {names})"]
    if not comments:
        lines.append("(なし)")
    for c in comments:
        head = f"--- {c.kind} id={c.id} {c.who} {c.at}"
        lines.append(f"{head} {c.where}" if c.where else head)
        lines.append(c.body.rstrip() or "(本文なし)")
    if skipped:
        lines.append(f"--- 信じない書き手の書き込み {skipped} 件は出していません。")
    return "\n".join(lines) + "\n"


# GitHub のコメントの本文の上限 (65,536 文字) より少し小さく
MAX_REPLY_CHARS = 60_000


def reply_to_review_comment(gh: GitHub, pr: int, comment_id: int, body: str) -> Any:
    """PR の行へのコメントに返信する。本文に `<!-- autodev -->` がなければ最後に足す。"""
    body = body.strip()
    if not body:
        raise SystemExit("返信の本文が空です")
    if MARK not in body:
        body += f"\n\n{MARK}"
    if len(body) > MAX_REPLY_CHARS:
        raise SystemExit(f"返信の本文が長すぎます ({len(body)} 文字。上限 {MAX_REPLY_CHARS})")
    return gh.post(f"pulls/{pr}/comments/{comment_id}/replies", {"body": body})


def ensure_labels(gh: GitHub) -> list[str]:
    have = {lb["name"] for lb in gh.get_all("labels")}
    made = []
    for name, (color, description) in LABELS.items():
        if name not in have:
            gh.post("labels", {"name": name, "color": color, "description": description})
            made.append(name)
    return made


# ---- 入口 ----


def write_outputs(values: Mapping[str, str], env: Mapping[str, str]) -> None:
    for k, v in values.items():
        print(f"{k}={v}")
    path = env.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for k, v in values.items():
                f.write(f"{k}={v}\n")


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
         session: requests.Session | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("ensure-labels", "plan-needed", "next-issue", "followup-target"):
        sub.add_parser(name)
    c = sub.add_parser("comments", help="信じる書き手の書き込みだけを出す")
    c.add_argument("number", type=_positive, help="Issue・PR の番号")
    r = sub.add_parser("reply", help="PR の行へのコメントに返信する")
    r.add_argument("pr", type=_positive, help="PR の番号")
    r.add_argument("comment_id", type=_positive, help="返信する行へのコメントの id")
    r.add_argument("body_file", help="返信の本文を書いたファイル")
    args = p.parse_args(argv)
    env = os.environ if env is None else env
    cfg = Config.from_env(env)
    gh = GitHub(cfg.repo, env.get("GITHUB_TOKEN", ""),
                api_url=env.get("GITHUB_API_URL", "https://api.github.com"), session=session)

    if args.command == "comments":
        comments, skipped = trusted_comments(gh, args.number, cfg)
        sys.stdout.write(format_comments(args.number, comments, skipped, cfg))
        return 0
    if args.command == "reply":
        with open(args.body_file, encoding="utf-8") as f:
            body = f.read()
        made = reply_to_review_comment(gh, args.pr, args.comment_id, body)
        print(f"返信しました: {made.get('html_url', '')}")
        return 0
    if args.command == "ensure-labels":
        made = ensure_labels(gh)
        print("作ったラベル: " + ("、".join(made) if made else "なし"), file=sys.stderr)
        return 0
    items = open_items(gh)
    if args.command == "plan-needed":
        ok, why = plan_needed(items, cfg)
        print(why, file=sys.stderr)
        write_outputs({"needed": "true" if ok else "false"}, env)
    elif args.command == "next-issue":
        num, why = next_issue(items, cfg)
        print(why, file=sys.stderr)
        write_outputs({"issue": str(num or "")}, env)
    else:
        states = [s for s in (pr_state(gh, i) for i in autodev_prs(items)) if s]
        num, reasons = followup_target(states, cfg)
        for why in reasons or ["autodev の開いた PR はない"]:
            print(why, file=sys.stderr)
        write_outputs({"pr": str(num or "")}, env)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
