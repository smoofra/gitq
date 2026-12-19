import os
import subprocess
import re
import email
from typing import List, Iterator, NamedTuple, Set, Iterable, Tuple, Optional, Any
from pathlib import Path
from contextlib import contextmanager
from functools import cache
from tempfile import NamedTemporaryFile

from .output import Output


FNULL = open(os.devnull, "w")

# How many paths to hand a single `git checkout`, so a big list can't run into
# the command line length limit.
PATHS_PER_CHECKOUT = 100

# Diff options required for output that `git apply` can consume.  --binary emits
# literal binary deltas (and implies --full-index) instead of "Binary files differ";
# textconv and external diff drivers produce diffs that read well but don't apply.
BINARY_SAFE_DIFF = ("--binary", "--no-textconv", "--no-ext-diff")


class GitFailed(Exception):

    def __init__(self, message: str, *, rc: int):
        super().__init__(message)
        self.rc = rc


class MergeFound(Exception):
    pass


class UserError(Exception):
    pass


class AuthorDate(NamedTuple):
    name: str
    email: str
    date: str


class Upstream(NamedTuple):
    ref: "Ref"
    url: str


def split_author(line: str) -> AuthorDate:
    m = re.match(r"\s*([^\<\>]+) <([^\<\>]+)> ([\d\-\+\s]+?)\s*$", line)
    assert m
    return AuthorDate(m.group(1), m.group(2), m.group(3))


class DupRecord(NamedTuple):
    "a record output by `git cherry`"

    is_new: bool
    sha: "Sha"

    @property
    def is_duplicate(self):
        return not self.is_new


def coalesce(lines: Iterable[str]) -> Iterator[str]:
    cur = None
    for line in lines:
        if cur is None:
            cur = line
            continue
        if line.startswith(" "):
            cur += line
            continue
        yield cur
        cur = line
    if cur is not None:
        yield cur


class StatusEntry(NamedTuple):
    staged: str  # index status char (' ', 'M', 'A', 'D', 'R', 'C', 'U', '?', '!')
    unstaged: str  # working tree status char
    path: str
    orig_path: Optional[str]  # set for renames/copies


# The trailer that marks a commit as one this tool made, and says what for.
GITQ_TYPE = "GitQ-Type"

# The patch file header that says how many lines of the payload are the commit body.
GITQ_BODY_LINES = "GitQ-Body-Lines"

# Unmerged `git status --porcelain` codes, with the descriptions git itself uses.
CONFLICT_DESCRIPTIONS = {
    "DD": "both deleted",
    "AU": "added by us",
    "UD": "deleted by them",
    "UA": "added by them",
    "DU": "deleted by us",
    "AA": "both added",
    "UU": "both modified",
}


def parse_porcelain_z(output: str) -> Iterator[StatusEntry]:
    tokens = iter(output.split("\0"))
    for entry in tokens:
        if not entry:
            continue
        staged, unstaged, path = entry[0], entry[1], entry[3:]
        orig_path = None
        if staged in ("R", "C"):
            orig_path = next(tokens)
        yield StatusEntry(staged, unstaged, path, orig_path)


class Sha(str):
    def __new__(cls, value: str) -> "Sha":
        if not re.match(r"^[0-9a-f]+$", value, flags=re.IGNORECASE):
            breakpoint()
        return super().__new__(cls, value)


Ref = str  # fully qualified ref name

Branch = str  # branch name WITHOUT refs/heads/ prefix


class Commit(object):

    parents: List[Sha]
    git: "Git"

    def __init__(self, *, log: str, git: "Git"):
        self.git = git
        self.parents = list()
        (headers, message) = log.split("\n\n", 1)
        for header in coalesce(headers.split("\n")):
            (key, value) = header.strip().split(" ", 1)
            if key == "commit":
                self.sha = Sha(value)
            if key == "parent":
                self.parents.append(Sha(value))
            if key == "tree":
                self.tree = Sha(value)
            if key == "author":
                self.author = value
            if key == "committer":
                self.committer = value
            if key == "gpgsig":
                continue
        assert message.endswith("\n")
        lines = message[:-1].split("\n")
        assert all(x.startswith("    ") for x in lines)
        lines = [x[4:] for x in lines]
        self.message = "\n".join(lines) + "\n"

    @property
    def abbrev(self):
        return self.git.abbrev(self.sha)

    @property
    def summary(self) -> str:
        return f"{self.abbrev} {self.title}"

    @property
    def is_merge(self) -> bool:
        return len(self.parents) > 1

    @property
    def title(self) -> str:
        return self.message.split("\n", 1)[0]

    def __str__(self) -> str:
        return self.summary

    def __repr__(self) -> str:
        return self.summary

    def make_patch_file(self, directory: Path, *, index: Tuple[int, int] | None = None) -> Path:
        # The body can contain lines like "---" or "diff ...", so nothing in the
        # text reliably marks where it ends and the diff begins.  Say how long it is.
        body = self.git("log", "-1", "-z", "--format=%b", self.sha, quiet=True).removesuffix("\0")
        body_lines = body.count("\n")
        format = (
            "From %H Mon Sep 17 00:00:00 2001"
            + "%nFrom: %aN <%aE>"
            + "%nDate: %aD"
            + "%nSubject: [PATCH] %s"
            + "%nGitQ-Committer: %cN <%cE>"
            + "%nGitQ-CommitterDate: %cD"
            + "%nGitQ-Parents: %P"
            + f"%n{GITQ_BODY_LINES}: {body_lines}"
            + "%n%n%b"
        )
        filename = self.git("log", "-1", "--format=%f", self.sha, quiet=True).strip() + ".patch"
        if index is not None:
            i, num_digits = index
            filename = f"{i:0{num_digits}d}-{filename}"
        path = directory / filename
        with open(path, "wt") as f:
            cmd = [
                "git",
                "show",
                "--diff-merges=first-parent",
                *BINARY_SAFE_DIFF,
                "--format=" + format,
                self.sha,
            ]
            subprocess.run(cmd, check=True, stdout=f, cwd=self.git.directory, env=self.git.env)
        return path

    @property
    def gitq_type(self) -> str | None:
        "What this tool made the commit for, or None if it didn't make it."
        return self.trailers().get(GITQ_TYPE)

    def trailers(self) -> dict[str, str]:
        "parse RFC822 trailers from commit message"
        paragraphs = self.message.strip().split("\n\n")
        if not paragraphs:
            return {}
        return dict(email.message_from_string(paragraphs[-1]).items())

    def __hash__(self):
        return hash(self.sha)

    def __eq__(self, other):
        return self.sha == other.sha


def looks_like_trailers(s: str) -> bool:
    seen = False
    for line in s.strip().splitlines():
        if re.match(r"[^\s]+: ", line):
            seen = True
        elif re.match(r"\s", line):
            if not seen:
                return False
        else:
            return False
    return seen


def strip_trailer(message: str, key: str) -> str:
    "Remove any `key:` trailer lines from a commit message."
    kept = [line for line in message.splitlines() if not re.match(rf"{re.escape(key)}:\s", line)]
    return "\n".join(kept).rstrip() + "\n"


def add_trailer(message: str, key: str, value: str):
    message = message.rstrip()
    i = message.rfind("\n\n")
    if i >= 0 and looks_like_trailers(message[i + 2 :]):
        return f"{message}\n{key}: {value}\n"
    return f"{message}\n\n{key}: {value}\n"


class Patch(Commit):
    "A commit treated as a patch for purposes of hashing and comparison"

    patch_id: str

    def __init__(self, *, log: str, git: "Git"):
        super().__init__(log=log, git=git)
        self.patch_id = git.patch_id(self.sha)

    def __hash__(self):
        return hash(self.patch_id)

    def __eq__(self, other):
        try:
            other_patch_id = other.patch_id
        except AttributeError:
            return False
        return self.patch_id == other_patch_id


class Git:

    gitdir: Path  # .git
    directory: Path  # toplevel, and where commands are run from
    fetched: Set[str]
    env: dict[str, str]

    def __init__(self, directory=None, *, env=None):
        self.env = dict(os.environ if env is None else env)
        self.fetched = set()
        self.directory = Path(directory or ".")
        try:
            top = self("rev-parse", "--show-toplevel", quiet=True).strip()
        except GitFailed as e:
            raise UserError("Error: not a git repository") from e
        if not top:
            raise UserError("Error: cannot find working directory.  bare repository?")
        self.directory = Path(top)
        self.gitdir = self.directory / self("rev-parse", "--git-dir", quiet=True).strip()

    def abbrev_if_sha(self, x) -> str:
        if isinstance(x, Sha):
            return self.abbrev(x)
        else:
            return str(x)

    def cmd(
        self, cmd, *, quiet: bool = False, interactive: bool = False, comment: str = ""
    ) -> str:
        if not quiet:
            Output.log_cmd(list(map(self.abbrev_if_sha, cmd)), comment=comment)
        kw: dict[str, Any] = {"env": self.env}
        if interactive:
            kw["stderr"] = subprocess.PIPE
        else:
            kw["stdin"] = FNULL
            kw["stdout"] = subprocess.PIPE
            kw["stderr"] = subprocess.STDOUT
        proc = subprocess.Popen(cmd, cwd=self.directory, encoding="utf8", **kw)
        (out, err) = proc.communicate()
        if proc.wait() != 0:
            err = ((out or "") + (err or "")).strip()
            err, _ = re.subn(r"^", "\t", err, flags=re.MULTILINE)
            raise GitFailed(f"git failed:\n{err}", rc=proc.wait())
        return out

    def __call__(self, *args, quiet: bool = False, comment: str = "") -> str:
        return self.cmd(["git", *args], quiet=quiet, comment=comment)

    def cmd_test(self, args) -> bool:
        proc = subprocess.Popen(
            args,
            cwd=self.directory,
            stdin=FNULL,
            stdout=FNULL,
            stderr=FNULL,
            env=self.env,
        )
        if proc.wait() not in [0, 1]:
            raise GitFailed("git failed", rc=proc.wait())
        return not proc.wait()

    def sha(self, ref: Ref) -> Sha:
        return Sha(self.rev_parse(ref))

    def symbolic_full_name(self, commit: str) -> str | None:
        name = self.cmd(["git", "rev-parse", "--symbolic-full-name", commit], quiet=True).strip()
        return name or None

    def detach(self) -> None:
        self.cmd(["git", "checkout", self.sha("HEAD")], comment="detach")

    def rev_parse(self, *args) -> str:
        cmd = ["git", "rev-parse", "--revs-only", *args, "--"]
        return self.cmd(cmd, quiet=True).strip()

    def config(self, key: str) -> str | None:
        cmd = ["git", "config", "get", key]
        try:
            return self.cmd(cmd, quiet=True).strip()
        except GitFailed as e:
            if e.rc == 1:
                return None
            raise

    def remote_url(self, name: str) -> str:
        return self("remote", "get-url", name, quiet=True).strip()

    def upstream_branch(self, branch: Branch) -> Upstream | None:
        remote = self.config(f"branch.{branch}.remote")
        ref = self.config(f"branch.{branch}.merge")
        if remote and ref:
            return Upstream(ref, self.remote_url(remote))
        return None

    def upstream_sha(self, branch: Branch) -> Sha | None:
        "return the sha of the branch's upstream, or None"
        try:
            return self.sha(branch + "@{upstream}")
        except GitFailed as e:
            errors = [
                "no upstream configured for branch",
                "HEAD does not point to a branch",
            ]
            if any(s in str(e) for s in errors):
                return None
            raise

    def head(self) -> Ref | Sha:
        try:
            return self.cmd(["git", "symbolic-ref", "HEAD"], quiet=True).strip()
        except GitFailed:
            return self.sha("HEAD")

    def branch(self) -> Branch | None:
        head = self.head()
        if head.startswith("refs/heads/"):
            return head.removeprefix("refs/heads/")
        return None

    def force_checkout(self, branch: str, comment: str = "") -> None:
        self.cmd(["git", "checkout", "-f", branch], comment=comment)

    def commit(self, ref: str) -> Commit:
        log = self.cmd("git log -n1 --no-notes --pretty=raw".split() + [ref, "--"], quiet=True)
        return Commit(log=log, git=self)

    def commits(self, *refs: str, reverse: bool = False) -> List[Commit]:
        cmd = ["git", "log", "--topo-order", "-z", "--no-notes", "--pretty=raw"]
        if reverse:
            cmd.append("--reverse")
        cmd.extend(refs)
        cmd.append("--")
        logs = self.cmd(cmd, quiet=True)
        return [Commit(log=log, git=self) for log in logs.split("\x00") if log]

    def patches_and_merges(self, *refs: str, reverse: bool = False) -> List[Patch | Commit]:
        commits = self.commits(*refs, reverse=reverse)
        for commit in commits:
            if not commit.is_merge:
                commit.patch_id = self.patch_id(commit.sha)  # type: ignore
                commit.__class__ = Patch
        return commits

    def patches(self, *refs: str, reverse: bool = False) -> List[Patch]:
        return [c for c in self.patches_and_merges(*refs, reverse=reverse) if isinstance(c, Patch)]

    def checkout(self, branch: str, *, comment: str = "", orphan: bool = False) -> None:
        if orphan:
            cmd = ["git", "checkout", "--orphan", branch]
        else:
            self.check_untracked_in_the_way(branch)
            cmd = ["git", "checkout", branch]
        self.cmd(cmd, comment=comment)

    def untracked_in_the_way(self, ref: str) -> List[str]:
        """
        Untracked files that checking out `ref` would overwrite.

        Only a path `ref` adds can collide, because anything already in HEAD is
        tracked and so is not untracked by definition.  That makes this a tree
        diff and a handful of stat calls, rather than a walk of the worktree.
        """
        if self.on_orphan_branch():
            return []
        # the trailing "--" keeps a ref that is also a filename from being ambiguous
        cmd = ["git", "diff", "--name-only", "--no-renames", "--diff-filter=A", "HEAD", ref, "--"]
        added = self.cmd(cmd, quiet=True).splitlines()
        return [path for path in added if (self.directory / path).exists()]

    def check_untracked_in_the_way(self, ref: str) -> None:
        "Say which untracked files block a checkout, rather than letting git fail."
        if not (blocked := self.untracked_in_the_way(ref)):
            return
        raise UserError(
            f"Cannot check out {self.abbrev_if_sha(ref)}: "
            "these untracked files would be overwritten:\n"
            + "".join(f"\t{path}\n" for path in blocked)
            + "Move or remove them, then try again."
        )

    @property
    def continuation(self) -> Path:
        return self.gitdir / "continuation.yaml"

    def is_clean(self) -> bool:
        if self("diff-files", "--name-only", quiet=True):
            return False
        if self.on_orphan_branch():
            return True
        return not self("diff-index", "--cached", "--name-only", "HEAD", quiet=True)

    def has_staged_changes(self) -> bool:
        "True if the index differs from HEAD, or has any content at all on an unborn branch."
        if self.on_orphan_branch():
            return bool(list(self.ls_files()))
        return bool(self("diff-index", "--cached", "--name-only", "HEAD", quiet=True))

    def unstaged_files(self) -> List[str]:
        "Tracked files modified in the working tree.  Untracked files are ignored."
        return [entry.path for entry in self.status() if entry.unstaged not in (" ", "?")]

    @property
    def cherry_pick_in_progress(self) -> bool:
        return (self.gitdir / "CHERRY_PICK_HEAD").exists()

    @property
    def merge_in_progress(self) -> bool:
        return (self.gitdir / "MERGE_HEAD").exists()

    def _read_state(self, *path: str) -> str | None:
        "Read a state file in the git directory, if it exists"
        try:
            return self.gitdir.joinpath(*path).read_text().strip()
        except (FileNotFoundError, NotADirectoryError):
            return None

    def _describe(self, sha: str) -> str:
        try:
            return self.commit(sha).summary
        except GitFailed:
            return sha

    def operation_in_progress(self) -> List[str]:
        """
        Describe a plain git rebase, am, merge, cherry-pick or revert that is
        in progress, as lines of text.  Returns an empty list if there isn't one.
        """
        lines: List[str] = []

        for backend in ("rebase-merge", "rebase-apply"):
            if not (self.gitdir / backend).is_dir():
                continue
            if backend == "rebase-apply" and (self.gitdir / backend / "applying").exists():
                lines.append("A git am is in progress.")
                num, end = self._read_state(backend, "next"), self._read_state(backend, "last")
                if num and end:
                    lines.append(f"  applying patch {num} of {end}")
                return lines
            lines.append("A git rebase is in progress.")
            head_name = self._read_state(backend, "head-name") or "detached HEAD"
            head_name = head_name.removeprefix("refs/heads/")
            onto = self._read_state(backend, "onto")
            lines.append(f"  rebasing {head_name} onto {self._describe(onto) if onto else '?'}")
            if backend == "rebase-merge":
                num, end = self._read_state(backend, "msgnum"), self._read_state(backend, "end")
            else:
                num, end = self._read_state(backend, "next"), self._read_state(backend, "last")
            if (rebase_head := self._read_state("REBASE_HEAD")) is not None:
                where = f"stopped at {self._describe(rebase_head)}"
            else:
                where = "stopped"
            if num and end:
                where += f" (commit {num} of {end})"
            lines.append("  " + where)
            return lines

        if (merge_heads := self._read_state("MERGE_HEAD")) is not None:
            lines.append("A git merge is in progress.")
            into = self.branch() or self.abbrev(self.sha("HEAD"))
            for merge_head in merge_heads.split():
                lines.append(f"  merging {self._describe(merge_head)}")
            lines.append(f"     into {into}")
            return lines

        for verb, gerund, head in (
            ("cherry-pick", "cherry-picking", "CHERRY_PICK_HEAD"),
            ("revert", "reverting", "REVERT_HEAD"),
        ):
            if (sha := self._read_state(head)) is not None:
                lines.append(f"A git {verb} is in progress.")
                lines.append(f"  {gerund} {self._describe(sha)}")
                break

        # A multi-commit cherry-pick or revert keeps going after each commit
        # is resolved, so it is still in progress even with no *_HEAD.
        if (todo := self._read_state("sequencer", "todo")) is not None:
            remaining = [
                line for line in todo.splitlines() if line.strip() and not line.startswith("#")
            ]
            if not lines:
                verb = (
                    "revert" if remaining and remaining[0].startswith("revert") else "cherry-pick"
                )
                lines.append(f"A git {verb} is in progress.")
            if lines[-1].startswith("  "):
                remaining = remaining[1:]  # the first one is the one that stopped
            if remaining:
                s = "" if len(remaining) == 1 else "s"
                lines.append(f"  {len(remaining)} more commit{s} to go")

        return lines

    def unique_parent(self, commit: Commit) -> Commit:
        if len(commit.parents) != 1:
            raise MergeFound(f"{commit} is a merge")
        return self.commit(commit.parents[0])

    def unique_parent_or_root(self, commit: Commit) -> Commit | None:
        if len(commit.parents) == 0:
            return None
        else:
            return self.unique_parent(commit)

    def branches(self) -> Iterator[Branch]:
        for line in self.cmd(["git", "for-each-ref", "refs/heads"], quiet=True).splitlines():
            m = re.search(r"\trefs/heads/(.*?)\s*$", line)
            assert m
            yield m.group(1)

    def ref_exists(self, ref: str) -> bool:
        return self.cmd_test(["git", "rev-parse", "--verify", "--quiet", ref, "--"])

    def branch_exists(self, branch: Branch) -> bool:
        return self.ref_exists(f"refs/heads/{branch}")

    def ls_files(self, *args) -> Iterator[str]:
        for line in self.cmd(["git", "ls-files", *args], quiet=True).splitlines():
            yield line.rstrip()

    def on_orphan_branch(self) -> bool:
        """
        Returns true if HEAD points to a branch name which does not yet
        exist. This generally only happens after `git init`, or `git
        checkout --orphan`.
        """
        try:
            head = self.cmd(["git", "symbolic-ref", "HEAD"], quiet=True).strip()
        except GitFailed:
            return False
        return not self.ref_exists(head)

    def delete_index_and_files(self):
        Output.log_cmd("git ls-files -z | xargs -0 rm")
        for file in self.ls_files():
            path = self.directory / file
            if os.path.exists(path):
                os.unlink(path)
        self.cmd(["git", "read-tree", "--empty"])

    def cherry_pick_abort(self) -> None:
        if not self.cherry_pick_in_progress:
            return
        if self.on_orphan_branch():
            Output.log_cmd(["rm", self.gitdir / "CHERRY_PICK_HEAD"])
            (self.gitdir / "CHERRY_PICK_HEAD").unlink()
            self.delete_index_and_files()
            return
        try:
            self.cmd(["git", "cherry-pick", "--abort"])
        except GitFailed:
            # --abort rolls back with a merge-style reset, which refuses with
            # "Entry '<path>' not uptodate" when a file has both staged and
            # unstaged changes -- a resolution the user staged and then kept
            # editing.  We are throwing the cherry-pick away either way, and a
            # conflicted pick never moved HEAD, so take the tree back by force.
            Output.print("# cherry-pick --abort refused; resetting instead")
            self.cmd(["git", "cherry-pick", "--quit"])
            self.cmd(["git", "reset", "--hard", "HEAD"])

    def has_unmerged_files(self) -> bool:
        return bool(self.cmd(["git", "ls-files", "--unmerged"], quiet=True).strip())

    def unmerged_files(self) -> Set[str]:
        lines = self.cmd(["git", "ls-files", "--unmerged"], quiet=True).splitlines()
        return {line.strip().split("\t", 1)[1] for line in lines}

    def conflicts_have_empty_ours(self) -> bool:
        """
        True if there are unmerged paths, and in every conflict hunk the
        "ours" side is empty -- that is, every conflict is a change to lines
        that HEAD doesn't have at all.

        The conflicts are recomputed from the stages in the index, so this
        isn't fooled by a resolution the user has half-written in the
        working tree.
        """
        stages: dict[str, dict[str, str]] = {}
        out = self("ls-files", "--unmerged", "-z", quiet=True)
        for entry in out.split("\0"):
            if not entry:
                continue
            info, path = entry.split("\t", 1)
            _, sha, stage = info.split()
            stages.setdefault(path, {})[stage] = sha
        if not stages:
            return False
        empty = self("hash-object", "-t", "blob", os.devnull, quiet=True).strip()
        marker = 32
        for path, blobs in stages.items():
            ours, base, theirs = (blobs.get(stage, empty) for stage in "213")
            cmd = ["git", "-c", "merge.conflictStyle=merge", "merge-file", "-p"]
            cmd += [f"--marker-size={marker}", "--object-id"]
            p = subprocess.run(
                [*cmd, ours, base, theirs],
                cwd=self.directory,
                capture_output=True,
                text=True,
                errors="replace",
                env=self.env,
            )
            # merge-file exits with the number of conflicts (at most 127), or
            # with a negative number on error, which the shell sees as 128+.
            # A path that merges cleanly here conflicted some other way, like
            # a rename, and we can't say anything about it.
            if not 0 < p.returncode < 128:
                return False
            in_ours = False
            for line in p.stdout.splitlines():
                if line.startswith("<" * marker):
                    in_ours = True
                elif line.startswith("=" * marker):
                    in_ours = False
                elif in_ours:
                    return False
        return True

    def find_remote(self, url: str) -> str | None:
        for line in self.cmd(["git", "remote", "-v"], quiet=True).splitlines():
            name, urlpart = line.rstrip().split("\t")
            if urlpart == f"{url} (fetch)":
                return name
        return None

    def fetch(self, remote: str):
        if remote in self.fetched:
            return
        self.cmd(["git", "fetch", remote])
        self.fetched.add(remote)

    def is_conflicted(self, commit: Commit) -> bool:
        if len(commit.parents) < 2:
            return False
        current: str = commit.parents[0]
        for i, parent in enumerate(commit.parents[1:], 1):
            tree, conflicts = self.merge_tree(current, parent)
            if conflicts:
                return True
            if i < len(commit.parents) - 1:  # temp commit so git merge-tree can see ancestry
                t = self("commit-tree", tree, "-p", current, "-p", parent, "-m", "tmp", quiet=True)
                current = Sha(t.strip())
            else:
                current = tree
        return not self.cmd_test(["git", "diff", "--quiet", commit.sha, current, "--"])

    def merge_tree(self, a: str, b: str) -> Tuple[Sha, Set[str]]:
        cmd = ["git", "merge-tree", "--name-only", "--no-messages", "-z", a, b]
        p = subprocess.run(cmd, cwd=self.directory, capture_output=True, text=True, env=self.env)
        if p.returncode not in [0, 1]:
            raise GitFailed(f"git failed:\n{p.stderr}", rc=p.returncode)
        tree, *conflicts = p.stdout.rstrip("\x00").split("\x00")
        assert (p.returncode == 0) == (not conflicts)
        return Sha(tree), set(conflicts)

    def checkout_tree(self, tree: Sha) -> None:
        "replace index and working files with the specified tree"
        restore: List[str] = []
        deleted: List[str] = []
        out = self("diff", "--name-status", "--no-renames", "-z", tree, quiet=True)
        fields = iter(out.split("\0"))
        for status in fields:
            if not status:
                continue
            path = next(fields)
            # "A" means added relative to `tree`: it's here, but not in `tree`
            (deleted if status == "A" else restore).append(path)
        self.read_tree(tree)
        # the effect is that of `git checkout -- .`, which is what this was
        Output.log_cmd("git checkout -- .")
        self.checkout_paths(restore)
        for rel in deleted:
            (self.directory / rel).unlink()

    def read_tree(self, tree: Sha) -> None:
        "Replace the index with the specified tree."
        try:
            # A single-tree `-m` is not really a merge: it reads the tree just
            # like a plain read-tree, but keeps the stat info of entries whose
            # content didn't change, so a later `git status` doesn't have to
            # re-hash the whole working tree.  It refuses when a file differs
            # between the index and the working tree, which is the normal state
            # part way through a `git split`.
            self("read-tree", "-m", tree, quiet=True)
            Output.log_cmd(["git", "read-tree", "-m", self.abbrev_if_sha(tree)])
        except GitFailed:
            self("read-tree", tree)

    def checkout_paths(self, paths: List[str]) -> None:
        """
        Restore the given working tree files from the index.  `git checkout --
        .` would be simpler, but it rewrites every file in the index, which is
        slow in a large repository.  Quiet, because a list of paths this long
        is not something anyone wants to read.
        """
        for i in range(0, len(paths), PATHS_PER_CHECKOUT):
            self.cmd(["git", "checkout", "--", *paths[i : i + PATHS_PER_CHECKOUT]], quiet=True)

    def find_duplicates(self, base: str | None, branch: str, onto: str) -> Iterator[DupRecord]:
        "Determine which commits in base..branch are cherry-picked in onto"
        if base is None:
            output = self("cherry", onto, branch, quiet=True)
        else:
            output = self("cherry", onto, branch, base, quiet=True)
        for line in output.strip().splitlines():
            sign, sha = line.split(" ", 1)
            assert sign in "-+"
            yield DupRecord(sign == "+", Sha(sha))

    def is_ancestor(self, ancestor: str, of: str = "HEAD") -> bool:
        "Return True if ancestor is reachable from descendant"
        return self.cmd_test(["git", "merge-base", "--is-ancestor", ancestor, of])

    def all_merge_bases(self, *refs: Sha, none_ok: bool = False) -> List[Sha]:
        cmd = ["git", "merge-base", "--octopus", "--all", *refs]
        proc = subprocess.run(
            cmd, cwd=self.directory, env=self.env, capture_output=True, text=True
        )
        if proc.returncode == 0:
            return [Sha(x) for x in proc.stdout.strip().split()]
        elif proc.returncode == 1 and none_ok:
            return []
        else:
            raise GitFailed(f"git merge-tree failed:\n{proc.stderr}", rc=proc.returncode)

    def merge_base(self, *refs: Sha) -> Sha | None:
        mb = self.all_merge_bases(*refs, none_ok=True)
        if len(mb) == 1:
            return mb[0]
        return None

    def independent(self, *shas: Sha) -> List[Sha]:
        out = self("merge-base", "--independent", *shas, quiet=True)
        return [Sha(x) for x in out.strip().splitlines()]

    @cache
    def abbrev(self, ref: Sha) -> str:
        "Return abbreviated sha for ref"
        return self.cmd(["git", "rev-parse", "--short", ref], quiet=True).strip()

    def abbrev_symbolic(self, ref: str) -> str:
        "Return an abbreviated ref name for ref"
        cmd = ["git", "rev-parse", "--symbolic", "--abbrev-ref", ref]
        if abbrev := self.cmd(cmd, quiet=True).strip():
            return abbrev
        return ref

    @contextmanager
    def temp_index_and_files(self):
        if not self.is_clean():
            Output.print(self("status"))
            raise Exception("repo is not clean")
        try:
            yield
        finally:
            cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=A"]
            new_files = self.cmd(cmd, quiet=True).strip().splitlines()
            self.cmd(["git", "reset", "--hard", "HEAD"])
            for f in new_files:
                path = self.directory / f
                if path.exists():
                    path.unlink()

    def status(self) -> Iterator[StatusEntry]:
        out = self.cmd(["git", "status", "--porcelain", "-z"], quiet=True)
        yield from parse_porcelain_z(out)

    def conflicts(self) -> List[Tuple[str, str]]:
        "Unmerged paths, each with a description of its conflict."
        return [
            (desc, entry.path)
            for entry in self.status()
            if (desc := CONFLICT_DESCRIPTIONS.get(entry.staged + entry.unstaged))
        ]

    def dirty_files(self) -> Iterator[str]:
        for line in self.status():
            if line.staged == "?" and line.unstaged == "?":
                continue
            yield line.path
            if line.orig_path is not None:
                yield line.orig_path

    @contextmanager
    def temp_index(self, tree: Sha | None = None) -> Iterator["Git"]:
        if tree is None:
            tree = Sha(self.cmd(["git", "write-tree"], quiet=True).strip())
        with NamedTemporaryFile(suffix=".git-index") as f:
            env = {**self.env, "GIT_INDEX_FILE": f.name}
            git = Git(self.directory, env=env)
            git.cmd(["git", "read-tree", tree], quiet=True)
            yield git

    @contextmanager
    def temp_env(self, **kw) -> Iterator["Git"]:
        "yield a new git wrapper with a fresh environment that that is safe to mutate."
        yield type(self)(self.directory, env={**self.env, **kw})

    @cache
    def patch_id(self, sha: Sha) -> str:
        "Return the patch-id for a commit, or None if the commit has no diff."
        diff = self("show", "--no-notes", sha, "--", quiet=True)
        proc = subprocess.Popen(
            ["git", "patch-id", "--stable"],
            cwd=self.directory,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        stdout, stderr = proc.communicate(diff)
        if proc.returncode != 0:
            raise GitFailed(f"git patch-id failed:\n{stderr}", rc=proc.returncode)
        patch_id, _ = stdout.strip().split()
        return patch_id

    def apply_patch_to_index(self, commit: Commit, *, reverse: bool = False) -> None:
        "Apply (or reverse-apply) a commit's diff to the index"
        if len(commit.parents) > 1:
            raise Exception(f"commit {commit.summary} is not a patch")
        diff = self("show", *BINARY_SAFE_DIFF, "--no-notes", commit.sha, "--", quiet=True)
        if not diff:
            return
        cmd = ["git", "apply", "--cached"]
        if reverse:
            cmd.append("--reverse")
        proc = subprocess.Popen(
            cmd,
            cwd=self.directory,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _, stderr = proc.communicate(diff)
        if proc.returncode != 0:
            raise GitFailed(f"git apply failed\n{stderr}", rc=proc.returncode)

    def check_apply_patch_to_index(self, commit: Commit, *, reverse: bool = False) -> bool:
        "Check if commit can be applied (or reverted) to the index"
        if len(commit.parents) > 1:
            raise Exception(f"commit {commit.summary} is not a patch")
        diff = self("show", *BINARY_SAFE_DIFF, "--no-notes", commit.sha, "--", quiet=True)
        if not diff:
            return True
        cmd = ["git", "apply", "--cached", "--check"]
        if reverse:
            cmd.append("--reverse")
        proc = subprocess.Popen(
            cmd,
            cwd=self.directory,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _, stderr = proc.communicate(diff)
        if proc.returncode not in [0, 1]:
            raise GitFailed(f"git apply failed\n{stderr}", rc=proc.returncode)
        return proc.returncode == 0

    def check_apply(self, commit: Commit, *, to: Sha, reverse: bool = False) -> bool:
        with self.temp_index(tree=to) as git:
            return git.check_apply_patch_to_index(commit, reverse=reverse)

    def write_tree(self) -> Sha:
        return Sha(self.cmd(["git", "write-tree"], quiet=True).strip())

    def apply_diff_to_index(self, A: Sha, B: Sha, *, reverse: bool = False) -> None:
        "Apply (or reverse-apply) the diff between A and B to the index."
        diff = self("diff", *BINARY_SAFE_DIFF, A, B, "--", quiet=True)
        if not diff:
            return
        cmd = ["git", "apply", "--cached"]
        if reverse:
            cmd.append("--reverse")
        proc = subprocess.Popen(
            cmd,
            cwd=self.directory,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _, stderr = proc.communicate(diff)
        if proc.returncode != 0:
            raise GitFailed(f"git apply failed\n{stderr}", rc=proc.returncode)

    def check_apply_diff_to_index(self, A: Sha, B: Sha, *, reverse: bool = False) -> bool:
        "Check if the diff between A and B can be applied (or reverted) to the index"
        diff = self("diff", *BINARY_SAFE_DIFF, A, B, "--", quiet=True)
        if not diff:
            return True
        cmd = ["git", "apply", "--cached", "--check"]
        if reverse:
            cmd.append("--reverse")
        proc = subprocess.Popen(
            cmd,
            cwd=self.directory,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _, stderr = proc.communicate(diff)
        if proc.returncode not in [0, 1]:
            raise GitFailed(f"git apply failed\n{stderr}", rc=proc.returncode)
        return proc.returncode == 0

    @cache
    def find_local(self, ref: Ref, url: str) -> Ref | None:
        for branch in self.branches():
            if u := self.upstream_branch(branch):
                if ref == u.ref and url == u.url:
                    return "refs/heads/" + branch
        return None
