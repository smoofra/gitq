#!/usr/bin/env python3


import sys
import argparse
from typing import NoReturn

from . import continuations
from .continuations import Abort, EditBranch
from .git import UserError
from .output import Output
from .git_swap import (
    collect_cherries,
    edit_commit,
    SquashHead,
    SwapFailed,
    swap_to,
    add_message_args,
    given_message,
    squash_from_args,
)

description = """
Combines COMMIT with COMMIT^. Opens an editor to compose the combined
commit message (like git commit --squash), unless --message, --file, or
--no-edit says otherwise.

With --up, combines COMMIT with the commit after it instead.  The commit
being squashed into is the one that survives, so --up keeps the author of
the later of the two commits, where a plain squash keeps the earlier one's.
The earlier message still comes first either way.

With --to TARGET, first swaps COMMIT down or up the stack until it is
next to TARGET, and then squashes COMMIT into TARGET.  TARGET is the
commit that survives, as with --up.  If a swap conflicts, resolve it and
continue with `git squash --continue`.  If you instead stop the swap with
`git swap --stop`, or squash it with `git swap --squash`, COMMIT is left
where it got to, and not squashed into TARGET.

With --fixup/-f, the message of the commit being squashed is discarded and
only the message of the one it is squashed into is kept (like git commit
--fixup).
"""


class Main(continuations.Main):

    tool = "git-squash"
    continue_command = "git squash --continue"

    def __call__(self) -> NoReturn:
        try:
            super().__call__()
        except SwapFailed as e:
            Output.print(e)
            sys.exit(1)

    def main(self):
        parser = argparse.ArgumentParser(
            description=description, formatter_class=argparse.RawDescriptionHelpFormatter
        )
        parser.add_argument("commit", metavar="COMMIT", nargs="?")
        parser.add_argument("--fixup", "-f", action="store_true")
        parser.add_argument(
            "--up",
            action="store_true",
            help="squash COMMIT into the commit after it, rather than the one before",
        )
        parser.add_argument(
            "--to",
            metavar="TARGET",
            help="swap COMMIT until it is next to TARGET, then squash it into TARGET",
        )
        parser.add_argument(
            "--continue",
            "-c",
            action="store_true",
            dest="resume",
            help="resume after conflicts have been resolved",
        )
        parser.add_argument(
            "--abort", action="store_true", help="give up and restore git to original state"
        )
        parser.add_argument("--status", action="store_true", help="print status")
        add_message_args(parser, "--no-edit")
        args = parser.parse_args()

        if args.resume or args.abort or args.status:
            if args.commit or sum((args.resume, args.abort, args.status)) > 1:
                parser.error("--continue, --abort and --status take no other arguments")
            if args.status:
                self.status()
                return
            self.resume(Abort() if args.abort else None)
            return

        if not args.commit:
            parser.error("the following arguments are required: COMMIT")

        if given_message(args) and args.fixup:
            parser.error("--message, --file and --no-edit are not used with --fixup")

        if args.to and args.up:
            parser.error("--to can't be used with --up")

        with self.setup():
            commit = self.git.commit(args.commit)
            if args.to:
                target = self.git.commit(args.to)
                # squashing up into a later TARGET keeps TARGET, like --up does
                up = self.git.is_ancestor(commit.sha, target.sha)
                with EditBranch(message="git-squash"):
                    swap_to(
                        commit,
                        target,
                        git=self.git,
                        edit=True,
                        baselines=[],
                        then=squash_head(args, up=up),
                    )
                return
            if args.up:
                # the same pair of commits as squashing the child down, but
                # the child is the destination, so its identity survives
                above = collect_cherries(commit, git=self.git)
                if not above:
                    raise UserError("commit is already at HEAD")
                commit = self.git.commit(above[0])
            with EditBranch(message="git-squash"):
                with edit_commit(commit, git=self.git):
                    squash_head(args, up=args.up).run()


def squash_head(args, *, up: bool) -> SquashHead:
    squash = squash_from_args(args, up=up)
    return SquashHead(up=up, fixup=args.fixup, message=squash.message, edit=squash.edit)


main = Main()

if __name__ == "__main__":
    main()
