import pytest
from .fixtures import Git, repo, remote_repo
from gitq.git import GitFailed, Sha
from gitq.queue import Queue, RebaseOptions

_ = repo
_ = remote_repo


def test_rebase(repo: Git):
    repo.c("a")
    repo.s("git branch base HEAD")
    base0 = repo.sha("HEAD")

    repo.c("b")
    repo.s("git queue init base")

    repo.s("git checkout -q base")
    repo.w("a", "A")
    repo.s("git commit -qa --amend -m A")
    base1 = repo.sha("HEAD")

    repo.s("git checkout -q master")
    assert repo.log() == ["a", "b", "initialized queue"]
    assert [b.sha for b in repo.qf.baselines] == [base0]

    repo.s("git queue rebase")
    assert repo.log() == ["A", "baseline", "b"]
    assert [b.sha for b in repo.qf.baselines] == [base1]


def test_no_refresh(repo: Git):
    "--no-refresh rebases without updating baseline SHAs or incorporating upstream changes"
    repo.c("a")
    repo.s("git branch base HEAD")
    base0 = repo.sha("HEAD")

    repo.c("b")
    repo.s("git queue init base")

    repo.s("git checkout -q base")
    repo.w("a", "A")
    repo.s("git commit -qa --amend -m A")

    repo.s("git checkout -q master")
    assert [b.sha for b in repo.qf.baselines] == [base0]

    sha = repo.sha("HEAD")
    repo.s("git queue rebase --no-refresh")
    # Baseline SHA stays at the old value — upstream changes are not incorporated
    assert [b.sha for b in repo.qf.baselines] == [base0]
    assert repo.log() == ["a", "baseline", "b"]
    assert repo.sha("HEAD") != sha
    repo.s(f"git diff --name-only {sha}")


def test_two_baselines(repo: Git):

    repo.s("git commit --allow-empty -m0")

    repo.s("git checkout -b a master")
    repo.w("a", "a")
    repo.s("git add a && git commit -m a")
    a = repo.sha("HEAD")

    repo.s("git checkout -b b master")
    repo.w("b", "b")
    repo.s("git add b && git commit -m b")
    b = repo.sha("HEAD")

    repo.s("git checkout -b c master")
    repo.s("git queue init a b")
    repo.w("c", "c")
    repo.s("git add c && git commit -m c")
    assert [b.sha for b in repo.qf.baselines] == [a, b]

    repo.s("git queue rebase")
    assert repo.log() == ["0", "a", "b", "merged baselines", "c"]

    repo.s("git checkout a")
    repo.w("a", "A")
    repo.s("git commit -a  -m A")
    A = repo.sha("HEAD")

    repo.s("git checkout c")
    repo.s("git queue rebase")
    assert repo.log() == ["0", "a", "A", "b", "merged baselines", "c"]
    assert [b.sha for b in repo.qf.baselines] == [A, b]


def test_rebase_merge(repo: Git):
    "Test that rebase can skip over non-conflicted merges"

    repo.w("a", "a")
    repo.s("git add a && git commit -q -m a")
    repo.s("git branch base HEAD")

    repo.s("git queue init base")
    q0 = repo.sha("HEAD")

    repo.w("b", "b")
    repo.s("git add b && git commit -q -m b")

    repo.s(f"git checkout -q {q0}")
    repo.w("c", "c")
    repo.s("git add c && git commit -q -m c")

    repo.s("git checkout -q master")
    repo.s("git merge HEAD@{1} -qm merge")

    repo.s("git checkout -q base")
    repo.w("a", "A")
    repo.s("git commit -qa --amend -m A")
    base1 = repo.sha("HEAD")

    repo.s("git checkout -q master")
    repo.s("git queue rebase")

    assert repo.log() == ["A", "baseline", "b", "c"]
    assert [b.sha for b in repo.qf.baselines] == [base1]


def test_rebase_conflicted_merge(repo: Git):
    "Test that rebase prints an error when the queue contains a merge with conflicts"

    repo.c("a")
    repo.s("git branch base HEAD")
    repo.s("git queue init base")
    q0 = repo.sha("HEAD")

    repo.c("b")

    repo.s(f"git checkout -q {q0}")
    repo.c("b", content="B")
    other = repo.sha("HEAD")

    repo.s("git checkout -q master")

    # create a merge with resolved conflicts
    repo.s(f"git merge --no-commit -q {other}; [[ $? = 1 ]]")
    repo.s("echo bB>b && git add b && git commit -q -m merge")

    repo.s("git queue rebase | grep 'rebasing merges is not implemented yet'")


def test_rebase_edited_merge(repo: Git):
    "Test that rebase prints an error when the queue contains a merge manual edits"

    repo.c("a")
    repo.s("git branch base HEAD")
    repo.s("git queue init base")
    q0 = repo.sha("HEAD")

    repo.c("b")

    repo.s(f"git checkout -q {q0}")
    repo.c("c")
    other = repo.sha("HEAD")

    repo.s("git checkout -q master")

    # create a merge with manual edits
    repo.s(f"git merge -q {other} -m merge")
    repo.w("c", "C")
    repo.s("git commit -q -a --amend -C HEAD")

    repo.s("git queue rebase | grep 'rebasing merges is not implemented yet'")


def test_rebase_skip(repo: Git):
    repo.c("a")
    repo.s("git branch base HEAD")

    repo.c("b")
    repo.c("c")

    repo.s("git queue init base")

    repo.s("git checkout -q base")

    repo.c("B", filename="b")
    base1 = repo.sha("HEAD")

    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}

    repo.s("git queue skip")

    assert repo.log() == ["a", "B", "baseline", "c"]
    assert [b.sha for b in repo.qf.baselines] == [base1]


@pytest.mark.parametrize("case", ["normal", "wrong_tool", "abort"])
def test_rebase_conflict(repo: Git, case):
    repo.c("a")
    repo.s("git branch base HEAD")

    repo.c("b")
    repo.c("c")

    repo.s("git queue init base")

    repo.s("git checkout -q base")
    repo.w("a", "A")
    repo.w("b", "")
    repo.w("c", "")
    repo.s("git add a b c")
    repo.s("git commit -a --amend -m A -q")
    base1 = repo.sha("HEAD")

    repo.s("git checkout -q master")
    sha = repo.sha("HEAD")

    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}

    repo.w("b", "b")
    repo.s("git add b")
    repo.s("git queue continue; [[ $? = 2 ]]")

    assert repo.unmerged() == {"c"}
    repo.w("c", "c")
    repo.s("git add c")
    if case == "normal":
        repo.s("git queue continue")
    elif case == "wrong_tool":
        # test calling continue from the wrong tool
        repo.s("git edit --continue")
    else:
        repo.s("git edit --abort")
        assert repo.sha("HEAD") == sha
        assert repo.head() == "refs/heads/master"
        return

    assert repo.log() == ["A", "baseline", "b", "c"]
    assert [b.sha for b in repo.qf.baselines] == [base1]
    assert set(repo("diff", "--name-only", sha, "HEAD").splitlines()) == {"a", ".git-queue"}


def test_rebase_cherry(repo: Git):
    """
    Test that rebase skips commits that have been cherry-picked down into
    baseline.
    """

    repo.s("echo a >a && git add a && git commit -m a")
    repo.s("git branch base HEAD")

    repo.s("git queue init -b q base")

    repo.s("echo b >b && git add b && git commit -m b")
    assert repo.log() == ["a", "baseline", "b"]

    repo.s("git checkout base")
    repo.s("git cherry-pick q")

    repo.s("git checkout q")

    repo.s("echo d >d && git add d && git commit -m d")
    assert repo.log() == ["a", "baseline", "b", "d"]

    repo.s("git queue rebase")
    assert repo.log() == ["a", "b", "baseline", "d"]


def test_recursive_rebase(repo: Git):
    """
    When bar's baseline is foo (a local queue branch), rebasing bar should
    rebase foo first, then rebase bar on top of the updated foo.
    """
    repo.c("0")

    # Create base branch and foo as a queue on it
    repo.s("git checkout -b base")
    repo.c("base1")
    repo.s("git queue init -b foo base")
    repo.c("foo1")
    repo.c("foo2")
    assert repo.log() == ["0", "base1", "baseline", "foo1", "foo2"]

    # Create bar as a queue with foo as its baseline
    repo.s("git queue init -b bar foo")
    repo.c("bar1")
    repo.c("bar2")
    assert repo.log() == ["0", "base1", "baseline", "foo1", "foo2", "baseline", "bar1", "bar2"]

    # Update base so foo (and transitively bar) is out of date
    repo.s("git checkout base")
    repo.c("base2")

    # Rebase bar — should rebase foo first, then bar
    repo.s("git checkout bar")

    repo.s("git queue rebase")

    # foo should have been rebased to include base2
    repo.s("git checkout foo")
    assert repo.log() == ["0", "base1", "base2", "baseline", "foo1", "foo2"]

    # bar should have been rebased onto the new foo
    repo.s("git checkout bar")
    assert repo.log() == [
        "0",
        "base1",
        "base2",
        "baseline",
        "foo1",
        "foo2",
        "baseline",
        "bar1",
        "bar2",
    ]


def test_recursive_rebase_conflict(repo: Git):
    """
    When bar's baseline is foo, and rebasing foo encounters a merge conflict,
    the user resolves it and continues, after which bar is rebased onto the
    updated foo.
    """
    repo.c("0")

    # Create base branch and foo as a queue on it.
    # foo1 modifies "shared" — this will conflict with base2.
    repo.s("git checkout -q -b base")
    repo.c("base1")
    repo.s("git queue init -b foo base")
    repo.w("shared", "foo version")
    repo.s("git add shared && git commit -q -m foo1")
    repo.c("foo2")
    assert repo.log() == ["0", "base1", "baseline", "foo1", "foo2"]

    # Create bar as a queue with foo as its baseline
    repo.s("git queue init -b bar foo")
    repo.c("bar1")
    repo.c("bar2")
    assert repo.log() == ["0", "base1", "baseline", "foo1", "foo2", "baseline", "bar1", "bar2"]

    # Update base with a commit that conflicts with foo1's "shared" file
    repo.s("git checkout -q base")
    repo.w("shared", "base version")
    repo.s("git add shared && git commit -q -m base2")

    # Rebase bar — should rebase foo first, hitting a conflict on foo1
    repo.s("git checkout -q bar")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"shared"}

    # Resolve the conflict; one continue should finish both foo and bar rebases
    repo.w("shared", "resolved")
    repo.s("git add shared")
    repo.s("git queue continue")

    # foo should have been rebased to include base2
    repo.s("git checkout -q foo")
    assert repo.log() == ["0", "base1", "base2", "baseline", "foo1", "foo2"]

    # bar should have been rebased onto the new foo
    repo.s("git checkout -q bar")
    assert repo.log() == [
        "0",
        "base1",
        "base2",
        "baseline",
        "foo1",
        "foo2",
        "baseline",
        "bar1",
        "bar2",
    ]


def test_rebase_remove_all_baselines(repo: Git):
    repo.c("0")
    repo.s("git checkout -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.c("patch1")
    repo.s("git queue rebase --remove base", check_error="Cannot rebase queue onto zero baselines")


@pytest.mark.parametrize("bare", ["", "bare"])
def test_recursive_rebase_deep(repo: Git, bare: str):
    """
    Test that recursive rebase works on a longer chain of queues based on each other.
    """
    if bare:
        bare = "--bare"

    repo.c("0")

    def filter(patches: list[str]) -> list[str]:
        if bare:
            return [p for p in patches if p != "baseline"]
        return patches

    # base → foo → bar → baz
    repo.s("git checkout -b base")
    repo.c("base1")
    repo.s(f"git queue init {bare} -b foo base")
    repo.c("foo1")
    repo.s(f"git queue init {bare} -b bar foo")
    repo.c("bar1")
    repo.s(f"git queue init {bare} -b baz bar")
    repo.c("baz1")
    assert repo.log() == filter(
        [
            "0",
            "base1",
            "baseline",
            "foo1",
            "baseline",
            "bar1",
            "baseline",
            "baz1",
        ]
    )

    # Update base so the whole chain is out of date
    repo.s("git checkout base")
    repo.c("base2")

    # Rebase baz — should rebase foo and bar first, then baz
    repo.s("git checkout baz")
    return
    repo.s("git queue rebase")

    repo.s("git checkout foo")
    assert repo.log() == filter(["0", "base1", "base2", "baseline", "foo1"])

    repo.s("git checkout bar")
    assert repo.log() == filter(["0", "base1", "base2", "baseline", "foo1", "baseline", "bar1"])

    repo.s("git checkout baz")
    assert repo.log() == filter(
        [
            "0",
            "base1",
            "base2",
            "baseline",
            "foo1",
            "baseline",
            "bar1",
            "baseline",
            "baz1",
        ]
    )


def test_needs_rebase_circular_dependency():
    "Test an unrealistic scenario where two queues purport to be based on each other"

    sha_a = Sha("a" * 40)
    sha_b = Sha("b" * 40)

    qf_a = f"baselines:\n- sha: {sha_b}\n  ref: refs/heads/b\n"
    qf_b = f"baselines:\n- sha: {sha_a}\n  ref: refs/heads/a\n"

    class CommitStub:
        def __init__(self, sha: Sha):
            self.sha = sha

    class GitStub:
        def __call__(self, *args, **_):
            if args[0] == "show":
                assert len(args) == 2
                assert args[1].endswith(".git-queue")
                ref_qf: str = args[1]
                if ref_qf.startswith("refs/heads/a:"):
                    return qf_a
                elif ref_qf.startswith("refs/heads/b:"):
                    return qf_b
                raise GitFailed(f"unexpected show: {args}", rc=1)
            if args[0] == "config":
                raise GitFailed("x", rc=1)
            assert False

        def commit(self, ref: str) -> CommitStub:
            if ref == "refs/heads/a":
                return CommitStub(sha_a)
            elif ref == "refs/heads/b":
                return CommitStub(sha_b)
            raise GitFailed(f"unexpected ref: {ref}", rc=1)

    assert not Queue.needs_rebase(
        "refs/heads/a", git=GitStub(), opts=RebaseOptions()  # type: ignore[arg-type]
    )


def test_rebase2_cherry(repo: Git):
    """
    Test that rebase skips commits that have been cherry-picked down into
    one of the baselines.
    """

    repo.s("git commit --allow-empty -m 0")

    repo.s("git checkout -b base-a")
    repo.s("echo a >a && git add a && git commit -m a")

    repo.s("git checkout master -b base-b")
    repo.s("echo b >b && git add b && git commit -m b")

    repo.s("git queue init -b q base-a base-b")

    repo.s("echo c >c && git add c && git commit -m c")
    assert repo.log() == ["0", "a", "b", "merged baselines", "c"]

    repo.s("git checkout base-a")
    repo.s("git cherry-pick q")

    repo.s("git checkout q")

    repo.s("echo d >d && git add d && git commit -m d")
    assert repo.log() == ["0", "a", "b", "merged baselines", "c", "d"]

    repo.s("git queue rebase")

    assert repo.log() == ["0", "a", "c", "b", "merged baselines", "d"]


def test_queuefile_conflict(repo: Git):
    "Test that git-queue can resolve conflicts on .git-queue automatically"
    repo.c("0")

    # Two independent base branches so each queue records a different baseline sha
    repo.s("git checkout -qb base_a")
    repo.c("a")
    repo.s("git checkout -q master")
    repo.s("git checkout -qb base_b")
    repo.c("b")
    repo.s("git checkout -q master")

    # foo's .git-queue records sha of "a"; bar's records sha of "b"
    repo.s("git queue init -b foo base_a")
    repo.s("git queue init -b bar base_b")

    # Create baz with foo as its baseline
    repo.s("git queue init -b baz foo")
    repo.c("baz patch")

    repo.s("git queue add bar")
    assert repo.log() == ["0", "a", "baseline", "b", "baseline", "merged baselines", "baz patch"]


def test_rebase_independent_baselines(repo: Git):
    "see the long comment in find_git_cherry_limit"
    repo.c("0")

    # branch_a
    repo.s("git checkout -b branch_a")
    repo.c("a")
    sha_a = repo.sha("HEAD")
    repo.s("git commit --allow-empty -m $'baseline\\n\\nTool: gitq'")
    repo.c("patch_a")

    # branch_b
    repo.s("git checkout master")
    repo.s("git checkout -b branch_b")
    repo.c("b")
    sha_b = repo.sha("HEAD")
    repo.s("git commit --allow-empty -m $'baseline\\n\\nTool: gitq'")
    repo.c("patch_b")

    # make a weird queue containing merges and independent baselines
    repo.s("git merge branch_a --no-ff -m 'merge two independent branches'")
    repo.w(".git-queue", f"baselines:\n- sha: {sha_a}\n- sha: {sha_b}\n")
    repo.s("git add .git-queue && git commit -m 'setup queue'")

    # rebase should still work!
    repo.s("git queue rebase")
    assert repo.log() == ["0", "a", "b", "merged baselines", "patch_b", "patch_a"]


def test_rebase_merge_limit(repo: Git):
    """
    Test that rebase can deal with a non-conflicted merge at the bottom of the queue.
    This is a special case in find_git_cherry_limit
    """
    repo.c("0")

    repo.s("git checkout -qb a master")
    repo.c("a")

    repo.s("git checkout -qb b master")
    repo.c("b")

    # make a regular merge commit
    repo.s("git checkout -qb work a")
    repo.s("git merge -q b --no-ff -m 'merge b'")

    # make a weird queue starting at the merge
    repo.s("git queue init a b")
    repo.c("patch")

    repo.s("git queue rebase")
    assert repo.log() == ["0", "a", "b", "merged baselines", "patch"]


def test_queuefile_conflict_3way(repo: Git):
    "Test .git-queue conflict resolution when octopus merge fails"
    repo.c("0")

    repo.s("git checkout -qb base_a")
    repo.c("a")
    repo.s("git checkout -q master")
    repo.s("git checkout -qb base_b")
    repo.c("b")
    repo.s("git checkout -q master")
    repo.s("git checkout -qb base_c")
    repo.c("c")
    repo.s("git checkout -q master")

    # Three queues, each recording a different baseline sha
    repo.s("git queue init -b foo base_a")
    repo.s("git queue init -b bar base_b")
    repo.s("git queue init -b qux base_c")

    # Create baz with foo as its baseline
    repo.s("git queue init -b baz foo")
    repo.c("baz patch")

    # Adding two baselines at once: octopus merge refuses the 3-way .git-queue
    # conflict without setting MERGE_HEAD, so the code falls through to the
    # one-at-a-time loop which resolves each .git-queue conflict individually.
    repo.s("git queue add bar qux")
    assert repo.log() == [
        "0",
        "a",
        "baseline",
        "b",
        "baseline",
        "merged baselines",
        "c",
        "baseline",
        "merged baselines",
        "baz patch",
    ]


@pytest.mark.parametrize("commit", [True, False])
def test_merge_baseline_conflict(repo: Git, commit: bool):
    "Test conflicting baselines and user-merges."
    repo.c("0")

    # Two branches each modifying a different file — no conflict initially
    repo.s("git checkout -qb base_a master")
    repo.c("a")

    repo.s("git checkout -qb base_b master")
    repo.c("b")

    # Queue with both baselines — merges cleanly
    repo.s("git checkout -q master")
    repo.s("git queue init -b q base_a base_b")
    repo.c("patch")

    # Update both baselines to conflict on the same file
    repo.s("git checkout -q base_a")
    repo.w("shared", "version a")
    repo.s("git add shared && git commit -qm a2")

    repo.s("git checkout -q base_b")
    repo.w("shared", "version b")
    repo.s("git add shared && git commit -qm b2")

    # Rebase should suspend: merging the two updated baselines conflicts on "shared"
    repo.s("git checkout -q q")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"shared"}

    # Resolve the conflict and continue
    repo.w("shared", "merged")
    repo.s("git add shared")
    if commit:
        repo.s("git commit -q --no-edit")
    repo.s("git queue continue")

    # Rebase works now!
    assert repo.log() == [
        "0",
        "a",
        "a2",
        "b",
        "b2",
        "resolved conflicts",
        "merged baselines",
        "patch",
    ]

    # Rebase continues to work using the same user-merge commit
    repo.c("patch2")
    repo.s("git queue rebase")
    assert repo.log() == [
        "0",
        "a",
        "a2",
        "b",
        "b2",
        "resolved conflicts",
        "merged baselines",
        "patch",
        "patch2",
    ]

    # Rebase still works if you add more commits to the baselines
    repo.s("git checkout -q base_a")
    repo.c("a3")
    repo.s("git checkout -q q")
    repo.s("git queue rebase")
    assert repo.log() == [
        "0",
        "a",
        "a2",
        "a3",
        "b",
        "b2",
        "resolved conflicts",
        "merged baselines",
        "patch",
        "patch2",
    ]


def test_merge_baseline_conflict_3way(repo: Git):
    repo.c("0")

    # Two branches with non-conflicting content initially
    repo.s("git checkout -qb base_a master")
    repo.c("a")

    repo.s("git checkout -qb base_b master")
    repo.c("b")

    # Queue initializes cleanly (no shared-file conflict yet)
    repo.s("git checkout -q master")
    repo.s("git queue init -b q base_a base_b")
    repo.c("patch")

    # Update both baselines to conflict on "shared"
    repo.s("git checkout -q base_a")
    repo.w("shared", "version a\n")
    repo.s("git add shared && git commit -qm a2")

    repo.s("git checkout -q base_b")
    repo.w("shared", "version b\n")
    repo.s("git add shared && git commit -qm b2")

    # First rebase suspends: A and B now conflict on "shared"
    repo.s("git checkout -q q")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"shared"}

    # User resolves A vs B
    repo.s("{ git show :2:shared; git show :3:shared; } > shared && git add shared")
    repo.s("git queue continue")
    assert repo.log() == [
        "0",
        "a",
        "a2",
        "b",
        "b2",
        "resolved conflicts",
        "merged baselines",
        "patch",
    ]

    # Create a third baseline C that also conflicts on "shared"
    repo.s("git checkout -qb base_c master")
    repo.w("shared", "version c")
    repo.s("git add shared && git commit -qm c")

    # Adding C: resolve conflict with previous resolution
    repo.s("git checkout -q q")
    repo.s("git queue add base_c; [[ $? = 2 ]]")
    assert repo.unmerged() == {"shared"}
    repo.s("{ git show :2:shared; git show :3:shared; } > shared && git add shared")
    repo.s("git queue continue")
    assert repo.log() == [
        "0",
        "a",
        "a2",
        "b",
        "b2",
        "resolved conflicts",
        "merged baselines",
        "c",
        "resolved conflicts",
        "merged baselines",
        "patch",
    ]

    # Check that shared has the expected contents
    with open(repo.directory / "shared", "r") as f:
        assert {x.strip() for x in f.read().splitlines()} == {
            "version a",
            "version b",
            "version c",
        }

    # add another commit to a, no more conflict resolution should be needed
    repo.s("git checkout -q base_a")
    repo.c("a3")
    repo.s("git checkout -q q")
    repo.s("git queue rebase")
    assert repo.log() == [
        "0",
        "a",
        "a2",
        "a3",
        "b",
        "b2",
        "resolved conflicts",
        "c",
        "resolved conflicts",
        "merged baselines",
        "patch",
    ]


def test_merge_baseline_conflict_2x1(repo: Git):
    repo.c("0")

    # Two branches with non-conflicting content initially
    repo.s("git checkout -qb base_a master")
    repo.c("a")

    repo.s("git checkout -qb base_b master")
    repo.c("b")

    # Queue initializes cleanly (no shared-file conflict yet)
    repo.s("git checkout -q master")
    repo.s("git queue init -b q base_a base_b")
    repo.c("patch")

    # Create a third baseline C that conflicts with both A and B
    repo.s("git checkout -qb base_c master")
    repo.w("a", "c")
    repo.w("b", "c")
    repo.s("git add a b && git commit -qm c")

    repo.s("git checkout -q q")
    repo.s("git queue add base_c; [[ $? = 2 ]]")

    # resolve conflicts between B and C
    assert repo.unmerged() == {"b"}
    repo.s("{ git show :2:b; git show :3:b; } >b && git add -u")
    repo.s("git queue continue; [[ $? = 2 ]]")

    # resolve conflicts between A and C
    assert repo.unmerged() == {"a"}
    repo.s("{ git show :2:a; git show :3:a; } >a && git add -u")
    repo.s("git queue continue")

    assert repo.log() == [
        "0",
        "a",
        "b",
        "merged baselines",
        "c",
        "resolved conflicts",
        "resolved conflicts",
        "merged baselines",
        "patch",
    ]

    with open(repo.directory / "a", "r") as f:
        assert {x.strip() for x in f.read().splitlines()} == {"a", "c"}

    with open(repo.directory / "b", "r") as f:
        assert {x.strip() for x in f.read().splitlines()} == {"b", "c"}

    # add something to a baseline and check that rebase succeeds
    repo.s("git checkout -q base_c")
    repo.c("C")
    repo.s("git checkout -q q")
    repo.s("git queue rebase")

    assert repo.log() == [
        "0",
        "a",
        "b",
        "merged baselines",
        "c",
        "resolved conflicts",
        "resolved conflicts",
        "merged baselines",
        "C",
        "merged baselines",
        "patch",
    ]


def test_bare(repo: Git):
    repo.s("git branch -m base")
    repo.c("a")
    repo.s("git queue init --bare -b queue base")
    repo.c("p")
    repo.c("q")
    repo.s("git checkout -q base")
    repo.c("b")
    repo.s("git checkout -q queue")

    repo.s("git queue rebase")
    assert repo.log() == ["a", "b", "p", "q"]

    base = repo.so("git config branch.queue.git-queue | awk '/sha/ {print $3}'")
    assert repo.sha("base") == base
    sha = repo.sha("HEAD")

    repo.s("git queue rebase")
    assert repo.log() == ["a", "b", "p", "q"]
    assert sha == repo.sha("HEAD")  # "Already up to date"

    repo.s("git queue rebase --no-bare")
    assert repo.log() == ["a", "b", "baseline", "p", "q"]

    repo.s("! git config get branch.queue.git-queue")
    repo.s("git queue rebase --bare")
    assert repo.log() == ["a", "b", "p", "q"]
    repo.s("git config get branch.queue.git-queue")

    repo.s("git checkout -q base")
    repo.c("P", filename="p")
    repo.s("git checkout -q queue")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    repo.s("git queue abort")
    assert repo.log() == ["a", "b", "p", "q"]
    repo.s("git config get branch.queue.git-queue")

    repo.s("git branch -f base base^")

    repo.s("git checkout -q base -b base2")
    repo.c("z")
    repo.s("git checkout -q queue")
    repo.s("git queue add base2")
    assert repo.log() == ["a", "b", "z", "merged baselines", "p", "q"]
    repo.s("! test -f .git-queue")
    repo.s("git config get branch.queue.git-queue")
    sha = repo.sha("HEAD")

    repo.s("git queue rebase")
    assert sha == repo.sha("HEAD")  # Already up to date

    repo.s("git checkout -b queue2 -q base")
    repo.c("r")
    repo.s("git queue init --bare base2")
    repo.s("git queue rebase")
    assert repo.log() == ["a", "b", "z", "r"]


def test_check_clean_commits_dirty_queuefile(repo: Git):
    repo.c("a")
    repo.s("git branch base HEAD")
    repo.s("git queue init base")

    queuefile = repo / ".git-queue"
    with open(queuefile, "a") as f:
        f.write("# user edit\n")

    # Without the auto-commit in check_clean, this would fail with "repo not clean"
    repo.s("git queue rebase")

    # The queuefile commit is rebased away, but appears in the reflog
    reflog = repo.so("git log -g --format=%s")
    assert any("update .git-queue" in line for line in reflog.splitlines())


def test_rebase_with(repo: Git):

    repo.c("0")

    repo.s("git checkout -b base_a -q master")
    repo.c("a", filename="x")

    repo.s("git checkout -b base_b -q master")
    repo.c("b", filename="x")

    repo.s("git checkout " + repo.sha("base_a"))
    repo.s("git merge base_b; [[ $? = 1 ]]")
    assert repo.unmerged_files() == {"x"}
    repo.s("echo ab>x && git add -u && git commit -m resolved")
    merge = repo.sha("HEAD")

    repo.s("git queue init -b q base_a")
    repo.c("1")

    repo.s(f"git queue rebase --add base_b --with {merge}")

    assert repo.log() == ["0", "a", "b", "resolved", "merged baselines", "1"]
    assert repo.r("x") == "ab"


def test_use_local(remote_repo):
    """--use-local uses local tracking branch instead of fetching from remote"""
    local, remote = remote_repo

    remote.c("0")
    remote.s("git checkout -b base HEAD")
    r1 = remote.sha("base")

    local.s("git fetch origin")
    local.s("git checkout -b base --track origin/base")
    local.s(f"git checkout -b work {r1}")
    local.s("git queue init origin/base")
    local.c("1")

    # Advance the remote — local does NOT fetch
    remote.c("base-v2")

    # --use-local: local base branch is still at r1, so baseline SHA is unchanged
    local.s("git queue rebase --use-local")
    assert local.qf.baselines[0].sha == r1

    local.s("git checkout -q base")
    local.c("x")

    local.s("git checkout -q work")
    out = local.so("git queue rebase --local")
    assert "Using local branch base, which tracks origin/base, as a baseline." in out
    assert local.log() == ["0", "x", "baseline", "1"]


def test_no_use_local(remote_repo):
    """--no-local fetches from remote and rebases onto the new remote baseline"""
    local, remote = remote_repo

    remote.c("0")
    remote.s("git checkout -b base HEAD")
    r1 = remote.sha("base")

    local.s("git fetch origin")
    local.s("git checkout -b base --track origin/base")
    local.s(f"git checkout -b work {r1}")
    local.s("git queue init origin/base")
    local.c("1")

    # Advance the remote
    remote.c("x")
    r2 = remote.sha("base")

    # --no-use-local: fetches from remote, baseline advances to r2
    out = local.so("git queue rebase --no-local")
    assert "Using local branch" not in out
    assert local.qf.baselines[0].sha == r2
    assert local.log() == ["0", "x", "baseline", "1"]


def test_use_local_recursive(remote_repo):
    local, _ = remote_repo

    local.c("0")

    local.s("git queue init -b A master")
    local.c("a")
    local.s("git push -u origin A")

    local.s("git queue init -b B origin/A")
    local.c("b")

    local.s("git checkout -q master")
    local.c("1")

    local.s("git checkout -q B")
    local.s("git queue rebase --use-local")

    assert local.log() == ["0", "1", "baseline", "a", "baseline", "b"]


def test_use_local_loop(remote_repo):
    """
    A queue branch that accidentally tracks the remote baseline of its own
    baseline would need to be rebased before itself.  Explain that rather than
    recursing forever.
    """
    local, remote = remote_repo

    remote.c("0")
    local.s("git fetch -q origin")

    local.s("git checkout -q --no-track -b C origin/master")
    local.s("git queue init origin/master")
    local.c("c")

    # Oops, A tracks origin/master, so it is used in place of C's baseline.
    local.s("git checkout -q -b A origin/master")
    local.s("git queue init C")
    local.c("a")

    remote.c("1")
    local.s("git checkout -q C")
    local.c("c2")
    local.s("git checkout -q A")
    a = local.sha("A")
    c = local.sha("C")

    local.s("git queue rebase", check_error="(?s)in a loop.*A -> C -> A")
    out = local.so("git queue rebase || true")
    assert "C has origin/master as a baseline, but A tracks origin/master" in out
    assert "git branch --unset-upstream A" in out

    # nothing was changed
    assert local.head() == "refs/heads/A"
    assert local.sha("A") == a
    assert local.sha("C") == c
    assert local.so("git status --porcelain") == ""

    local.s("git branch --unset-upstream A")
    local.s("git queue rebase")
    assert local.log() == ["0", "1", "baseline", "c", "c2", "baseline", "a"]


def test_no_use_local_recursive(remote_repo):
    local, remote = remote_repo

    local.c("0")

    local.s("git queue init -b A master")
    local.c("a")
    local.s("git push -u origin A")

    local.s("git queue init -b B origin/A")
    local.c("b")

    local.s("git checkout -q master")
    local.c("1")

    local.s("git checkout -q B")
    local.s("git queue rebase --no-use-local")
    assert local.log() == ["0", "baseline", "a", "baseline", "b"]

    remote.s("git checkout -q A")
    remote.c("a2")

    local.s("git checkout -q B")
    local.s("git queue rebase --no-use-local")
    assert local.log() == ["0", "baseline", "a", "a2", "baseline", "b"]

    local.s("git checkout -q master")
    local.c("1")  # no effect, remote queue is not rebased

    local.s("git checkout -q B")
    local.s("git queue rebase --no-use-local")
    assert local.log() == ["0", "baseline", "a", "a2", "baseline", "b"]


def test_remove_stale_by_full_ref(repo: Git):
    """--remove refs/heads/base still works after the branch is deleted (exact ref match)"""
    repo.c("0")
    repo.s("git checkout -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.c("patch")
    repo.s("git branch -D base")
    # parse_baseline("refs/heads/base") raises GitFailed; guessing matches b.ref == baseline_arg
    repo.s(
        "git queue rebase --remove refs/heads/base",
        check_error="Cannot rebase queue onto zero baselines",
    )


def test_remove_stale_by_short_name(repo: Git):
    """--remove base still works after the branch is deleted (short name match)"""
    repo.c("0")
    repo.s("git checkout -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.c("patch")
    repo.s("git branch -D base")
    # parse_baseline("base") raises GitFailed; guessing matches b.ref == "refs/heads/" + arg
    repo.s("git queue rebase --remove base", check_error="Cannot rebase queue onto zero baselines")


def test_remove_stale_by_remote_tracking(remote_repo):
    """--remove refs/remotes/origin/base-branch still works after the remote branch is pruned"""
    local, remote = remote_repo
    remote.c("base-init")
    remote.s("git checkout -b base-branch")
    remote.c("base-work")
    local.s("git fetch origin")
    local.s("git checkout --no-track -b q origin/base-branch")
    local.s("git queue init origin/base-branch")
    local.c("patch")
    # Prune the remote branch so origin/base-branch disappears locally
    remote.s("git checkout master")
    remote.s("git branch -D base-branch")
    local.s("git fetch --prune origin")
    # parse_baseline("refs/remotes/origin/base-branch") raises GitFailed;
    # guessing matches via remote URL: b.remote == origin_url and b.ref == "refs/heads/base-branch"
    local.s(
        "git queue rebase --remove refs/remotes/origin/base-branch",
        check_error="Cannot rebase queue onto zero baselines",
    )


def test_remove_stale_by_remote_tracking_short(remote_repo):
    """--remove refs/remotes/origin/base-branch still works after the remote branch is pruned"""
    local, remote = remote_repo
    remote.c("base-init")
    remote.s("git checkout -b base-branch")
    remote.c("base-work")
    local.s("git fetch origin")
    local.s("git checkout --no-track -b q origin/base-branch")
    local.s("git queue init origin/base-branch")
    local.c("patch")
    # Prune the remote branch so origin/base-branch disappears locally
    remote.s("git checkout master")
    remote.s("git branch -D base-branch")
    local.s("git fetch --prune origin")
    local.s(
        "git queue rebase --remove origin/base-branch",
        check_error="Cannot rebase queue onto zero baselines",
    )


def test_remove_stale_not_found(repo: Git):
    """--remove with a stale name that matches no baseline raises an error"""
    repo.c("0")
    repo.s("git checkout -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.c("patch")
    repo.s("git branch -D base")
    repo.s("git queue rebase --remove nonexistent", check_error="not found in baselines")


def test_remove_stale_ambiguous(repo: Git):
    """--remove where name matches multiple baselines raises an error"""
    repo.c("0")
    repo.s("git checkout -b base")
    repo.c("base1")
    repo.s("git queue init -b q base base")  # two identical baselines
    repo.c("patch")
    repo.s("git branch -D base")
    repo.s("git queue rebase --remove base", check_error="is ambiguous")


def test_save_patch_basic(repo: Git):
    "save-patch saves the conflicting commit and the rebase completes with the rest"
    repo.c("a")
    repo.s("git branch base HEAD")

    repo.c("b")
    repo.c("c")

    repo.s("git queue init base")

    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    base1 = repo.sha("HEAD")

    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}

    repo.s("git queue save-patch")

    assert repo.log() == ["a", "B", "baseline", "save patch", "c"]
    assert [b.sha for b in repo.qf.baselines] == [base1]
    assert repo.qf.unapplied_patches == ["patches/0-b.patch"]
    assert (repo.directory / "patches/0-b.patch").exists()


def test_save_patch_remaining_applied(repo: Git):
    "save-patch saves only the conflicting commit; remaining commits are applied normally"
    repo.c("a")
    repo.s("git branch base HEAD")

    repo.c("b")
    repo.c("c")
    repo.c("d")

    repo.s("git queue init base")

    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    base1 = repo.sha("HEAD")

    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}

    repo.s("git queue save-patch")

    assert repo.log() == ["a", "B", "baseline", "save patch", "c", "d"]
    assert [b.sha for b in repo.qf.baselines] == [base1]
    assert repo.qf.unapplied_patches == ["patches/0-b.patch"]


def test_save_patch_multiple(repo: Git):
    "save-patch twice accumulates both commits in unapplied_patches"
    repo.c("a")
    repo.s("git branch base HEAD")

    repo.c("b")
    repo.c("c")

    repo.s("git queue init base")

    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    repo.c("C", filename="c")

    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}

    repo.s("git queue save-patch; [[ $? = 2 ]]")
    assert repo.unmerged() == {"c"}

    repo.s("git queue save-patch")

    assert "save patch" in repo.log()
    assert "save patch" in repo.log()
    assert set(repo.qf.unapplied_patches or []) == {"patches/0-b.patch", "patches/1-c.patch"}


def test_save_patch_survives_rebase(repo: Git):
    "patch files are re-committed to the branch when the queue is rebased"
    repo.c("a")
    repo.s("git branch base HEAD")
    repo.c("b")
    repo.c("c")
    repo.s("git queue init base")
    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    repo.s("git queue save-patch")
    assert repo.qf.unapplied_patches == ["patches/0-b.patch"]
    assert (repo.directory / "patches/0-b.patch").exists()

    # Advance the base and rebase again
    repo.s("git checkout -q base")
    repo.c("D", filename="d")
    base2 = repo.sha("HEAD")
    repo.s("git checkout -q master")
    repo.s("git queue rebase")

    assert repo.qf.unapplied_patches == ["patches/0-b.patch"]
    assert (repo.directory / "patches/0-b.patch").exists()
    assert [b.sha for b in repo.qf.baselines] == [base2]


def test_save_patch_survives_rebase_bare(repo: Git):
    "patch files are re-committed to the branch when a bare queue is rebased"
    repo.c("a")
    repo.s("git branch base HEAD")
    repo.c("b")
    repo.c("c")
    repo.s("git queue init --bare base")
    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    repo.s("git queue save-patch")
    assert repo.qf.unapplied_patches == ["patches/0-b.patch"]
    assert (repo.directory / "patches/0-b.patch").exists()

    # Advance the base and rebase again
    repo.s("git checkout -q base")
    repo.c("D", filename="d")
    base2 = repo.sha("HEAD")
    repo.s("git checkout -q master")
    repo.s("git queue rebase")

    assert repo.qf.unapplied_patches == ["patches/0-b.patch"]
    assert (repo.directory / "patches/0-b.patch").exists()
    assert [b.sha for b in repo.qf.baselines] == [base2]


def test_apply_patch_clean(repo: Git):
    "apply applies cleanly when the conflicting file has been removed"
    repo.c("a")
    repo.s("git branch base HEAD")
    repo.c("b")
    repo.c("c")
    repo.s("git queue init base")
    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}
    repo.s("git queue save-patch")
    # "b" has "B" content; remove it so b.patch can apply via 3-way merge
    repo.s("git rm b -q && git commit -m 'remove b' -q")

    repo.s("git queue apply")

    assert repo.qf.unapplied_patches is None
    assert not (repo.directory / "patches/0-b.patch").exists()
    assert "apply patch: b" in repo.log()
    assert repo.r("b") == "b"


def test_apply_patch_conflict(repo: Git):
    "apply suspends on conflict; resolved state is committed on continue"
    repo.c("a")
    repo.s("git branch base HEAD")
    repo.c("b")
    repo.c("c")
    repo.s("git queue init base")
    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}
    repo.s("git queue save-patch")
    # b.patch conflicts with the existing "B" content in "b"
    repo.s("git queue apply; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}

    repo.w("b", "resolved\n")
    repo.s("git add b")
    repo.s("git queue continue")

    assert repo.qf.unapplied_patches is None
    assert not (repo.directory / "patches/0-b.patch").exists()
    assert "apply patch: b" in repo.log()


def test_apply_patch_none(repo: Git):
    "apply exits non-zero when there are no unapplied patches"
    repo.c("a")
    repo.s("git branch base HEAD")
    repo.c("b")
    repo.s("git queue init base")
    assert not repo.t("git queue apply")


def test_rebase_loop(remote_repo):
    local, remote = remote_repo
    remote.c("base-init")
    remote.s("git checkout -b base-branch")
    remote.c("base-work")
    local.s("git fetch origin")
    local.s("git checkout -b q origin/base-branch")
    local.s("git queue init origin/base-branch")
    local.c("patch")
    remote.s("git checkout master")
    remote.s("git branch -D base-branch")
    local.s("git fetch --prune origin")
    local.s(
        "git queue rebase --remove refs/remotes/origin/base-branch",
        check_error="Cannot rebase queue onto zero baselines",
    )


def test_rebase_conflict_resolved_to_empty(repo: Git):
    """Resolving a rebase conflict in favor of the baseline leaves the patch empty."""
    repo.c("0")
    repo.s("git checkout -q -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.w("shared", "patch version")
    repo.s("git add shared && git commit -q -m patch")

    # the baseline picks up its own version of the same file
    repo.s("git checkout -q base")
    repo.w("shared", "base version")
    repo.s("git add shared && git commit -q -m base2")

    repo.s("git checkout -q q")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"shared"}

    # take the baseline's version: the patch now does nothing
    repo.w("shared", "base version")
    repo.s("git add shared")
    repo.s("git queue continue")

    assert repo.log() == ["0", "base1", "base2", "baseline", "patch"]
    assert repo.r("shared") == "base version"
    assert repo.is_clean()
    assert repo.t("git diff --exit-code HEAD^ HEAD")


def test_rebase_conflict_with_unstaged_changes(repo: Git):
    """Unstaged changes suspend the rebase again instead of being thrown away."""
    repo.c("0")
    repo.s("git checkout -q -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.w("shared", "patch version")
    repo.s("git add shared && git commit -q -m patch")

    repo.s("git checkout -q base")
    repo.w("shared", "base version")
    repo.s("git add shared && git commit -q -m base2")

    repo.s("git checkout -q q")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    assert repo.unmerged() == {"shared"}

    repo.w("shared", "resolved")
    repo.s("git add shared")
    repo.w("base1", "work in progress")  # forgot to stage this

    repo.s("git queue continue; [[ $? = 2 ]]")
    assert repo.r("base1") == "work in progress"
    repo.s("git queue status")

    repo.s("git add base1")
    repo.s("git queue continue")

    assert repo.log() == ["0", "base1", "base2", "baseline", "patch"]
    assert repo.r("shared") == "resolved"
    assert repo.r("base1") == "work in progress"
    assert repo.is_clean()


def test_apply_patch_conflict_resolved_to_empty(repo: Git):
    """An apply whose resolution leaves nothing to commit suspends with advice."""
    repo.c("a")
    repo.s("git branch base HEAD")
    repo.c("b")
    repo.s("git queue init base")
    repo.s("git checkout -q base")
    repo.c("B", filename="b")
    repo.s("git checkout -q master")
    repo.s("git queue rebase; [[ $? = 2 ]]")
    repo.s("git queue save-patch")
    repo.s("git queue apply; [[ $? = 2 ]]")
    assert repo.unmerged() == {"b"}

    # resolve by keeping what's already there: the patch has nothing left to add
    repo.w("b", "B")
    repo.s("git add b")
    repo.s("git queue continue; [[ $? = 2 ]]")
    repo.s("git queue status")

    # the patch stays unapplied after skipping it
    repo.s("git queue skip")
    assert repo.qf.unapplied_patches == ["patches/0-b.patch"]
    assert repo.is_clean()


def test_skip_after_second_suspend(repo: Git):
    """`skip` and `save-patch` are still available after suspending a second time."""
    repo.c("0")
    repo.s("git checkout -q -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.w("shared", "patch version")
    repo.s("git add shared && git commit -q -m patch")

    repo.s("git checkout -q base")
    repo.w("shared", "base version")
    repo.s("git add shared && git commit -q -m base2")

    repo.s("git checkout -q q")
    repo.s("git queue rebase; [[ $? = 2 ]]")

    # resolve, but leave something unstaged, which suspends again
    repo.w("shared", "resolved")
    repo.s("git add shared")
    repo.w("base1", "work in progress")
    repo.s("git queue continue; [[ $? = 2 ]]")

    repo.s("git queue skip")
    assert repo.log() == ["0", "base1", "base2", "baseline"]
    assert repo.r("base1") == "work in progress"  # skip keeps it too


def test_save_patch_after_second_suspend(repo: Git):
    """`save-patch` is still available after suspending a second time."""
    repo.c("0")
    repo.s("git checkout -q -b base")
    repo.c("base1")
    repo.s("git queue init -b q base")
    repo.w("shared", "patch version")
    repo.s("git add shared && git commit -q -m patch")

    repo.s("git checkout -q base")
    repo.w("shared", "base version")
    repo.s("git add shared && git commit -q -m base2")

    repo.s("git checkout -q q")
    repo.s("git queue rebase; [[ $? = 2 ]]")

    # resolve, but leave something unstaged, which suspends again
    repo.w("shared", "resolved")
    repo.s("git add shared")
    repo.w("base1", "work in progress")
    repo.s("git queue continue; [[ $? = 2 ]]")

    repo.s("git queue save-patch")
    assert repo.qf.unapplied_patches == ["patches/0-patch.patch"]
    assert repo.log() == ["0", "base1", "base2", "baseline", "save patch"]


def test_abort_baseline_merge_with_modified_files(repo: Git):
    "abort works even if a file the merge staged has been modified in the worktree"

    repo.s("git commit --allow-empty -m0")

    repo.s("git checkout -q -b a master")
    repo.w("x", "a")
    repo.s("git add x && git commit -q -m a")

    repo.s("git checkout -q -b b master")
    repo.w("x", "b")
    repo.w("z", "z")
    repo.s("git add x z && git commit -q -m b")

    repo.s("git checkout -q -b q master")
    repo.s("git queue init a b")
    repo.c("c")
    sha = repo.sha("HEAD")

    repo.s("git queue rebase; [[ $? = 2 ]]")
    # z is cleanly staged by the suspended merge.  Modify it in the worktree.
    repo.s("git diff --cached --quiet -- z; [[ $? = 1 ]]")
    repo.w("z", "modified")

    repo.s("git queue abort")
    assert repo.sha("HEAD") == sha
    assert repo.so("git symbolic-ref HEAD").strip() == "refs/heads/q"
    repo.s("! test -f .git/MERGE_HEAD")
