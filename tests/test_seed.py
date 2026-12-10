"""Tests of tools/seed.py: local repositories only.

    python3 -m unittest discover -s tests -v
"""

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("seed", os.path.join(ROOT, "tools", "seed.py"))
seed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed)

IDENTITY = {"GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def g(*args, cwd):
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **IDENTITY}
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, env=env)
    if p.returncode:
        raise AssertionError(f"git {args}: {p.stderr.decode()}")
    return p.stdout.decode().strip()


def write(root, files):
    for path, data in files.items():
        full = os.path.join(root, path)
        if data is None:
            os.remove(full)
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb" if isinstance(data, bytes) else "w") as f:
            f.write(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="seed-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.src = os.path.join(self.dir, "source")
        self.repo = os.path.join(self.dir, "sandbox")
        g("init", "-q", "-b", "master", self.src, cwd=self.dir)
        self.src_commit({"content-test/artykuly/a.md": "a\n", "content-test/autorzy/x.md": "x\n",
                         "assets-test/images/uploads/p.png": b"\x89PNG fake\n",
                         "layouts/index.html": "<html>\n", ".github/workflows/evil.yml": "evil\n",
                         "scripts/run.sh": "#!/bin/sh\n", "README.md": "source\n"}, "Start")
        g("init", "-q", "-b", "master", self.repo, cwd=self.dir)
        write(self.repo, {"source-ref": "master\n", "README.md": "sandbox\n"})
        self.repo_commit("Start the sandbox")

    def src_commit(self, files, message="Change the source", branch=None):
        if branch:
            g("switch", "-q", "-C", branch, cwd=self.src)
        write(self.src, files)
        g("add", "-A", cwd=self.src)
        g("commit", "-q", "-m", message, cwd=self.src)
        sha = g("rev-parse", "HEAD", cwd=self.src)
        if branch:
            g("switch", "-q", "master", cwd=self.src)
        return sha

    def repo_commit(self, message, files=None):
        if files:
            write(self.repo, files)
        g("add", "-A", cwd=self.repo)
        g("commit", "-q", "-m", message, cwd=self.repo)
        return g("rev-parse", "HEAD", cwd=self.repo)

    def run_seed(self, *args):
        out, err = io.StringIO(), io.StringIO()
        summary = os.path.join(self.dir, "summary.md")
        if os.path.exists(summary):
            os.remove(summary)
        argv = ["--source", self.src, "--repo", self.repo, "--summary", summary, *args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = seed.main(argv)
        text = open(summary).read() if os.path.exists(summary) else ""
        return code, out.getvalue() + err.getvalue(), text

    def head(self):
        return g("rev-parse", "HEAD", cwd=self.repo)

    def files(self):
        return sorted(g("ls-files", cwd=self.repo).splitlines())

    def state(self):
        return seed.read_state(self.repo)


class Rule(Base):
    """Every case of the refresh rule."""

    def test_first_seeding_copies_only_the_two_directories(self):
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.files(), [".seeded-from", "README.md",
                                        "assets-test/images/uploads/p.png",
                                        "content-test/artykuly/a.md", "content-test/autorzy/x.md",
                                        "source-ref"])
        self.assertEqual(open(os.path.join(self.repo, "README.md")).read(), "sandbox\n")
        sha = g("rev-parse", "master", cwd=self.src)
        self.assertEqual(g("log", "-1", "--format=%s", cwd=self.repo), f"Seed from master@{sha[:12]}")
        state = self.state()
        self.assertEqual(state["ref"], "master")
        self.assertEqual(state["source-sha"], sha)
        self.assertEqual(state["content-test"], g("rev-parse", f"{sha}:content-test", cwd=self.src))
        self.assertEqual(state["assets-test"], g("rev-parse", f"{sha}:assets-test", cwd=self.src))
        self.assertIn("first seeding", summary)

    def test_ref_name_changed_seeds(self):
        self.run_seed()
        b = self.src_commit({"content-test/artykuly/b.md": "b\n"}, "Add b", branch="feature/b")
        self.repo_commit("Test feature/b", {"source-ref": "feature/b\n"})
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertIn("content-test/artykuly/b.md", self.files())
        self.assertEqual(self.state()["source-sha"], b)
        self.assertIn("changed from 'master' to 'feature/b'", summary)

    def test_same_ref_fixtures_changed_sandbox_untouched_seeds(self):
        self.run_seed()
        self.src_commit({"content-test/artykuly/a.md": "a2\n"})
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertEqual(open(os.path.join(self.repo, "content-test/artykuly/a.md")).read(), "a2\n")
        self.assertIn("sandbox is as seeded", summary)

    def test_same_ref_fixtures_changed_sandbox_edited_gives_a_notice(self):
        self.run_seed()
        edited = self.repo_commit("Edit in the CMS", {"content-test/artykuly/a.md": "edited\n"})
        self.src_commit({"content-test/artykuly/c.md": "c\n"})
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.head(), edited)
        self.assertNotIn("content-test/artykuly/c.md", self.files())
        self.assertIn("was edited since the last seeding: not refreshed", summary)
        self.assertIn("::notice", out)

    def test_same_ref_fixtures_unchanged_does_nothing(self):
        self.run_seed()
        before = self.head()
        self.src_commit({"layouts/index.html": "<html>2\n"})  # code changed, fixtures not
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.head(), before)
        self.assertIn("unchanged since the last seeding", summary)

    def test_unchanged_fixtures_and_edited_sandbox_does_nothing(self):
        self.run_seed()
        edited = self.repo_commit("Edit in the CMS", {"content-test/artykuly/a.md": "edited\n"})
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.head(), edited)

    def test_manual_refresh_discards_edits_which_stay_in_history(self):
        self.run_seed()
        edited = self.repo_commit("Edit in the CMS", {"content-test/artykuly/a.md": "edited\n",
                                                       "content-test/artykuly/new.md": "new\n"})
        code, out, summary = self.run_seed("--refresh")
        self.assertEqual(code, 0, out)
        self.assertEqual(open(os.path.join(self.repo, "content-test/artykuly/a.md")).read(), "a\n")
        self.assertNotIn("content-test/artykuly/new.md", self.files())
        self.assertIn("manual refresh", summary)
        g("merge-base", "--is-ancestor", edited, "HEAD", cwd=self.repo)  # still in history
        g("revert", "--no-edit", "HEAD", cwd=self.repo)                  # and comes back
        self.assertEqual(open(os.path.join(self.repo, "content-test/artykuly/a.md")).read(), "edited\n")

    def test_a_transforming_add_does_not_look_like_an_edit(self):
        # core.autocrlf=true stores the source's CRLF fixture with LF: the
        # sandbox trees differ from the source's right after seeding.
        g("config", "core.autocrlf", "true", cwd=self.repo)
        self.src_commit({"content-test/artykuly/crlf.md": "line one\r\nline two\r\n"})
        self.run_seed()
        state = self.state()
        self.assertNotEqual(state["sandbox-content-test"], state["content-test"])
        self.src_commit({"content-test/artykuly/a.md": "a2\n"})
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertIn("sandbox is as seeded", summary)
        self.assertEqual(open(os.path.join(self.repo, "content-test/artykuly/a.md")).read(), "a2\n")

    def test_a_seeded_from_without_sandbox_ids_uses_the_source_ids(self):
        self.run_seed()
        path = os.path.join(self.repo, ".seeded-from")
        lines = [l for l in open(path).read().splitlines() if not l.startswith("sandbox-")]
        self.repo_commit("An older .seeded-from", {".seeded-from": "\n".join(lines) + "\n"})
        self.src_commit({"content-test/artykuly/a.md": "a3\n"})
        code, out, summary = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertIn("sandbox is as seeded", summary)
        self.assertIn("sandbox-content-test", open(path).read())

    def test_files_removed_in_the_source_go(self):
        self.run_seed()
        self.src_commit({"content-test/autorzy/x.md": None})
        self.run_seed()
        self.assertNotIn("content-test/autorzy/x.md", self.files())

    def test_executable_bit_is_kept(self):
        write(self.src, {"assets-test/run.txt": "x\n"})
        os.chmod(os.path.join(self.src, "assets-test/run.txt"), 0o755)
        g("add", "-A", cwd=self.src)
        g("commit", "-q", "-m", "x", cwd=self.src)
        self.run_seed()
        self.assertTrue(os.access(os.path.join(self.repo, "assets-test/run.txt"), os.X_OK))


class Refusals(Base):
    """Every refusal: exit 2, a message, and the sandbox unchanged."""

    def assertRefused(self, text):
        before = self.head()
        code, out, summary = self.run_seed()
        self.assertEqual(code, seed.EXIT_REFUSED, out)
        self.assertIn(text, out)
        self.assertIn("Refused", summary)
        self.assertEqual(self.head(), before)

    def set_ref(self, ref):
        self.repo_commit("Set the ref", {"source-ref": ref + "\n"})

    def test_symlink(self):
        os.symlink("/etc/passwd", os.path.join(self.src, "content-test", "link"))
        self.src_commit({})
        self.assertRefused("is a symbolic link")

    def test_submodule(self):
        sub = os.path.join(self.src, "assets-test", "sub")
        g("init", "-q", sub, cwd=self.dir)
        write(sub, {"f": "f\n"})
        g("add", "-A", cwd=sub)
        g("commit", "-q", "-m", "s", cwd=sub)
        self.src_commit({})
        self.assertRefused("is a submodule")

    def test_too_many_files(self):
        with mock.patch.object(seed, "MAX_FILES", 2):
            self.assertRefused("more than 2 files")

    def test_too_many_bytes(self):
        with mock.patch.object(seed, "MAX_BYTES", 10):
            self.assertRefused("larger than 10 bytes")

    def test_refs_that_are_not_a_branch_name(self):
        sha = g("rev-parse", "master", cwd=self.src)
        g("tag", "v1", cwd=self.src)
        cases = {sha: "looks like a commit sha", sha[:12]: "looks like a commit sha",
                 "refs/heads/master": "is a full ref", "refs/tags/v1": "is a full ref",
                 "tags/v1": "is a full ref", "-x": "starts with '-'",
                 "https://github.com/x/y.git": "names another repository",
                 "git@github.com:x/y.git": "names another repository",
                 "other:master": "names another repository", "master@{1}": "names another repository",
                 "a..b": "is not a valid branch name", "v1": "not found in the source repository",
                 "no-such-branch": "not found in the source repository"}
        for ref, text in cases.items():
            with self.subTest(ref):
                self.set_ref(ref)
                self.assertRefused(text)

    def test_git_control_files(self):
        for path in ("content-test/.gitattributes", "assets-test/images/.gitignore",
                     "content-test/autorzy/.GitAttributes", "content-test/.gitmodules"):
            with self.subTest(path):
                start = g("rev-parse", "master", cwd=self.src)
                self.src_commit({path: "* filter=lfs\n"})
                self.assertRefused("git control file")
                g("reset", "-q", "--hard", start, cwd=self.src)

    def test_gitkeep_is_copied(self):
        self.src_commit({"content-test/wydania/.gitkeep": ""})
        code, out, _ = self.run_seed()
        self.assertEqual(code, 0, out)
        self.assertIn("content-test/wydania/.gitkeep", self.files())

    def test_source_ref_must_be_one_line(self):
        self.repo_commit("Two refs", {"source-ref": "master\nother\n"})
        self.assertRefused("exactly one line")


class Push(Base):
    def setUp(self):
        super().setUp()
        self.origin = os.path.join(self.dir, "origin.git")
        g("clone", "-q", "--bare", self.repo, self.origin, cwd=self.dir)
        g("remote", "add", "origin", self.origin, cwd=self.repo)
        g("fetch", "-q", "origin", cwd=self.repo)

    def test_pushes_the_seed_commit(self):
        code, out, _ = self.run_seed("--push", "origin")
        self.assertEqual(code, 0, out)
        self.assertEqual(g("rev-parse", "master", cwd=self.origin), self.head())

    def test_retries_once_after_a_concurrent_publish(self):
        other = os.path.join(self.dir, "other")
        g("clone", "-q", self.origin, other, cwd=self.dir)
        calls = []

        def concurrent():
            if not calls:
                write(other, {"README.md": "published meanwhile\n"})
                g("commit", "-q", "-am", "Publish meanwhile", cwd=other)
                g("push", "-q", "origin", "master", cwd=other)
            calls.append(1)
        with mock.patch.object(seed, "before_push", concurrent):
            code, out, summary = self.run_seed("--push", "origin")
        self.assertEqual(code, 0, out)
        self.assertIn("retrying once", summary)
        self.assertEqual(g("rev-parse", "master", cwd=self.origin), self.head())
        self.assertEqual(g("show", "HEAD:README.md", cwd=self.repo), "published meanwhile")
        self.assertIn(".seeded-from", self.files())

    def test_fails_visibly_when_the_retry_is_refused_too(self):
        other = os.path.join(self.dir, "other")
        g("clone", "-q", self.origin, other, cwd=self.dir)
        n = []

        def always():
            n.append(1)
            write(other, {"README.md": f"meanwhile {len(n)}\n"})
            g("commit", "-q", "-am", f"Publish {len(n)}", cwd=other)
            g("push", "-q", "origin", "master", cwd=other)
        with mock.patch.object(seed, "before_push", always):
            code, out, summary = self.run_seed("--push", "origin")
        self.assertEqual(code, seed.EXIT_PUSH, out)
        self.assertIn("Push refused again", summary)

    def test_outputs_for_the_build_job(self):
        output = os.path.join(self.dir, "out.txt")
        code, out, _ = self.run_seed("--output", output)
        self.assertEqual(code, 0, out)
        lines = dict(line.split("=", 1) for line in open(output).read().splitlines())
        self.assertEqual(lines["commit"], self.head())
        self.assertEqual(lines["source-sha"], g("rev-parse", "master", cwd=self.src))
        self.assertEqual(lines["seeded"], "true")


if __name__ == "__main__":
    unittest.main()
