#!/usr/bin/env python3
"""Seed the test site's sandbox from a branch of the source repository.

    python3 tools/seed.py [--refresh] [--push origin] [--summary FILE] [--output FILE]

The test repository holds a copy of the source's content-test/ and
assets-test/ (where the test CMS writes), the branch name to test in
`source-ref`, and in `.seeded-from` what the last seeding copied. This
script decides whether to copy again, copies with git (never by running
anything from the source), and commits "Seed from <ref>@<sha>".

Guarantee (for the workflow and its reviewer): code from the source branch
never runs here - the source is only fetched into a temporary bare
repository and read with `git ls-tree` / `git cat-file`; and nothing
outside content-test/ and assets-test/ is ever written into the test
repository (only `.seeded-from`, written by this script).

When to seed (`.seeded-from` has the ref, the source sha and the tree ids
of the two directories at the last seeding):
- no `.seeded-from` yet, or `source-ref` names another branch: seed;
- --refresh (the manual "refresh" run): seed, discarding sandbox edits
  (they stay in the history; `git revert` brings them back);
- same branch, the source's two directories changed, and the sandbox is
  as seeded (its trees equal the recorded ones): seed;
- same branch, the source's directories changed, the sandbox edited: no
  seed, a notice in the run summary;
- same branch, the source's directories unchanged: nothing.

Refusals (exit 2, with a message): `source-ref` not exactly one branch
name of the source repository (not a sha, a tag, a full ref or another
repository); a symbolic link or submodule in the two directories; a path
component starting with `.git` (any case: .gitattributes, .gitignore, .git),
except `.gitkeep` (a convention git gives no meaning; the real fixtures
have content-test/wydania/.gitkeep);
more than MAX_FILES files or MAX_BYTES bytes.

`.seeded-from` keeps two sets of tree ids: the source's (to tell whether
the fixtures changed) and the sandbox's right after seeding (to tell whether
the sandbox was edited). They differ when git transforms content on add
(core.autocrlf, attributes). A file from before this split has only the
source's ids; they then stand in for the sandbox's too.

Exit codes: 0 done (seeded, nothing to do, or a notice); 2 refused;
3 the push failed twice (after one retry on a fresh state); 7 internal error.
Outputs (--output, GitHub's "key=value" lines): commit, source-sha, seeded.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

# The one source repository; source-ref may name only one of its branches.
SOURCE = "https://github.com/magazynflary/prod.git"
DIRS = ("content-test", "assets-test")
REF_FILE = "source-ref"
STATE_FILE = ".seeded-from"
MAX_FILES = 5000
MAX_BYTES = 100 * 1024 * 1024
FILE_MODES = ("100644", "100755")
IDENTITY = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")

EXIT_OK, EXIT_REFUSED, EXIT_PUSH, EXIT_INTERNAL = 0, 2, 3, 7


class Refusal(Exception):
    pass


def git(*args: str, cwd: str, input: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
    """git without the caller's GIT_* variables and without hooks."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd,
                          input=input, capture_output=True, env=env)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.decode(errors='replace').strip()}")
    return proc


def out(*args: str, cwd: str) -> str:
    return git(*args, cwd=cwd).stdout.decode().strip()


# --- the branch to test --------------------------------------------------------

def read_ref(repo: str) -> str:
    try:
        with open(os.path.join(repo, REF_FILE), encoding="utf-8") as f:
            lines = [line.strip() for line in f.read().splitlines() if line.strip()]
    except FileNotFoundError:
        raise Refusal(f"{REF_FILE} is missing: it holds the branch of the source repository to test")
    if len(lines) != 1:
        raise Refusal(f"{REF_FILE} must hold exactly one line, a branch name; it has {len(lines)}")
    ref = lines[0]
    check_ref(ref, repo)
    return ref


def check_ref(ref: str, cwd: str) -> None:
    why = None
    if ref.startswith("-"):
        why = "starts with '-'"
    elif re.fullmatch(r"[0-9a-fA-F]{7,64}", ref):
        why = "looks like a commit sha - give a branch name"
    elif ref.startswith("refs/") or ref.startswith("tags/"):
        why = "is a full ref - give a branch name (without refs/heads/)"
    elif ":" in ref or "\\" in ref or "@" in ref:
        why = "names another repository or uses ref syntax - give a branch name of the source repository"
    elif git("check-ref-format", f"refs/heads/{ref}", cwd=cwd, check=False).returncode != 0:
        why = "is not a valid branch name"
    if why:
        raise Refusal(f"{REF_FILE}: {ref!r} {why}")


# --- the source --------------------------------------------------------------

def fetch_source(source: str, ref: str, tmp: str) -> str:
    git("init", "-q", "--bare", "--template=", tmp, cwd=tmp)
    res = git("fetch", "-q", "--no-tags", "--depth=1", source, f"+refs/heads/{ref}:refs/seed/source",
              cwd=tmp, check=False)
    if res.returncode != 0:
        raise Refusal(f"{REF_FILE}: branch {ref!r} not found in the source repository "
                      f"({res.stderr.decode(errors='replace').strip()})")
    return out("rev-parse", "refs/seed/source^{commit}", cwd=tmp)


def source_entries(tmp: str, sha: str) -> list[tuple[str, str, str, int]]:
    """(mode, object, path, size) of every file under the two directories; refusals."""
    raw = git("ls-tree", "-r", "-z", "-l", "--full-tree", sha, "--", *DIRS, cwd=tmp).stdout.decode()
    entries, total = [], 0
    for item in filter(None, raw.split("\0")):
        meta, path = item.split("\t", 1)
        mode, kind, obj, size = meta.split()
        if not path.startswith(tuple(d + "/" for d in DIRS)) or ".." in path.split("/"):
            raise Refusal(f"{path}: outside {', '.join(DIRS)}")  # cannot happen with the pathspec
        if any(part.lower().startswith(".git") and part.lower() != ".gitkeep"
               for part in path.split("/")):
            raise Refusal(f"{path} in the source is a git control file (.git*); it is not copied, "
                          "because git in the seed job would act on it")
        if mode not in FILE_MODES:
            what = {"120000": "a symbolic link", "160000": "a submodule"}.get(mode, f"mode {mode}")
            raise Refusal(f"{path} in the source is {what}; only regular files are copied")
        entries.append((mode, obj, path, int(size)))
        total += int(size)
        if len(entries) > MAX_FILES:
            raise Refusal(f"the source has more than {MAX_FILES} files in {', '.join(DIRS)}")
        if total > MAX_BYTES:
            raise Refusal(f"the source's {', '.join(DIRS)} are larger than {MAX_BYTES} bytes")
    return entries


def trees(cwd: str, commit: str) -> dict[str, str]:
    result = {}
    for d in DIRS:
        res = git("rev-parse", "-q", "--verify", f"{commit}:{d}", cwd=cwd, check=False)
        result[d] = res.stdout.decode().strip() if res.returncode == 0 else ""
    return result


# --- the sandbox -------------------------------------------------------------

def read_state(repo: str) -> dict[str, str] | None:
    path = os.path.join(repo, STATE_FILE)
    if not os.path.exists(path):
        return None
    state = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            key, sep, value = line.partition(":")
            if sep:
                state[key.strip()] = value.strip()
    return state


def decide(state, ref, source_trees, repo_trees, refresh) -> tuple[str, str]:
    """("seed" | "nothing" | "notice", reason)."""
    if state is None:
        return "seed", "first seeding"
    if refresh:
        return "seed", "manual refresh (sandbox edits are discarded; they stay in the history)"
    if state.get("ref") != ref:
        return "seed", f"{REF_FILE} changed from {state.get('ref')!r} to {ref!r}"
    recorded = {d: state.get(d, "") for d in DIRS}
    seeded = {d: state.get(f"sandbox-{d}", recorded[d]) for d in DIRS}  # older files: source ids
    if source_trees == recorded:
        return "nothing", f"the test content of {ref} is unchanged since the last seeding"
    if repo_trees == seeded:
        return "seed", f"the test content of {ref} changed and the sandbox is as seeded"
    return "notice", (f"the test content of {ref} changed, but the sandbox was edited since the "
                      f"last seeding: not refreshed. Run the workflow with \"refresh\" to take the "
                      f"source's content (the edits stay in the history; git revert brings them back).")


def seed(repo: str, tmp: str, ref: str, sha: str, entries, source_trees) -> bool:
    """Replace the two directories with the source's; True if a commit was made."""
    git("rm", "-r", "-q", "--ignore-unmatch", "--", *DIRS, cwd=repo)
    for d in DIRS:
        shutil.rmtree(os.path.join(repo, d), ignore_errors=True)
    if entries:
        batch = git("cat-file", "--batch", cwd=tmp,
                    input="".join(obj + "\n" for _, obj, _, _ in entries).encode()).stdout
        pos = 0
        for mode, obj, path, _ in entries:
            header_end = batch.index(b"\n", pos)
            size = int(batch[pos:header_end].split()[2])
            data = batch[header_end + 1:header_end + 1 + size]
            pos = header_end + 1 + size + 1
            full = os.path.join(repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(data)
            os.chmod(full, 0o755 if mode == "100755" else 0o644)
    git("add", "-A", "--", *DIRS, cwd=repo)
    # The sandbox's trees as git stored them (they may differ from the source's).
    index_tree = out("write-tree", cwd=repo)
    sandbox_trees = trees(repo, index_tree)
    with open(os.path.join(repo, STATE_FILE), "w", encoding="utf-8") as f:
        f.write(f"ref: {ref}\nsource-sha: {sha}\n"
                + "".join(f"{d}: {source_trees[d]}\n" for d in DIRS)
                + "".join(f"sandbox-{d}: {sandbox_trees[d]}\n" for d in DIRS))
    git("add", "--", STATE_FILE, cwd=repo)
    if git("diff", "--cached", "--quiet", cwd=repo, check=False).returncode == 0:
        return False
    git("-c", f"user.name={IDENTITY[0]}", "-c", f"user.email={IDENTITY[1]}",
        "commit", "-q", "-m", f"Seed from {ref}@{sha[:12]}", cwd=repo)
    return True


def before_push() -> None:
    """Test seam: a test pushes a concurrent commit here."""


def run(args) -> tuple[int, dict[str, str], list[str]]:
    repo = os.path.abspath(args.repo)
    notes: list[str] = []
    attempts = 2 if args.push else 1
    for attempt in range(attempts):
        ref = read_ref(repo)
        tmp = tempfile.mkdtemp(prefix="seed-")
        try:
            sha = fetch_source(args.source, ref, tmp)
            entries = source_entries(tmp, sha)
            source_trees = trees(tmp, sha)
            repo_trees = trees(repo, "HEAD")
            action, reason = decide(read_state(repo), ref, source_trees, repo_trees, args.refresh)
            notes.append(f"{ref} @ {sha[:12]}: {reason}")
            if action == "notice":
                print(f"::notice title=Sandbox not refreshed::{reason}")
            seeded = action == "seed" and seed(repo, tmp, ref, sha, entries, source_trees)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if seeded:
            notes.append(f"Seeded: {len(entries)} files from {ref}@{sha[:12]}.")
        if seeded and args.push:
            before_push()
            res = git("push", "-q", args.push, f"HEAD:refs/heads/{args.branch}", cwd=repo, check=False)
            if res.returncode != 0:
                if attempt + 1 < attempts:
                    notes.append("Push refused (the sandbox moved meanwhile?): retrying once on a fresh state.")
                    git("fetch", "-q", args.push, args.branch, cwd=repo)
                    git("reset", "-q", "--hard", "FETCH_HEAD", cwd=repo)
                    continue
                notes.append(f"Push refused again: {res.stderr.decode(errors='replace').strip()}")
                return EXIT_PUSH, {}, notes
        outputs = {"commit": out("rev-parse", "HEAD", cwd=repo), "source-sha": sha,
                   "seeded": "true" if seeded else "false"}
        return EXIT_OK, outputs, notes
    raise RuntimeError("unreachable")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--source", default=SOURCE, help=argparse.SUPPRESS)  # tests: a local path
    p.add_argument("--repo", default=".", help="the test repository (default: .)")
    p.add_argument("--refresh", action="store_true", help="seed even if the sandbox was edited")
    p.add_argument("--push", metavar="REMOTE", help="push the seed commit to REMOTE")
    p.add_argument("--branch", default="master", help="the branch to push (default: master)")
    p.add_argument("--summary", help="append the notes to this file (GITHUB_STEP_SUMMARY)")
    p.add_argument("--output", help="append key=value outputs to this file (GITHUB_OUTPUT)")
    args = p.parse_args(argv)
    try:
        code, outputs, notes = run(args)
    except Refusal as r:
        code, outputs, notes = EXIT_REFUSED, {}, [f"Refused: {r}"]
    except Exception as e:
        code, outputs, notes = EXIT_INTERNAL, {}, [f"Internal error: {type(e).__name__}: {e}"]
    for line in notes:
        print(line, file=sys.stderr if code else sys.stdout)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as f:
            f.write("".join(f"- {line}\n" for line in notes))
    if args.output and outputs:
        with open(args.output, "a", encoding="utf-8") as f:
            f.write("".join(f"{k}={v}\n" for k, v in outputs.items()))
    return code


if __name__ == "__main__":
    sys.exit(main())
