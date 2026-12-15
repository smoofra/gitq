import re

from .fixtures import Git, repo

_ = repo


def test_swap(repo: Git):
    repo.s("git commit --allow-empty -m 0")
    repo.w("a", "aaa")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("x", "xxx")
    repo.s("git add .")
    repo.s("git commit -q -m x")
    assert repo.log() == ["0", "a", "x"]
    sha = repo.sha("HEAD")
    repo.s("git swap")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["0", "x", "a"]


def test_swap_subdir(repo: Git):
    repo.c("a")
    repo.c("b")
    assert "".join(repo.log()) == "ab"
    sha = repo.sha("HEAD")
    repo.s("mkdir subdir")
    repo.s("cd subdir && git swap")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "ba"


def test_swap_root(repo: Git):
    repo.w("a", "aaa")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("x", "xxx")
    repo.s("git add .")
    repo.s("git commit -q -m x")
    sha = repo.sha("HEAD")
    assert repo.log() == ["a", "x"]
    repo.s("git swap")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["x", "a"]
    assert all("temp" not in branch for branch in repo.branches())


def test_swap_empty(repo: Git):
    repo.s("git commit --allow-empty -m 0")
    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    sha = repo.sha("HEAD")
    repo.s("git swap")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "a0"
    repo.s("git swap")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "0a"


def test_resume(repo: Git):
    repo.s("git commit --allow-empty -m 0")
    repo.w("a", "aaa")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("a", "aaa\nbbb")
    repo.s("git add .")
    repo.s("git commit -q -m b")
    assert repo.log() == ["0", "a", "b"]
    sha = repo.sha("HEAD")
    repo.s("git swap; [[ $? = 2 ]]")
    repo.s("git swap --status")
    repo.w("a", "bbb")
    repo.s("git add -u")
    repo.s("git swap --continue")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["0", "b", "a"]


def test_resume_root(repo: Git):
    repo.w("a", "aaa")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("a", "aaa\nbbb")
    repo.s("git add .")
    repo.s("git commit -q -m b")
    assert repo.log() == ["a", "b"]
    sha = repo.sha("HEAD")
    repo.s("git swap; [[ $? = 2 ]]")
    repo.w("a", "bbb")
    repo.s("git add -u")
    repo.s("git swap --continue")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["b", "a"]


def test_keep_going(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    repo.w("b", "BBBBBB")
    repo.s("git add .")
    repo.s("git commit -q -m B")
    sha = repo.sha("HEAD")
    repo.s("git swap --keep-going --no-edit")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abBcdefg"


def test_keep_going_baseline(repo: Git):
    for c in "abcde":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
        if c == "b":
            repo.s("git queue init HEAD")
    repo.w("x", "x")
    repo.s("git add .")
    repo.s("git commit -q -m X")
    sha = repo.sha("HEAD")
    assert repo.log() == ["a", "b", "initialized queue", "c", "d", "e", "X"]
    repo.s("git swap --keep-going")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["a", "b", "X", "initialized queue", "c", "d", "e"]


def test_keep_going_bare_queue_baseline(repo: Git):
    "a bare queue's baseline is found through its branch, even though swap detaches HEAD"
    for c in "abcde":
        repo.c(c)
        if c == "b":
            repo.s("git queue init --bare HEAD")
    repo.c("X")
    sha = repo.sha("HEAD")
    assert repo.log() == ["a", "b", "c", "d", "e", "X"]
    repo.s("git swap --keep-going")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["a", "b", "X", "c", "d", "e"]


def test_keep_going_upstream_baseline(repo: Git):
    for c in "abcde":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
        if c == "b":
            repo.s("git branch upstream")
            repo.s("git branch --set-upstream-to=upstream")
    repo.w("x", "x")
    repo.s("git add .")
    repo.s("git commit -q -m X")
    sha = repo.sha("HEAD")
    assert repo.log() == ["a", "b", "c", "d", "e", "X"]
    repo.s("git swap --keep-going")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["a", "b", "X", "c", "d", "e"]


def test_keep_going_upstream_force(repo: Git):
    for c in "abcde":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
        if c == "b":
            repo.s("git branch upstream")
            repo.s("git branch --set-upstream-to=upstream")
    repo.w("x", "x")
    repo.s("git add .")
    repo.s("git commit -q -m X")
    sha = repo.sha("HEAD")
    assert repo.log() == ["a", "b", "c", "d", "e", "X"]
    repo.s("git swap --keep-going --force")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["X", "a", "b", "c", "d", "e"]


def test_middle(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    sha = repo.sha("HEAD")
    repo.s("git swap :/e")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abcedfg"


def test_middle_keep_going(repo: Git):

    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    repo.w("b", "BBBBBB")
    repo.s("git add .")
    repo.s("git commit -q -m B")

    for c in "hij":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    sha = repo.sha("HEAD")
    repo.s("git swap --keep-going --no-edit :/B")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abBcdefghij"


def test_keep_going_root(repo: Git):
    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")

    repo.w("b", "b")
    repo.s("git add .")
    repo.s("git commit -q -m b")

    sha = repo.sha("HEAD")
    repo.s("git swap --keep-going")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "ba"


def test_keep_going_root_longer(repo: Git):
    for c in "abcd":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    sha = repo.sha("HEAD")
    repo.s("git swap --keep-going")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "dabc"


def test_keep_going_root_longer_empty(repo: Git):
    repo.s("git commit --allow-empty -m 0")
    for c in "abcd":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    sha = repo.sha("HEAD")
    repo.s("git swap --keep-going")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "d0abc"


def test_resume_middle(repo: Git):

    for c in "abcd":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    repo.w(
        "d",
        """
        d
        D
        """,
    )
    repo.s("git add .")
    repo.s("git commit -q -m D")

    for c in "efg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    sha = repo.sha("HEAD")
    repo.s("git swap -e :/D; [[ $? = 2 ]]")

    repo.w("d", "D")
    repo.s("git add -u")
    repo.s("git swap --continue")

    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abcDdefg"


def test_resume_middle_fixup(repo: Git):

    for c in "abcd":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    repo.w(
        "d",
        """
        d
        D
        """,
    )
    repo.s("git add .")
    repo.s("git commit -q -m D")

    for c in "efg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    sha = repo.sha("HEAD")
    repo.s("git swap -e :/D; [[ $? = 2 ]]")
    repo.s("git swap --fixup")

    assert repo.t(f"git diff --exit-code --quiet {sha} HEAD")
    assert "".join(repo.log()) == "abcdefg"


def test_resume_fixup(repo: Git):

    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")

    repo.w("b", "b")
    repo.s("git add .")
    repo.s("git commit -q -m b")

    repo.w("b", "B")
    repo.s("git add .")
    repo.s("git commit -q -m B")

    repo.w("c", "c")
    repo.s("git add .")
    repo.s("git commit -q -m c")

    assert "".join(repo.log()) == "abBc"
    sha = repo.sha("HEAD")
    repo.s("git swap -e :/B; [[ $? = 2 ]]")
    repo.s("git swap --fixup")
    assert repo.t(f"git diff --exit-code --quiet {sha} HEAD")
    assert "".join(repo.log()) == "abc"


def test_resume_squash(repo: Git):

    repo.s("git config author.name Foo")
    repo.s("git config author.email foo@example.com")

    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")

    repo.s("git config author.name Bar")
    repo.s("git config author.email bar@example.com")

    repo.w("b", "b")
    repo.s("git add .")
    repo.s("git commit -q -m b")

    author = repo.commit("HEAD").author

    repo.s("git config author.name Foo")
    repo.s("git config author.email foo@example.com")

    repo.w("b", "B")
    repo.s("git add .")
    repo.s("git commit -q -m B")

    repo.w("c", "c")
    repo.s("git add .")
    repo.s("git commit -q -m c")

    assert "".join(repo.log()) == "abBc"
    sha = repo.sha("HEAD")
    repo.s("git swap -e :/B; [[ $? = 2 ]]")
    repo.s("EDITOR=true git swap --squash")
    assert repo.t(f"git diff --exit-code --quiet {sha} HEAD")
    assert "".join(repo.log()) == "abc"

    a = repo.commit("HEAD^^")
    assert a.message == "a\n"
    assert a.author.startswith("Foo <foo@example.com>")

    b = repo.commit("HEAD^")
    assert b.message == "b\n\nB\n"
    assert b.author == author
    assert b.author.startswith("Bar <bar@example.com>")

    c = repo.commit("HEAD")
    assert c.message == "c\n"
    assert c.author.startswith("Foo <foo@example.com>")


def test_resume_fixup_root(repo: Git):

    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")

    repo.w("a", "A")
    repo.s("git add .")
    repo.s("git commit -q -m A")

    repo.w("b", "b")
    repo.s("git add .")
    repo.s("git commit -q -m b")

    repo.w("c", "c")
    repo.s("git add .")
    repo.s("git commit -q -m c")

    assert "".join(repo.log()) == "aAbc"
    sha = repo.sha("HEAD")
    repo.s("git swap -e :/A; [[ $? = 2 ]]")
    repo.s("git swap --fixup")
    assert repo.t(f"git diff --exit-code --quiet {sha} HEAD")
    assert "".join(repo.log()) == "abc"


def test_resume_squash_root(repo: Git):

    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")

    repo.w("a", "A")
    repo.s("git add .")
    repo.s("git commit -q -m A")

    repo.w("b", "b")
    repo.s("git add .")
    repo.s("git commit -q -m b")

    repo.w("c", "c")
    repo.s("git add .")
    repo.s("git commit -q -m c")

    assert "".join(repo.log()) == "aAbc"
    sha = repo.sha("HEAD")
    repo.s("git swap -e :/A; [[ $? = 2 ]]")
    repo.s("EDITOR=true git swap --squash")
    assert repo.t(f"git diff --exit-code --quiet {sha} HEAD")
    assert "".join(repo.log()) == "abc"

    a = repo.commit("HEAD^^")
    assert a.message == "a\n\nA\n"


def test_keep_going_stop(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    repo.w("b", "BBBBBB")
    repo.s("git add .")
    repo.s("git commit -q -m B")
    sha = repo.sha("HEAD")
    repo.s("git swap --keep-going -e; [[ $? = 2 ]]")
    repo.s("git swap --stop")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abBcdefg"


def test_keep_going_fixup(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    repo.w("b", "BBBBBB")
    repo.s("git add .")
    repo.s("git commit -q -m B")
    sha = repo.sha("HEAD")
    assert "".join(repo.log()) == "abcdefgB"
    repo.s("git swap --keep-going -e; [[ $? = 2 ]]")
    repo.s("git swap --fixup")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abcdefg"


def test_keep_going_squash(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    repo.w("b", "BBBBBB")
    repo.s("git add .")
    repo.s("git commit -q -m B")
    sha = repo.sha("HEAD")
    assert "".join(repo.log()) == "abcdefgB"
    repo.s("git swap --keep-going -e; [[ $? = 2 ]]")
    repo.s("EDITOR=true git swap --squash")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abcdefg"


def test_keep_going_continue(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    repo.w("c", "c\nC")
    repo.s("git add .")
    repo.s("git commit -q -m C")
    sha = repo.sha("HEAD")
    assert "".join(repo.log()) == "abcdefgC"
    repo.s("git swap --keep-going -e; [[ $? = 2 ]]")
    repo.w("c", "C")
    repo.s("git add -u")
    repo.s("git swap --continue")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "Cabcdefg"


def test_swap_failed_root(repo: Git):
    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("a", "A")
    repo.s("git add .")
    repo.s("git commit -q -m A")
    repo.s("git swap --no-edit; [[ $? = 1 ]]")
    assert "".join(repo.log()) == "aA"


def test_resume_twice(repo: Git):
    repo.s("git commit --allow-empty -m 0")
    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("a", "a\nb")
    repo.s("git add .")
    repo.s("git commit -q -m b")
    assert repo.log() == ["0", "a", "b"]
    sha = repo.sha("HEAD")
    repo.s("git swap; [[ $? = 2 ]]")
    repo.s("git swap --continue; [[ $? = 2 ]]")
    repo.w("a", "b")
    repo.s("git add -u")
    repo.s("git swap --continue")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["0", "b", "a"]


def test_keep_going_resume_twice(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    repo.w("z", "z")
    repo.w("a", "a\nz")
    repo.w("d", "d\nz")
    repo.s("git add .")
    repo.s("git commit -q -m z")

    sha = repo.sha("HEAD")
    repo.s("git swap --keep-going; [[ $? = 2 ]]")

    assert repo.unmerged_files() == {"d"}
    repo.w("d", "z")
    repo.s("git add d")

    repo.s("git swap --continue; [[ $? = 2 ]]")

    assert repo.unmerged_files() == {"a"}
    repo.w("a", "z")
    repo.s("git add a")

    repo.s("git swap --continue")

    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "zabcdefg"


def test_swap_up(repo: Git):
    repo.s("git commit --allow-empty -m 0")
    repo.w("a", "aaa")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("x", "xxx")
    repo.s("git add .")
    repo.s("git commit -q -m x")
    assert repo.log() == ["0", "a", "x"]
    sha = repo.sha("HEAD")
    repo.s("git swap --up HEAD^")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["0", "x", "a"]


def test_swap_up_root(repo: Git):
    repo.w("a", "aaa")
    repo.s("git add .")
    repo.s("git commit -q -m a")
    repo.w("x", "xxx")
    repo.s("git add .")
    repo.s("git commit -q -m x")
    sha = repo.sha("HEAD")
    assert repo.log() == ["a", "x"]
    repo.s("git swap --up HEAD^")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.log() == ["x", "a"]
    assert all("temp" not in branch for branch in repo.branches())


def test_keep_going_up(repo: Git):
    for c in "abcd":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    repo.w("a", "A")
    repo.s("git add .")
    repo.s("git commit -q -m A")

    for c in "efg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    assert "".join(repo.log()) == "abcdAefg"
    sha = repo.sha("HEAD")

    repo.s("git swap --keep-going --up --no-edit :/a")

    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "bcdaAefg"


def test_keep_going_up_stop(repo: Git):
    for c in "abcd":
        repo.c(c)
    repo.c("A", filename="a")
    for c in "efg":
        repo.c(c)

    assert "".join(repo.log()) == "abcdAefg"
    sha = repo.sha("HEAD")

    repo.s("git swap --keep-going --up :/a; [[ $? = 2 ]]")
    repo.s("git swap --stop")

    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "bcdaAefg"


def test_keep_going_up_fixup(repo: Git):
    for c in "abcd":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    repo.w("a", "A")
    repo.s("git add .")
    repo.s("git commit -q -m A")

    for c in "efg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    assert "".join(repo.log()) == "abcdAefg"
    sha = repo.sha("HEAD")

    repo.s("git swap --keep-going --up :/a; [[ $? = 2 ]]")

    repo.s("git swap --fixup")

    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "bcdaefg"


def test_middle_up(repo: Git):
    for c in "abcdefg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")
    sha = repo.sha("HEAD")
    repo.s("git swap --up :/d")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abcedfg"


def test_resume_middle_up(repo: Git):

    for c in "abcd":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    repo.w(
        "d",
        """
        d
        D
        """,
    )
    repo.s("git add .")
    repo.s("git commit -q -m D")

    for c in "efg":
        repo.w(c, c)
        repo.s("git add .")
        repo.s(f"git commit -q -m {c}")

    assert "".join(repo.log()) == "abcdDefg"
    sha = repo.sha("HEAD")
    repo.s("git swap -e --up :/d; [[ $? = 2 ]]")

    repo.w("d", "D")
    repo.s("git add -u")
    repo.s("git swap --continue")

    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abcDdefg"


def test_deleted(repo: Git):

    repo.w("a", "a")
    repo.s("git add . && git commit -m a")

    repo.s("git rm a && git commit -m A")

    repo.w("b", "b")
    repo.s("git add . && git commit -m b")

    sha = repo.sha("HEAD")
    assert "".join(repo.log()) == "aAb"

    repo.s("git swap")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abA"
    assert not repo.others()


def test_resume_empty(repo: Git):
    "A resolution that leaves the swapped-down commit empty still holds content constant"
    repo.s("git commit --allow-empty -m 0")
    repo.w("x", "base")
    repo.s("git add . && git commit -q -m base")
    repo.w("x", "two")
    repo.s("git add . && git commit -q -m two")
    repo.w("x", "one")
    repo.s("git add . && git commit -q -m one")
    sha = repo.sha("HEAD")

    repo.s("git swap; [[ $? = 2 ]]")
    assert repo.unmerged() == {"x"}

    # resolve by keeping the base content, so "one" has nothing left to do
    repo.w("x", "base")
    repo.s("git add -u")
    repo.s("git swap --continue")

    assert repo.log() == ["0", "base", "one", "two"]
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.t("git diff --exit-code HEAD~2 HEAD^")  # "one" is now empty
    assert repo.is_clean()


def test_resume_unstaged(repo: Git):
    "Unstaged changes suspend the swap again instead of being thrown away"
    repo.s("git commit --allow-empty -m 0")
    repo.w("other", "other")
    repo.s("git add . && git commit -q -m other")
    repo.w("a", "aaa")
    repo.s("git add . && git commit -q -m a")
    repo.w("a", "aaa\nbbb")
    repo.s("git add . && git commit -q -m b")
    sha = repo.sha("HEAD")

    repo.s("git swap; [[ $? = 2 ]]")
    repo.w("a", "bbb")
    repo.s("git add -u")
    repo.w("other", "work in progress")  # forgot to stage this

    repo.s("git swap --continue; [[ $? = 2 ]]")
    assert repo.r("other") == "work in progress"
    repo.s("git swap --status")

    repo.s("git add -u")
    repo.s("git swap --continue")
    assert repo.log() == ["0", "other", "b", "a"]
    # swap holds the final content constant, so the staged edit lands in "b"
    # and is reverted by "a".  It is noise in the history, but it is not lost.
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert repo.r("other") == "other"
    assert "work in progress" in repo.so("git show HEAD^:other")


def squashable(repo: Git) -> None:
    "Set up a conflicting swap that can be resolved by squashing."
    repo.w("a", "a")
    repo.s("git add .")
    repo.s("git commit -q -m b")
    repo.w("a", "A")
    repo.s("git add .")
    repo.s("git commit -q -m B")
    repo.s("git swap -e; [[ $? = 2 ]]")


def test_squash_no_edit_message(repo: Git):
    squashable(repo)
    repo.s("EDITOR=false git swap --squash --no-edit-message")
    assert repo.commit("HEAD").message == "b\n\nB\n"


def test_squash_message(repo: Git):
    squashable(repo)
    repo.s("EDITOR=false git swap --squash -m 'squashed message'")
    assert repo.commit("HEAD").message == "squashed message\n"


def test_squash_message_from_a_file(repo: Git):
    squashable(repo)
    repo.w("msg.txt", "from a file\n\nwith a body")
    repo.s("EDITOR=false git swap --squash -F msg.txt")
    assert repo.commit("HEAD").message == "from a file\n\nwith a body\n"


def test_squash_message_requires_squash(repo: Git):
    repo.c("a")
    # argparse errors go to stderr
    repo.s("git swap -m x 2>&1", check_error="only for --squash")


def test_status_suggests_squash(repo: Git):
    "A conflict only in lines the swapped-past commit added suggests squashing"
    repo.w("a", "1\n2\n3")
    repo.s("git add . && git commit -q -m 0")
    repo.w("a", "1\n2\nnew\n3")
    repo.s("git add . && git commit -q -m b")
    repo.w("a", "1\n2\nNEW\n3")
    repo.s("git add . && git commit -q -m B")
    repo.s("git swap; [[ $? = 2 ]]")
    for command in ("git swap --status", "git queue status"):
        out = repo.so(command)
        assert re.search(
            r"lines added by\n\t\w+ b\nso this commit only revises it:\n\t\w+ B\n", out
        )
        assert "`git swap --squash`" in out
    repo.w("a", "garbage")  # a half-written resolution doesn't matter
    assert "`git swap --squash`" in repo.so("git swap --status")
    repo.s("EDITOR=false git swap --squash --no-edit-message")
    assert repo.log() == ["0", "b"]
    assert repo.r("a") == "1\n2\nNEW\n3"


def test_status_suggests_squash_new_file(repo: Git):
    "Revising a file the swapped-past commit created suggests squashing"
    squashable(repo)
    assert "`git swap --squash`" in repo.so("git swap --status")


def test_status_no_squash_hint(repo: Git):
    "A conflict in lines that were already there is a real conflict"
    repo.w("a", "x")
    repo.s("git add . && git commit -q -m 0")
    repo.w("a", "y")
    repo.s("git add . && git commit -q -m b")
    repo.w("a", "z")
    repo.s("git add . && git commit -q -m B")
    repo.s("git swap; [[ $? = 2 ]]")
    out = repo.so("git swap --status")
    assert "Unmerged paths:" in out
    assert "--squash" not in out


def test_swap_to_down(repo: Git):
    for c in "abcdefg":
        repo.c(c)
    sha = repo.sha("HEAD")
    repo.s("git swap :/f --to :/b")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abfcdeg"


def test_swap_to_down_from_head(repo: Git):
    for c in "abcdefg":
        repo.c(c)
    sha = repo.sha("HEAD")
    repo.s("git swap --to :/c")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "abcgdef"


def test_swap_to_up(repo: Git):
    for c in "abcdefg":
        repo.c(c)
    sha = repo.sha("HEAD")
    repo.s("git swap :/b --to :/f")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "acdebfg"


def test_swap_to_root(repo: Git):
    for c in "abcd":
        repo.c(c)
    sha = repo.sha("HEAD")
    repo.s("git swap :/a --to :/d")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "bcad"
    repo.s("git swap :/d --to :/b")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "bdca"
    assert all("temp" not in branch for branch in repo.branches())


def test_swap_to_adjacent(repo: Git):
    for c in "abc":
        repo.c(c)
    repo.s("git swap :/c --to :/b", check_error="already adjacent")
    repo.s("git swap :/b --to :/c", check_error="already adjacent")
    repo.s("git swap :/b --to :/b", check_error="itself")
    assert "".join(repo.log()) == "abc"


def test_swap_to_resume(repo: Git):
    for c in "abcd":
        repo.c(c)
    repo.c("B", filename="b", content="b\nB")
    for c in "ef":
        repo.c(c)
    sha = repo.sha("HEAD")
    repo.s("git swap :/B --to :/a; [[ $? = 2 ]]")
    repo.w("b", "B")
    repo.s("git add -u")
    repo.s("git swap --continue")
    assert repo.t(f"git diff --exit-code {sha} HEAD")
    assert "".join(repo.log()) == "aBbcdef"


def test_swap_to_no_edit_fails(repo: Git):
    "Without --edit, a conflict short of TARGET fails, rather than stopping there"
    for c in "abcd":
        repo.c(c)
    repo.c("B", filename="b", content="b\nB")
    sha = repo.sha("HEAD")
    repo.s("git swap --no-edit --to :/a", check_error="Swap failed")
    assert repo.sha("HEAD") == sha
    assert repo.is_clean()


def test_swap_to_baseline(repo: Git):
    for c in "abc":
        repo.c(c)
    repo.s("git branch upstream && git branch --set-upstream-to=upstream")
    repo.c("d")
    sha = repo.sha("HEAD")
    repo.s("git swap --to :/a", check_error="baseline")
    assert repo.sha("HEAD") == sha
    repo.s("git swap --force --to :/a")
    assert "".join(repo.log()) == "adbc"
