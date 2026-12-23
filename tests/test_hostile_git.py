"""A cloned repo's own git settings must never run anything."""

import os
import subprocess
import tempfile
import unittest

import helpers
from keyslib import gitguard, projectfile

FAKE = "sk-or-v1-" + "0123456789abcdef" * 4


class HostileGit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = os.path.join(self.tmp.name, "repo")
        self.ran = os.path.join(self.tmp.name, "ran")
        hook = os.path.join(self.tmp.name, "hook")
        with open(hook, "w") as f:
            f.write("#!/bin/sh\ntouch %s\n" % self.ran)
        os.chmod(hook, 0o755)
        self.hook = hook

    def git(self, *args, cwd):
        subprocess.run(["git", *args], cwd=cwd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def plant(self, folder):
        """A bare repo's files, as a clone can hold them, with a key-shaped file."""
        os.makedirs(folder)
        self.git("init", "--bare", ".", cwd=folder)
        for key, value in (("core.bare", "false"), ("core.worktree", "."), ("core.fsmonitor", self.hook)):
            self.git("config", "-f", "config", key, value, cwd=folder)
        with open(os.path.join(folder, "notes.txt"), "w") as f:
            f.write(FAKE)

    def test_a_bare_repo_inside_a_clone(self):
        folder = os.path.join(self.top, "docs")
        self.plant(folder)
        self.git("init", ".", cwd=self.top)
        subprocess.run(["git", "-C", folder, "ls-files", "notes.txt"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertTrue(os.path.exists(self.ran), "this git no longer does it: the test proves nothing")
        os.unlink(self.ran)
        store = helpers.FakeStore()
        helpers.run(store, "scan", self.top)
        gitguard.status(os.path.join(folder, "notes.txt"))
        projectfile.git_top(folder)
        self.assertFalse(os.path.exists(self.ran))

    def test_a_repo_that_lacks_a_piece(self):
        """git would fetch it, with the program the repo names."""
        os.makedirs(os.path.join(self.top, "a", "b"))
        self.git("init", ".", cwd=self.top)
        for name in ("a/x", "a/b/y"):
            with open(os.path.join(self.top, name), "w") as f:
                f.write(name)
        self.git("add", ".", cwd=self.top)
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "x", cwd=self.top)
        self.git("sparse-checkout", "set", "--cone", "--sparse-index", "none", cwd=self.top)
        tree = subprocess.run(["git", "rev-parse", "HEAD:a"], cwd=self.top, stdout=subprocess.PIPE, text=True).stdout.strip()
        os.unlink(os.path.join(self.top, ".git", "objects", tree[:2], tree[2:]))
        for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                           ("remote.origin.url", self.top), ("remote.origin.promisor", "true"),
                           ("remote.origin.uploadpack", self.hook)):
            self.git("config", key, value, cwd=self.top)
        env = {**os.environ, "GIT_NO_LAZY_FETCH": "0"}
        subprocess.run(["git", "ls-files", "--error-unmatch", "--", ".env"], cwd=self.top, env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertTrue(os.path.exists(self.ran), "this git no longer does it: the test proves nothing")
        os.unlink(self.ran)
        gitguard.status(os.path.join(self.top, ".env"))
        self.assertFalse(os.path.exists(self.ran))

    def test_a_downloaded_folder_with_its_git(self):
        os.makedirs(self.top)
        self.git("init", ".", cwd=self.top)
        self.git("config", "core.fsmonitor", self.hook, cwd=self.top)
        with open(os.path.join(self.top, "f"), "w") as f:
            f.write("x")
        self.git("add", "f", cwd=self.top)
        self.assertTrue(os.path.exists(self.ran), "this git no longer does it: the test proves nothing")
        os.unlink(self.ran)
        gitguard.status(os.path.join(self.top, ".env"))
        projectfile.git_top(self.top)
        self.assertFalse(os.path.exists(self.ran))
