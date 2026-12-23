"""Exercise the two synchronization paths with disposable Git repositories."""

import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from tools.gitlab import sync, test_pipeline
from tools.release_tag import git


class SyncTests(unittest.TestCase):
    """No test contacts a real GitLab or GitHub repository."""

    def setUp(self):
        """Prepare two independent remotes with one common commit."""
        self.enterContext(patch.dict(os.environ, {"GIT_CONFIG_COUNT": "0"}))
        root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = root / "work"
        self.target = str(root / "target.git")
        git(root, "init", "--bare", self.target)
        git(root, "init", "--bare", "source.git")
        git(root, "init", "-b", "master", "work")
        git(self.repo, "remote", "add", "origin", str(root / "source.git"))
        git(self.repo, "config", "user.name", "Delivery Test")
        git(self.repo, "config", "user.email", "delivery@example.invalid")
        self.base = self.commit("base")
        git(self.repo, "push", self.target, "master")
        self.tip = self.commit("accepted")
        git(self.repo, "push", "origin", "master")

    def commit(self, message):
        """Create a commit even when no product files exist."""
        git(self.repo, "commit", "--allow-empty", "-m", message)
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def test_pipeline_scope(self):
        """Check push, first push and MR selection with real Git trees."""
        # Start with an extension-only branch, then add a document in a second push.
        env = dict(CI_PIPELINE_SOURCE="push", CI_COMMIT_BRANCH="topic",
                   CI_COMMIT_BEFORE_SHA="0" * 40, CI_COMMIT_SHA=self.tip)
        extension = self.repo / "extensions" / "example.yaml"
        extension.parent.mkdir()
        extension.write_text("example")
        git(self.repo, "add", ".")
        first = self.commit("extension")
        env["CI_COMMIT_SHA"] = first
        small = yaml.safe_load(test_pipeline.generate(self.repo, env))
        self.assertEqual(small["variables"]["BASE_SHA"], self.tip)
        self.assertEqual(small["workflow"]["rules"], [{"if": '$CI_PIPELINE_SOURCE == "parent_pipeline"'}])
        self.assertEqual(set(small) - {"variables", "workflow", ".python-tests"},
                         {"blueprints", "blueprint-coverage", "dashboard", "catalog"})
        env["CI_COMMIT_BEFORE_SHA"] = self.tip
        self.assertEqual(yaml.safe_load(test_pipeline.generate(self.repo, env)), small)

        doc = self.repo / "README.md"
        doc.write_text("document")
        git(self.repo, "add", ".")
        second = self.commit("docs")
        env.update(CI_COMMIT_BEFORE_SHA=first, CI_COMMIT_SHA=second)
        full = yaml.safe_load(test_pipeline.generate(self.repo, env))
        self.assertEqual(full["workflow"], small["workflow"])
        self.assertEqual(set(full) - set(small), {"hub-python", "frontend", "release-safeguards"})

        # Moving a file into extensions also removes its original path.
        doc.rename(extension.parent / "README.md")
        git(self.repo, "add", "-A")
        third = self.commit("move")
        env.update(CI_COMMIT_BEFORE_SHA=second, CI_COMMIT_SHA=third)
        self.assertEqual(set(yaml.safe_load(test_pipeline.generate(self.repo, env))), set(full))
        # MR parents must generate the same runnable child configuration for each scope.
        env.update(CI_PIPELINE_SOURCE="merge_request_event", CI_MERGE_REQUEST_DIFF_BASE_SHA=self.tip,
                   CI_COMMIT_BEFORE_SHA="0" * 40, CI_COMMIT_SHA=first)
        self.assertEqual(yaml.safe_load(test_pipeline.generate(self.repo, env)), small)
        env.update(CI_MERGE_REQUEST_DIFF_BASE_SHA=first, CI_COMMIT_SHA=second)
        self.assertEqual(yaml.safe_load(test_pipeline.generate(self.repo, env)), full)
        for base in (self.tip, second, ""):
            # Mixed, empty and unavailable diffs must all keep the full suite.
            env["CI_MERGE_REQUEST_DIFF_BASE_SHA"] = base
            self.assertEqual(set(yaml.safe_load(test_pipeline.generate(self.repo, env))), set(full))

    def test_fast_forward_and_repeat(self):
        """Preserve other branches and suppress automatic tag following."""
        git(self.repo, "push", self.target, f"{self.base}:refs/heads/other")
        git(self.repo, "tag", "-a", "v1.0.0", "-m", "release")
        git(self.repo, "config", "push.followTags", "true")
        for _ in range(2):
            sync.synchronize(self.repo, self.target, self.tip)
        self.assertEqual(git(self.repo, "ls-remote", "--refs", self.target).stdout.strip(),
                         self.tip + "\trefs/heads/master\n" + self.base + "\trefs/heads/other")

    def test_stale_source_and_ahead_or_divergent_target(self):
        """A newer tip on either side must not be overwritten."""
        newer = self.commit("newer")
        git(self.repo, "push", "origin", "master")
        with self.assertRaisesRegex(ValueError, "GitLab ref"):
            sync.synchronize(self.repo, self.target, self.tip)
        git(self.repo, "checkout", "--detach", self.base)
        divergent = self.commit("other history")
        for oid in (newer, divergent):
            # Make the separate destination point at each incompatible history.
            git(self.repo, "push", self.target, f"{oid}:refs/heads/other")
            git(self.target, "update-ref", "refs/heads/master", oid)
            git(self.target, "update-ref", "-d", "refs/heads/other")
            with self.assertRaisesRegex(ValueError, "ahead"):
                sync.synchronize(self.repo, self.target, self.tip)
            self.assertEqual(sync.remote_oid(self.repo, self.target, "refs/heads/master"), oid)

    def test_rejected_push_and_post_push_mismatch(self):
        """Check that a failed push or a changed remote cannot report success."""
        # Simulate server rejection, then race a second push against verification.
        real_git = sync.git
        def push_race(repo, *args, **kwargs):
            """Change the destination after Git acknowledges the push."""
            if "push" in args:
                if reject:
                    raise subprocess.CalledProcessError(1, ["git", "push"])
                result = real_git(repo, *args, **kwargs)
                git(self.target, "update-ref", "refs/heads/master", self.base)
                return result
            return real_git(repo, *args, **kwargs)

        with patch.object(sync, "git", side_effect=push_race):
            for reject in (True, False):
                with self.assertRaises(subprocess.CalledProcessError if reject else ValueError):
                    sync.synchronize(self.repo, self.target, self.tip)

    def test_tags_copy_raw_object_only(self):
        """Allow a tag behind master and do not consult version files or acceptance."""
        for name, options in (("v1.2.3", []), ("v0.1.0", ["-a", "-m", "signed content"])):
            git(self.repo, "tag", *options, name, self.base)
            ref = "refs/tags/" + name
            git(self.repo, "push", "origin", ref)
            oid = git(self.repo, "rev-parse", ref).stdout.strip()
            git(self.repo, "tag", "-d", name)
            for _ in range(2):
                sync.synchronize(self.repo, self.target, self.base, name)
            self.assertEqual(sync.remote_oid(self.repo, self.target, ref), oid)
            self.assertEqual(sync.remote_oid(self.repo, self.target, "refs/heads/master"), self.base)

    def test_conflict_delete_and_unsupported_tags(self):
        """Refuse conflicting tags, including an absent source after deletion."""
        ref = "refs/tags/v1.2.3"
        git(self.repo, "push", "origin", f"{self.base}:{ref}")
        git(self.repo, "push", self.target, f"{self.tip}:{ref}")
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            sync.synchronize(self.repo, self.target, self.base, "v1.2.3")
        git(self.repo, "push", "origin", f":{ref}")
        with self.assertRaises(subprocess.CalledProcessError):
            sync.synchronize(self.repo, self.target, self.base, "v1.2.3")
        self.assertEqual(sync.remote_oid(self.repo, self.target, ref), self.tip)
        for tag in ("v1.0", "preview", "v1.2.3-rc1", "extensions-v1.0.0", "extensions-v1.0.0/extra"):
            with self.assertRaises(ValueError):
                sync.synchronize(self.repo, self.target, self.base, tag)


class RulesTests(unittest.TestCase):
    """Check the GitLab entry points without pushing test tags."""

    def test_protected_master_sync(self):
        """Only a protected master push can enter the serial branch sync job."""
        config = yaml.safe_load((Path(__file__).resolve().parents[3] / ".gitlab-ci.yml").read_text())
        job = config["sync-master"]
        shared = config[job["extends"]]
        self.assertEqual(config["stages"], ["record", "test", "sync"])
        # Wait for child tests before allowing the sync stage to start.
        self.assertEqual(config["tests"]["stage"], "test")
        self.assertEqual(config["tests"]["trigger"]["strategy"], "depend")
        self.assertEqual(config["tests"]["rules"], config["workflow"]["rules"][:2])
        self.assertEqual(config["commit-info"]["stage"], "record")
        self.assertEqual(config["commit-info"]["rules"], config["workflow"]["rules"][:2])
        self.assertEqual(shared["script"], ["python3 -B -m tools.gitlab.sync"])
        self.assertEqual(shared["stage"], "sync")
        self.assertEqual(shared["resource_group"], "github-sync")
        self.assertEqual(shared["environment"]["name"], "github-sync")
        self.assertNotIn("needs", shared)
        self.assertNotIn("needs", job)
        self.assertEqual(len(job["rules"]), 1)
        rule = job["rules"][0]
        self.assertEqual(rule["when"], "on_success")
        self.assertEqual(rule["if"].split(" && "), [
            '$CI_PIPELINE_SOURCE == "push"',
            '$CI_COMMIT_BRANCH == "master"', '$CI_COMMIT_REF_PROTECTED == "true"',
            '$GITHUB_SYNC_ENABLED == "true"',
        ])

    def test_credentials_are_scoped_to_target(self):
        """Use the configured repository without embedding a token in the URL."""
        env = dict(CI_PIPELINE_SOURCE="push", CI_COMMIT_BRANCH="master",
                   CI_COMMIT_REF_PROTECTED="true", CI_COMMIT_SHA="a" * 40,
                   GITHUB_SYNC_REPOSITORY="example/test", GITHUB_SYNC_TOKEN="test-secret")
        with patch.dict(os.environ, env, clear=True), patch.object(sync, "synchronize") as push:
            sync.main()
            push.assert_called_once_with(Path.cwd(), "https://github.com/example/test.git", "a" * 40, "")
            self.assertNotIn("GITHUB_SYNC_TOKEN", os.environ)
            self.assertEqual(os.environ["GIT_CONFIG_KEY_0"], "http.https://github.com/example/test.git.extraHeader")
            self.assertEqual(os.environ["GIT_CONFIG_VALUE_1"], "false")
        with patch.dict(os.environ, {**env, "GITHUB_SYNC_REPOSITORY": "host@example.com/repo"}, clear=True):
            with self.assertRaises(ValueError):
                sync.main()

    def test_tag_filter(self):
        """A tag has no branch name and may only enter the tag job."""
        config = yaml.safe_load((Path(__file__).resolve().parents[3] / ".gitlab-ci.yml").read_text())
        rule = config["sync-version-tag"]["rules"][0]
        self.assertIn(rule, config["workflow"]["rules"])
        for condition in ('CI_PIPELINE_SOURCE == "push"', 'CI_COMMIT_REF_PROTECTED == "true"',
                          'GITHUB_SYNC_ENABLED == "true"', "CI_COMMIT_TAG =~"):
            self.assertIn(condition, rule["if"])
        pattern = rule["if"].split("/")[-2]
        for tag in ("v1.0.0", "v12.34.56"):
            self.assertRegex(tag, pattern)
        for tag in ("", "extensions-v12.34.56", "v1.0.0-beta", "V1.0.0", "other-v1.2.3", "v1x0x0"):
            self.assertIsNone(re.fullmatch(pattern, tag))
        self.assertNotIn(rule, config["commit-info"]["rules"])
        for source, branch, protected in (("push", "v1.2.3", "true"), ("push", "master", "false"),
                                          ("schedule", "master", "true")):
            with patch.dict(os.environ, {"CI_PIPELINE_SOURCE": source, "CI_COMMIT_BRANCH": branch,
                                         "CI_COMMIT_REF_PROTECTED": protected}, clear=True):
                with self.assertRaisesRegex(ValueError, "protected"):
                    sync.main()
