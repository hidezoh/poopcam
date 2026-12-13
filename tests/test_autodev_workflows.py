"""autodev のワークフロー (.github/workflows/autodev-*.yml) の決まりを確かめる (docs/autodev.md)。

自動でマージしないこと、Claude が作る PR で CI が動くこと (GITHUB_TOKEN を Claude に渡さない)、
手動の実行 (workflow_dispatch) だけで動くこと (Actions の時間を使わない)、
Claude に何でも動かせるコマンドを渡さず、誰でも書けるコメントを読ませないこと、を守る。
"""

import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("autodev-*.yml"))
CLAUDE_ACTION = "anthropics/claude-code-action@"


def load(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    # PyYAML は on: を True と読む
    data["on"] = data.pop(True, data.get("on"))
    return data


def claude_steps(data):
    for job in data["jobs"].values():
        for step in job.get("steps", []):
            if step.get("uses", "").startswith(CLAUDE_ACTION):
                yield job, step


def test_three_workflows():
    assert [p.name for p in WORKFLOWS] == [
        "autodev-followup.yml", "autodev-implement.yml", "autodev-plan.yml",
    ]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_never_merges(path):
    text = path.read_text(encoding="utf-8")
    allowed = re.findall(r'--allowedTools "([^"]*)"', text)
    assert allowed
    for tools in allowed:
        assert "gh pr merge" not in tools
        assert "gh pr review" not in tools
        assert "Bash(gh api" not in tools  # 何でも呼べる gh api は許さない (返信もスクリプトで)
    assert "gh pr merge --auto" not in text


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_manual_only(path):
    # 定期の実行やイベントでは動かさない (持ち主が手動で動かす。2026-12-05)
    assert list(load(path)["on"]) == ["workflow_dispatch"]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_claude_does_not_get_github_token(path):
    # GITHUB_TOKEN で作った PR・push では CI が動かない。
    # Claude には App (か PAT) のトークンを使わせる
    data = load(path)
    assert "GH_TOKEN" not in (data.get("env") or {})
    steps = list(claude_steps(data))
    assert len(steps) == 1
    job, step = steps[0]
    assert "GH_TOKEN" not in (job.get("env") or {})
    assert "GITHUB_TOKEN" not in (job.get("env") or {})
    assert "env" not in step
    assert step["with"]["github_token"] == "${{ secrets.AUTODEV_GH_TOKEN }}"
    assert job["permissions"]["id-token"] == "write"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_prompt_file_exists(path):
    _, step = next(claude_steps(load(path)))
    m = re.search(r"`(\.github/autodev/[\w-]+\.md)`", step["with"]["prompt"])
    assert m
    assert (ROOT / m.group(1)).is_file()


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_job_names_start_with_autodev(path):
    # scripts/autodev.py は、名前が autodev で始まるチェックの失敗を、PR への対応のきっかけにしない
    for job in load(path)["jobs"].values():
        assert job["name"].startswith("autodev")


def test_prompts_mark_claude_writing():
    for name in ("plan.md", "implement.md", "followup.md"):
        text = (ROOT / ".github" / "autodev" / name).read_text(encoding="utf-8")
        assert "<!-- autodev -->" in text
    followup = (ROOT / ".github" / "autodev" / "followup.md").read_text(encoding="utf-8")
    assert "<!-- autodev:followup -->" in followup


def test_does_not_request_codex_review():
    # Codex の自動レビューは止めた (2026-12-05)。autodev から Codex を呼ばない
    files = [*(ROOT / ".github" / "autodev").glob("*.md"), *WORKFLOWS]
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if "@codex review" in line:
                assert "書きません" in line or "頼んだとき" in line, (f.name, line)


# ---- Claude に許す・禁じるコマンド ----

# 書き込み (Edit) ができ、コードを動かすワークフロー
CODING = [p for p in WORKFLOWS if p.name in ("autodev-implement.yml", "autodev-followup.yml")]


def tools(path, flag):
    text = path.read_text(encoding="utf-8")
    text = text.replace("${{ github.repository }}", "o/r")
    text = text.replace("${{ needs.pick.outputs.pr }}", "12")
    text = text.replace("${{ needs.pick.outputs.issue }}", "12")
    text = text.replace("${{ needs.pick.outputs.branch }}", "autodev/issue-12")
    text = text.replace("${{ runner.temp }}", "/rt")
    found = re.findall(rf'--{flag} "([^"]*)"', text)
    assert len(found) <= 1
    return found[0].split(",") if found else []


def matches(rule, command):
    """Claude Code の Bash の規則に、近い形で照らす。

    * は何にでも合う。末尾の :* は「 *」と同じ (引数なしにも合う)。
    """
    m = re.fullmatch(r"Bash\((.*)\)", rule)
    if not m:
        return False
    pattern = m.group(1)
    if pattern.endswith(":*"):
        pattern = pattern[:-2] + " *"
    return fnmatchcase(command, pattern) or (pattern.endswith(" *") and command == pattern[:-2])


def allowed(path, command):
    return (any(matches(r, command) for r in tools(path, "allowedTools"))
            and not any(matches(r, command) for r in tools(path, "disallowedTools")))


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_general_interpreters(path):
    # python・node・find などを丸ごと許すと、何でも動かせる。要るコマンドだけを許す
    general = ("python", "python3", "node", "find", "sh", "bash", "env", "xargs", "curl", "wget",
               "npm", "npx", "uv", "pip")
    for rule in tools(path, "allowedTools"):
        for cmd in general:
            assert not re.fullmatch(rf"Bash\({cmd}(:\*| \*)?\)", rule), (path.name, rule)
        if rule.startswith(("Bash(python", "Bash(node")):
            assert rule in {
                "Bash(python -m pytest:*)", "Bash(node --test:*)",
                "Bash(python scripts/autodev.py comments:*)",
                # 対応は、ワークフローの版を写したスクリプトで、対応している PR だけを読み・返信する
                "Bash(python /rt/autodev/autodev.py comments 12)",
                "Bash(python /rt/autodev/autodev.py reply 12 *)",
                "Bash(python tests/web/make_parity_fixture.py:*)",
            }, (path.name, rule)


@pytest.mark.parametrize("path", CODING, ids=lambda p: p.name)
@pytest.mark.parametrize("command", [
    "git push origin autodev/issue-12",
    "gh pr view 12",
    "gh issue view 12 --json state",
    "python -m pytest -q",
    "python tests/web/make_parity_fixture.py",
    "pytest tests/test_autodev.py",
    "node --test tests/web/detector.test.mjs",
    "ruff check .",
])
def test_commands_in_prompts_are_allowed(path, command):
    assert allowed(path, command)


def workflow(name):
    return ROOT / ".github" / "workflows" / name


def test_implement_pushes_only_its_branch():
    path = workflow("autodev-implement.yml")
    assert allowed(path, "git push -u origin autodev/issue-12")
    assert allowed(path, "python scripts/autodev.py comments 12")
    for command in ("git push -u origin autodev/issue-13", "git push origin autodev/issue-12-x",
                    "git push origin autodev/issue-12 HEAD:autodev/issue-1"):
        assert not allowed(path, command), command


def test_followup_pushes_only_its_branch_and_replies_by_script():
    path = workflow("autodev-followup.yml")
    assert allowed(path, "git push origin autodev/issue-12")
    assert allowed(path, "python /rt/autodev/autodev.py comments 12")
    assert allowed(path, "python /rt/autodev/autodev.py reply 12 34 reply.md")
    for command in (
        "git push origin feature/x",
        "git push origin autodev/other",
        "git push origin autodev/issue-12 main",
        "git push origin autodev/issue-12 HEAD:refs/tags/v1",
        "git push origin autodev/issue-12 :feature",
        "git push origin autodev/issue-12 --delete autodev/other",
        "git push origin autodev/issue-12 --tags",
        "python /rt/autodev/autodev.py comments 13",
        "python /rt/autodev/autodev.py reply 13 34 reply.md",
        "python /rt/autodev/autodev.py reply 123 34 reply.md",
        # PR のブランチのスクリプトは古いことがある
        "python scripts/autodev.py comments 12",
        "python scripts/autodev.py reply 12 34 reply.md",
        "gh api repos/o/r/pulls/12/comments/34/replies -F body=@reply.md",
    ):
        assert not allowed(path, command), command


@pytest.mark.parametrize("path", CODING, ids=lambda p: p.name)
@pytest.mark.parametrize("command", [
    "git push",
    "git push origin HEAD",
    "git push --all origin",
    "git push origin --mirror",
    "git push --force",
    "git push origin autodev/issue-12 --force-with-lease",
    "git push -f origin autodev/issue-12",
    "git push origin autodev/issue-12 -f",
    "git push origin +HEAD:autodev/issue-12",
    "git push origin main",
    "git push origin HEAD:main",
    "git push origin HEAD:refs/heads/main",
    "gh pr merge 12 --squash",
    "gh pr view 12 --comments",
    "gh pr view 12 -c",
    "gh pr view 12 --json body,comments",
    "gh pr view 12 --json latestReviews",
    "gh issue view 12 --comments",
    "gh issue view 12 --json comments",
    "python -c 'print(1)'",
    "python3 x.py",
    "node -e 'process.exit()'",
    "find . -exec sh -c id ;",
    "ruff format .",
    "gh api repos/o/r/pulls/12/comments",
    "gh api repos/o/r/pulls/12/comments/1 -X PATCH -f body=x -f y=/replies z",
])
def test_dangerous_commands_are_not_allowed(path, command):
    assert not allowed(path, command)


@pytest.mark.parametrize("name", ["implement.md", "followup.md"])
def test_prompts_read_comments_through_filter(name):
    text = (ROOT / ".github" / "autodev" / name).read_text(encoding="utf-8")
    assert re.search(r"python (scripts/autodev\.py|<TOOLS>) comments", text)
    for line in text.splitlines():
        if "--comments" in line:
            assert "使いません" in line or "使わない" in line, line


def test_followup_branch_name_is_checked_before_use():
    # ブランチ名を許すコマンドの一覧に埋め込むので、`,`・`)`・空白などを含む名前を断る
    data = load(workflow("autodev-followup.yml"))
    step = next(s for s in data["jobs"]["pick"]["steps"] if s.get("id") == "branch")
    assert "safe='^autodev/[A-Za-z0-9._/-]+$'" in step["run"]
    assert '[[ "$head" =~ $safe ]]' in step["run"]


def test_followup_uses_prompt_and_script_of_workflow_revision():
    # PR のブランチの指示とスクリプトは古いことがある。
    # ワークフローの版を、作業フォルダの外に写して使う
    data = load(workflow("autodev-followup.yml"))
    steps = data["jobs"]["followup"]["steps"]
    names = [s.get("name", s.get("uses", "")) for s in steps]
    copy = names.index("指示とスクリプトを、ワークフローの版から写す")
    assert copy < next(i for i, n in enumerate(names) if n.startswith(CLAUDE_ACTION))
    run = steps[copy]["run"]
    assert ('git show "$GITHUB_SHA:.github/autodev/followup.md"'
            ' > "$RUNNER_TEMP/autodev/followup.md"') in run
    assert 'git show "$GITHUB_SHA:scripts/autodev.py" > "$RUNNER_TEMP/autodev/autodev.py"' in run
    _, step = next(claude_steps(data))
    assert "${{ runner.temp }}/autodev/followup.md" in step["with"]["prompt"]
    assert "TOOLS: ${{ runner.temp }}/autodev/autodev.py" in step["with"]["prompt"]
