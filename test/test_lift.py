import pytest

from .fixtures import Git, repo

__all__ = ["repo"]


def setup(repo: Git, bare: str) -> None:
    "base <- foo (foo1, foo2) <- bar (bar1), where bar1 edits what foo2 wrote"
    repo.c("0")
    repo.s("git checkout -q -b base")
    repo.c("base1")
    repo.s(f"git queue init {bare} -b foo base")
    repo.c("foo1")
    repo.c("foo2", filename="x", content="foo2")
    repo.s(f"git queue init {bare} -b bar foo")
    repo.c("bar1", filename="x", content="bar1")


def without_baseline(log: list[str], bare: str) -> list[str]:
    return [x for x in log if not (bare and x == "baseline")]


@pytest.mark.parametrize("bare", ["", "--bare"])
def test_lift(repo: Git, bare: str):
    setup(repo, bare)
    old = repo.sha("HEAD")

    repo.s("git queue lift")

    assert repo.log() == without_baseline(
        ["0", "base1", "baseline", "foo1", "baseline", "foo2", "bar1"], bare
    )
    assert repo.r("x") == "bar1"
    assert repo.t(f"git diff --quiet {old} HEAD -- . ':!.git-queue'")
    assert repo.qf.baselines[0].sha == repo.sha("foo")
    assert repo.is_clean()

    repo.s("git checkout -q foo")
    assert repo.log() == without_baseline(["0", "base1", "baseline", "foo1"], bare)

    # nothing left to do
    repo.s("git checkout -q bar")
    repo.s("git queue rebase")
    assert repo.r("x") == "bar1"


def test_lift_commit(repo: Git):
    setup(repo, "")
    repo.s("git queue lift foo~1")
    assert repo.log() == ["0", "base1", "baseline", "baseline", "foo1", "foo2", "bar1"]
    repo.s("git checkout -q foo")
    assert repo.log() == ["0", "base1", "baseline"]


def test_lift_keeps_bookkeeping(repo: Git):
    setup(repo, "")
    repo.s("git checkout -q foo")
    with open(repo / ".git-queue", "a") as f:
        f.write("title: foo\n")
    repo.s("git commit -q -am 'update .git-queue' -m 'GitQ-Type: update-queuefile'")
    assert repo.log()[-2:] == ["foo2", "update .git-queue"]
    repo.s("git checkout -q bar")
    repo.s("git queue rebase")

    repo.s("git queue lift")

    assert repo.log()[-2:] == ["foo2", "bar1"]
    assert "foo2" not in repo.log()[:-2]
    repo.s("git checkout -q foo")
    assert repo.log() == ["0", "base1", "baseline", "foo1", "update .git-queue"]
    assert repo.qf.title == "foo"


def test_lift_baseline_moved(repo: Git):
    setup(repo, "")
    repo.s("git checkout -q foo")
    repo.c("foo3")
    repo.s("git checkout -q bar")
    repo.s("git queue lift", check_error="Run `git queue rebase`")


def test_lift_not_a_patch(repo: Git):
    setup(repo, "")
    repo.s("git queue lift base", check_error="not one of foo's patches")


def test_lift_checked_out_elsewhere(repo: Git):
    setup(repo, "")
    repo.s("git worktree add -q ../lift-wt foo")
    try:
        repo.s("git queue lift", check_error="checked out in a worktree")
    finally:
        repo.s("git worktree remove ../lift-wt")
