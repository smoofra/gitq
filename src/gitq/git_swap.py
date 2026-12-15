#!/usr/bin/env python3

import sys
from contextlib import contextmanager
from typing import List, Optional, Iterator, TypeVar, NoReturn
import argparse
from dataclasses import dataclass, field

from .continuations import (
    handles,
    Abort,
    checkout_baseline,
    cherry_pick,
    Continuation,
    EditBranch,
    PickCherries,
    Resume,
    Heading,
    Step,
    undefer_message,
)
from . import continuations
from .output import Output
from .git import (
    Git,
    UserError,
    GitFailed,
    MergeFound,
    split_author,
    Commit,
    Sha,
)
from .queue import Queue, DETECT

description = """Swaps COMMIT with COMMIT^ (i.e. moves COMMIT one step earlier in history),
while holding the final content constant.

This tool re-orders commits like git rebase -i, but is easier to use. In
particular, conflicts must often be resolved twice when using rebase, but
not with git-swap.
"""


T = TypeVar("T")


class SwapFailed(Exception):
    "Swap Failed."


class Stop(Resume):
    """
    Raised into a resume stack by `git swap --stop`.  This will abandon the
    most recent swap operation and push everything back onto the branch.
    """

    def __init__(self, *, squashed: bool = False) -> None:
        super().__init__()
        # the swap was replaced by a squash or fixup, rather than abandoned
        self.squashed = squashed


class Squash(Resume):
    """
    Raised into a resume stack by `git swap --squash`.   This will replace
    the most recent swap operation with a squash, and then push everything
    back onto the branch.
    """

    def __init__(self, *, message: str = "", edit: bool = True, up: bool = False) -> None:
        super().__init__()
        self.message = message
        self.edit = edit
        # `up` means the earlier commit is being squashed into the later one.
        # The destination is the commit that survives, so it is the later one
        # whose authorship the result carries.
        self.up = up


class Fixup(Resume):
    """
    Raised into a resume stack by `git swap --fixup`.   This will replace
    the most recent swap operation with a fixup, and then push everything
    back onto the branch.
    """

    def __init__(self, *, up: bool = False) -> None:
        super().__init__()
        self.up = up


def add_message_args(parser: argparse.ArgumentParser, *no_edit_aliases: str) -> None:
    "Add the options that say what the squashed commit message should be."
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--message", "-m", default="", help="commit message for the squash")
    group.add_argument(
        "--file", "-F", default="", help="read the squash commit message from this file"
    )
    group.add_argument(
        *no_edit_aliases,
        "--no-edit-message",
        action="store_true",
        dest="no_edit_message",
        help="keep the combined message instead of editing it",
    )


def given_message(args) -> bool:
    "True if the user said anything about the squashed commit message."
    return bool(args.message or args.file or args.no_edit_message)


def squash_from_args(args, *, up: bool = False) -> Squash:
    message = args.message
    if args.file:
        with open(args.file, "r") as f:
            message = f.read()
    # a message of your own means there is nothing left to edit
    return Squash(message=message, edit=not (message or args.no_edit_message), up=up)


@dataclass
class PickCherryWithReference(Continuation):
    """
    Pick a cherry, resolving conflicts using a reference commit.  When we swap the
    order of two commits, we want the resulting tree to be the same.  This means
    the user should only need to resolve conflicts once, when the now-first commit
    is applied.
    """

    cherry: Sha
    reference: Sha

    @contextmanager
    def impl(self) -> Iterator[None]:
        yield
        self.git.checkout_tree(self.reference)
        self.git("commit", "--allow-empty", "--reuse-message", self.cherry)


@dataclass
class OrSquash(Continuation):
    "Handle the case when the user calls `git swap --squash`, etc.."

    head: Sha
    stop: bool

    @contextmanager
    def impl(self) -> Iterator[None]:
        try:
            with handles(Fixup, Squash):
                yield
        except Fixup as fixup:
            A = self.git.commit(self.head)
            B = self.git.unique_parent(A)
            C = self.git.unique_parent_or_root(B)
            with checkout_baseline(C.sha if C else None, git=self.git):
                self.git.checkout_tree(A.sha)
                # --reuse-message brings the authorship along with the message
                keep = A if fixup.up else B
                self.git.cmd(["git", "commit", "--allow-empty", "--reuse-message", keep.sha])
            if self.stop:
                raise Stop(squashed=True)
        except Squash as squash:
            A = self.git.commit(self.head)
            B = self.git.unique_parent(A)
            C = self.git.unique_parent_or_root(B)
            with checkout_baseline(C.sha if C else None, git=self.git):
                self.git.checkout_tree(A.sha)
                author = split_author((A if squash.up else B).author)
                message = self.git.gitdir / "COMMIT_EDITMSG"
                with open(message, "w") as f:
                    if squash.message:
                        f.write(squash.message)
                    else:
                        f.write(undefer_message(B.message))
                        f.write("\n\n")
                        f.write(undefer_message(A.message))
                cmd = ["git", "commit", "--allow-empty", "-F", message]
                if squash.edit:
                    cmd.append("--edit")
                with self.git.temp_env(
                    GIT_AUTHOR_NAME=author.name,
                    GIT_AUTHOR_EMAIL=author.email,
                    GIT_AUTHOR_DATE=author.date,
                ) as git:
                    git.cmd(cmd, interactive=squash.edit)
            if self.stop:
                raise Stop(squashed=True)


@dataclass
class SquashHead(Step):
    "Squash HEAD into HEAD^, or with `up`, HEAD^ into HEAD."

    up: bool = False
    fixup: bool = False
    message: str = ""
    edit: bool = True

    def run(self) -> None:
        with OrSquash(head=self.git.sha("HEAD"), stop=False):
            if self.fixup:
                raise Fixup(up=self.up)
            raise Squash(message=self.message, edit=self.edit, up=self.up)


@dataclass
class SwapCheckpoint(Continuation):
    "Restore git state if swap failed."

    head: Sha

    @contextmanager
    def impl(self) -> Iterator[None]:
        try:
            yield
        except (Exception, Resume):
            Output.print("# reset back to before attempted swap")
            self.git.force_checkout(self.head)
            raise


@dataclass
class KeepGoing(Continuation):
    """
    After ...AB has been swapped to ...BA, keep trying to push B down further.

    With `to`, stop once B is just above that commit, and fail rather than
    stop short of it.  Then run `then`, with B checked out.
    """

    baselines: List[Sha]
    cherries: List[Sha] = field(default_factory=list)
    edit: bool = field(default=False)
    to: Sha | None = field(default=None)
    then: Step | None = field(default=None)

    @contextmanager
    def impl(self) -> Iterator[None]:
        with handles(Stop):
            try:
                yield  # swap
                while True:
                    A = self.git.commit("HEAD")
                    B = self.git.unique_parent(A)
                    self.cherries = [A.sha] + self.cherries
                    self.git.checkout(B.sha)
                    if self.to is not None and B.parents == [self.to]:
                        break
                    swap_or_squash(
                        edit=self.edit, git=self.git, baselines=self.baselines, stop=True
                    )
            except SwapFailed:
                if self.to is not None:
                    raise
            except MergeFound:
                pass
            except Stop as stop:
                if self.then:
                    report_stopped_short(stop, to=self.to, git=self.git)
            else:
                if self.then:
                    self.then.run()
        for cherry in self.cherries:
            cherry_pick(self.git.commit(cherry), git=self.git)


@dataclass
class KeepGoingUp(Continuation):
    """
    Pick the cherries one at a time, swapping each one down past the commit
    being moved up.

    With `to`, stop when that is the next cherry, and fail rather than stop
    short of it.  Then pick it, and run `then`.
    """

    cherries: List[Sha]
    edit: bool = field(default=False)
    to: Sha | None = field(default=None)
    then: Step | None = field(default=None)

    @contextmanager
    def impl(self) -> Iterator:
        with handles(Stop):
            try:
                yield  # check out base commit
                while self.cherries and self.cherries[0] != self.to:
                    cherry, *self.cherries = self.cherries
                    self.git.cmd(["git", "cherry-pick", "--quiet", "--allow-empty", cherry])
                    swap_or_squash(git=self.git, edit=self.edit, baselines=[], stop=True)
            except SwapFailed:
                if self.to is not None:
                    raise
            except Stop as stop:
                if self.then:
                    report_stopped_short(stop, to=self.to, git=self.git)
            else:
                if self.then:
                    cherry, *self.cherries = self.cherries
                    self.git.cmd(["git", "cherry-pick", "--quiet", "--allow-empty", cherry])
                    self.then.run()
        for cherry in self.cherries:
            self.git.cmd(["git", "cherry-pick", "--quiet", "--allow-empty", cherry])


def report_stopped_short(stop: Stop, *, to: Sha | None, git: Git) -> None:
    "Say that the user stopped a `--to` swap early, so what was to follow it was not done."
    assert to is not None
    target = git.commit(to).summary
    if stop.squashed:
        Output.print("Squashed into the commit it was being swapped past, so it never reached")
    else:
        Output.print("Stopped before reaching")
    Output.print(f"\t{target}")
    Output.print("and was not squashed into it.")


def collect_cherries(
    commit: Optional[Commit], *, git: Git, head: Optional[Commit] = None
) -> List[Sha]:
    "The commits above `commit`, up to and including `head` (HEAD by default), oldest first."
    if not commit:
        return list()
    cherries: List[Sha] = list()
    head = head or git.commit("HEAD")
    while True:
        if head.sha == commit.sha:
            return list(reversed(cherries))
        cherries.append(head.sha)
        try:
            head = git.unique_parent(head)
        except MergeFound as e:
            raise UserError(f"Error: {e}") from e


@contextmanager
def edit_commit(commit: Optional[Commit], *, git: Git, edit: bool = False):
    "Move HEAD to the specified commit, yield, then cherry-pick everything above it."
    if not commit:
        yield
        return
    cherries = collect_cherries(commit, git=git)
    git.checkout(commit.sha)
    with PickCherries(cherries=cherries, edit=edit):
        yield


def swap(*, git: Git, edit: bool = False, baselines: List[Sha]) -> None:
    "Swap HEAD with HEAD^."
    one = git.commit("HEAD")
    try:
        two = git.unique_parent(one)
        three = git.unique_parent_or_root(two)
    except MergeFound as e:
        raise SwapFailed(f"Swap failed: {e}") from e
    if two.sha in baselines:
        raise SwapFailed("hit baseline")

    heading = f"Attempting to swap:\n\t{one.summary}\n\t{two.summary}"
    with Heading(heading, quiet=True):
        with SwapCheckpoint(head=one.sha):
            with checkout_baseline(three.sha if three else None, git=git):
                with PickCherryWithReference(cherry=two.sha, reference=one.sha):
                    try:
                        cherry_pick(one, edit=edit, git=git)
                    except GitFailed as e:
                        raise SwapFailed(f"Swap failed: {e}") from e


def swap_or_squash(*, edit: bool = False, git: Git, baselines: List[Sha], stop: bool) -> None:
    "Swap HEAD or HEAD^, or squash them together if the user resumes with `--squash`."
    head = git.commit("HEAD")
    with OrSquash(head=head.sha, stop=stop):
        swap(edit=edit, git=git, baselines=baselines)


def swap_to(
    commit: Commit,
    target: Commit,
    *,
    git: Git,
    edit: bool,
    baselines: List[Sha],
    then: Step | None = None,
) -> None:
    """
    Swap `commit` down (or up) the stack until it is just above (or below)
    `target`.  Then run `then`, with the two of them as HEAD and HEAD^.
    """
    if commit.sha == target.sha:
        raise UserError("Error: a commit can't be swapped to itself")
    if git.is_ancestor(target.sha, commit.sha):
        between = collect_cherries(target, git=git, head=commit)[:-1]
        for sha in between:
            if sha in baselines:
                raise UserError(f"Error: can't swap past the baseline {git.commit(sha).summary}")
        if not between and not then:
            raise UserError("Error: the commits are already adjacent")
        with edit_commit(commit, git=git):
            if not between:
                assert then
                then.run()
                return
            with KeepGoing(edit=edit, baselines=baselines, to=target.sha, then=then):
                swap_or_squash(edit=edit, git=git, baselines=baselines, stop=True)
    elif git.is_ancestor(commit.sha, target.sha):
        cherries = collect_cherries(commit, git=git)
        if target.sha not in cherries:
            raise UserError(f"Error: {target.summary} is not on the current branch")
        if cherries[0] == target.sha and not then:
            raise UserError("Error: the commits are already adjacent")
        with KeepGoingUp(edit=edit, cherries=cherries, to=target.sha, then=then):
            git.checkout(commit.sha)
    else:
        raise UserError(f"Error: {commit.summary} and {target.summary} are not in one line")


class Main(continuations.Main):

    tool = "git-swap"
    continue_command = "git swap --continue"

    def __call__(self) -> NoReturn:
        try:
            super().__call__()
            sys.exit(1)
        except SwapFailed as e:
            Output.print(e)
            sys.exit(1)

    def main(self) -> None:

        parser = argparse.ArgumentParser(
            description=description, formatter_class=argparse.RawDescriptionHelpFormatter
        )
        parser.add_argument(
            "--keep-going",
            "-k",
            action="store_true",
            help="push COMMIT as far down (or up) the stack as it will go",
        )
        parser.add_argument(
            "--continue",
            "-c",
            action="store_true",
            dest="resume",
            help="resume after conflicts have been resolved",
        )
        parser.add_argument(
            "--up", action="store_true", help="swap the given commit with the one above it"
        )
        parser.add_argument(
            "--to",
            metavar="TARGET",
            help="swap COMMIT down or up the stack until it is next to TARGET",
        )
        parser.add_argument(
            "--abort", action="store_true", help="give up and restore git to original state"
        )
        parser.add_argument(
            "--stop", action="store_true", help="abandon the latest swap operation, and continue"
        )
        parser.add_argument(
            "--squash", action="store_true", help="squash instead of completing this swap"
        )
        add_message_args(parser)
        parser.add_argument(
            "--fixup", action="store_true", help="fixup instead of completing this swap"
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="allow swap past the upstream, ie HEAD@{u}",
        )
        parser.add_argument(
            "--edit",
            "-e",
            default=True,
            action="store_true",
            help="if conflicts arise, suspend so the user can resolve them",
        )
        parser.add_argument("--no-edit", action="store_false", dest="edit")

        parser.add_argument("--status", action="store_true", help="print status")
        parser.add_argument(
            "commit",
            nargs="?",
            metavar="COMMIT",
            help="swap COMMIT with COMMIT^. defaults to HEAD",
        )
        args = parser.parse_args()

        mode_args = (args.resume, args.abort, args.stop, args.squash, args.fixup, args.status)
        if sum(bool(x) for x in mode_args) > 1:
            parser.error("use only one of --continue, --abort, --stop, --status, or --squash")

        if args.to and (args.up or args.keep_going):
            parser.error("--to can't be used with --up or --keep-going")

        if given_message(args) and not args.squash:
            parser.error("--message, --file and --no-edit-message are only for --squash")

        if args.status:
            self.status()
            return

        if args.resume or args.abort or args.stop or args.squash or args.fixup:
            resume: BaseException | None = None
            if args.abort:
                resume = Abort()
            elif args.stop:
                resume = Stop()
            elif args.squash:
                resume = squash_from_args(args)
            elif args.fixup:
                resume = Fixup()
            self.resume(resume)
            return

        with self.setup():
            # Look for the baselines before EditBranch detaches HEAD.  A bare
            # queue is found through its branch, and so is the upstream.
            upstream = self.git.upstream_sha("HEAD")
            if Queue.is_queue(self.git):
                baselines = list(Queue(self.git, bare=DETECT).baselines_for_swap())
            elif upstream and not args.force:
                baselines = [upstream]
            else:
                baselines = []
            with EditBranch(message="git-swap"):
                if args.up:
                    self.swap_up(args)
                else:
                    if args.to:
                        commit = self.git.commit(args.commit or "HEAD")
                        target = self.git.commit(args.to)
                        swap_to(commit, target, git=self.git, edit=args.edit, baselines=baselines)
                    else:
                        self.swap_down(args, baselines)

    def swap_down(self, args, baselines: List[Sha]) -> None:
        commit = self.git.commit(args.commit) if args.commit else None
        with edit_commit(commit, git=self.git):
            if args.keep_going:
                with KeepGoing(edit=args.edit, baselines=baselines):
                    swap_or_squash(edit=args.edit, git=self.git, baselines=baselines, stop=True)
            else:
                swap_or_squash(edit=args.edit, git=self.git, baselines=baselines, stop=False)

    def swap_up(self, args) -> None:
        if not args.commit:
            raise UserError("specify a commit")
        commit = self.git.commit(args.commit)
        cherries = collect_cherries(commit, git=self.git)
        if not cherries:
            raise UserError("commit is already at HEAD")
        if args.keep_going:
            with KeepGoingUp(edit=args.edit, cherries=cherries):
                self.git.checkout(commit.sha)
        else:
            with edit_commit(self.git.commit(cherries[0]), git=self.git):
                swap_or_squash(edit=args.edit, git=self.git, baselines=[], stop=False)


main = Main()

if __name__ == "__main__":
    main()
