"""autodev のワークフロー (.github/workflows/autodev-*.yml) の決まりを確かめる (docs/autodev.md)。

自動でマージしないこと、Claude が作る PR で CI が動くこと (GITHUB_TOKEN を Claude に渡さない)、
定期の実行はスイッチ (AUTODEV_ENABLED) を入れたときだけ動くこと、を守る。
"""

import re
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
        assert "Bash(gh api:" not in tools  # 何でも呼べる gh api は許さない
    assert "gh pr merge --auto" not in text


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_schedule_needs_switch(path):
    data = load(path)
    assert "schedule" in data["on"]
    assert "workflow_dispatch" in data["on"]
    first = next(iter(data["jobs"].values()))
    assert first["if"] == (
        "github.event_name == 'workflow_dispatch' || vars.AUTODEV_ENABLED == 'true'"
    )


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
