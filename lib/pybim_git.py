# -*- coding: utf-8 -*-
"""Update check and pull with the Git engine built into pyRevit.

Many PCs have no Git program installed, so never call git.exe.
"""
from pyrevit.coreutils import git as libgit


def check(ext_dir):
    """Fetch, then return (commits behind, newest CHANGELOG text or None)."""
    info = libgit.git_fetch(libgit.get_repo(ext_dir))
    behind = libgit.compare_branch_heads(info).BehindBy or 0
    if not behind:
        return 0, None
    notes = info.repo.Head.TrackedBranch.Tip['CHANGELOG.md'].Target.GetContentText()
    return behind, notes


def pull(ext_dir):
    libgit.git_pull(libgit.get_repo(ext_dir))
