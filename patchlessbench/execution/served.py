"""The repository an episode serves: its store's objects, read in place, and the episode's branches.

A store holds, per repository, one pack with exactly the objects the served branches reach, and no
refs. The served repository is a fresh bare repository whose only object store is that pack, read as
an alternate (read-only, shared by every episode on a host), and whose refs are the episode's branches.
A Git server hands out any object it holds to a client that names its hash, so nothing else may be
reachable through it: the pack holds nothing the branches do not reach.

An episode cut at a tip reads several object folders instead (its layers), which together hold exactly
the objects its tip reaches.

In the multi-alerts form the agent gets no Git server: each repository is checked out for it in advance
(`checkout_repository`), an ordinary clone whose own packs are copies of the cut's layer packs, with one
branch at the tip, no remote, no alternates and no tag.
"""

import os
import shutil
import subprocess
from pathlib import Path

CONFIG = """\
[core]
\trepositoryformatversion = 0
\tbare = true
[gc]
\tauto = 0
[uploadpack]
\tallowFilter = true
\tallowAnySHA1InWant = true
[http]
\tgetanyfile = false
\tuploadpack = true
\treceivepack = false
"""

# Git reads its configuration only from the repository: no user, global or system files.
GIT_ENV = {
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "HOME": "/nonexistent",
    "LC_ALL": "C",
}


def folder(repo: str) -> str:
    return repo.replace("/", "__")


def serve_repository(objects, served: Path, head: str, branches) -> Path:
    """Create the bare repository `served` reading `objects` (one object folder, or a list of them) in
    place, with `branches` ([ref, object] pairs, branches only) as its refs and HEAD on `head`. Every branch
    must name a commit the objects hold."""
    branches = [tuple(branch) for branch in branches]
    refs = dict(branches)
    if not refs or len(refs) != len(branches):
        raise ValueError("expected distinct branches")
    if not all(ref.startswith("refs/heads/") for ref in refs):
        raise ValueError("only branches are served")
    if head not in refs:
        raise ValueError(f"HEAD names {head}, which is not a served branch")
    folders = [Path(path).resolve() for path in ([objects] if isinstance(objects, (str, Path)) else objects)]
    if not folders or len(set(folders)) != len(folders):
        raise ValueError("expected distinct object folders")
    for path in folders:
        if not (path / "pack").is_dir():
            raise ValueError(f"no packs in {path}")
    if served.exists():
        raise FileExistsError(served)
    for name in ("refs/heads", "refs/tags", "objects/info", "objects/pack"):
        (served / name).mkdir(parents=True)
    (served / "config").write_text(CONFIG)
    (served / "HEAD").write_text(f"ref: {head}\n")
    (served / "objects" / "info" / "alternates").write_text("".join(f"{path}\n" for path in folders))
    kinds = subprocess.run(
        ["git", "--git-dir", str(served), "cat-file", "--batch-check=%(objectname) %(objecttype)"],
        input="".join(f"{oid}\n" for oid in sorted(set(refs.values()))),
        capture_output=True, text=True, check=True, env=GIT_ENV,
    ).stdout.split("\n")
    held = {line.split()[0] for line in kinds if line.endswith(" commit")}
    if missing := sorted(set(refs.values()) - held):
        raise ValueError(f"branches name commits the repository lacks, e.g. {missing[0]}")
    # Refs never become loose files: names that differ only in case would collide on a
    # case-insensitive filesystem.
    (served / "packed-refs").write_text(
        "# pack-refs with: sorted\n" + "".join(f"{oid} {ref}\n" for ref, oid in sorted(refs.items())))
    return served


PACK_FILE = (".pack", ".idx", ".rev")


def checkout_repository(objects, dest: Path, head: str, branches, worktree: bool = True) -> Path:
    """Check a repository out at `dest` for the agent: an ordinary repository with a working tree whose own
    packs are copies of `objects` (the cut's layer folders, which hold exactly what its tip reaches), its one
    branch at the tip, HEAD on it and checked out. It has no remote, no alternates and no tag, so nothing past
    the tip is in it or reachable from it. Raises on any mismatch, so a failed checkout fails the episode.
    Without `worktree` nothing is checked out (served_check proves the repository, not its files)."""
    branches = [tuple(branch) for branch in branches]
    if len(branches) != 1 or branches[0][0] != head or not head.startswith("refs/heads/"):
        raise ValueError("expected one branch, with HEAD on it")
    (ref, tip), = branches
    folders = [Path(path).resolve() for path in ([objects] if isinstance(objects, (str, Path)) else objects)]
    if not folders or not all((path / "pack").is_dir() for path in folders):
        raise ValueError("no packs to check out")
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    git = lambda *args, cwd=dest: subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,  # noqa: E731
                                                 check=True, env=GIT_ENV).stdout
    git("init", "--quiet", f"--initial-branch={ref.removeprefix('refs/heads/')}", str(dest), cwd=dest.parent)
    packs = dest / ".git" / "objects" / "pack"
    for folder in folders:
        for path in sorted((folder / "pack").iterdir()):
            if path.name.startswith("pack-") and path.suffix in PACK_FILE:
                shutil.copyfile(path, packs / path.name)
    git("update-ref", ref, tip)
    if worktree:
        git("reset", "--hard", "--quiet", tip)
    refs = git("for-each-ref", "--format=%(refname) %(objectname)").split("\n")
    if [line for line in refs if line] != [f"{ref} {tip}"] or git("rev-parse", "HEAD").strip() != tip:
        raise ValueError(f"{dest} does not end at {tip} on {ref} alone")
    if git("remote").strip() or (dest / ".git" / "objects" / "info" / "alternates").exists():
        raise ValueError(f"{dest} has a remote or alternates")
    return dest
