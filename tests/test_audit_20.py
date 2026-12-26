"""Regression tests for leakcheck.py (what the pre-publish scan sees), attribution.py and contribute.py.
Run: python3 -m unittest tests.test_audit_20   (from the repo root; local temp git repos only)"""
import os, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import attribution  # noqa: E402
import contribute  # noqa: E402
import leakcheck  # noqa: E402

# put together at runtime, so the leak check doesn't flag this file
KEY = "AKIA" + "ABCD" * 4
IP = ".".join(["8", "8", "4", "4"])
ID = "12345" * 4


def git(d, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=d, check=True,
                          capture_output=True, text=True).stdout.strip()


def write(d, name, data):
    p = os.path.join(d, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())


class Repo(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="audit20_")
        self.addCleanup(t.cleanup)
        self.tmp, self.d = t.name, os.path.join(t.name, "repo")
        os.makedirs(self.d)
        git(self.d, "init", "-q")
        write(self.d, "a.txt", "one\n")
        self.commit()
        git(self.d, "update-ref", "refs/remotes/origin/" + leakcheck.config.UPSTREAM_BRANCH, "HEAD")
        for name, v in (("private_terms", set()), ("custom_patterns", [])):
            p = mock.patch.object(leakcheck, name, return_value=v)
            p.start()
            self.addCleanup(p.stop)

    def commit(self):
        git(self.d, "add", "-Af")
        git(self.d, "commit", "-qm", "x")

    def what(self):
        return [w for _, w, _ in leakcheck.check_diff(self.d)]


class LeakDiff(Repo):
    def test_untracked_name_with_space_is_read(self):
        write(self.d, "my notes.txt", KEY + "\n")
        self.assertIn("aws key", self.what())

    def test_binary_state_file(self):
        write(self.d, "context.db", b"\0\1\2" * 50)
        self.commit()
        self.assertIn("state/secret file", self.what())

    def test_state_file_with_space(self):
        write(self.d, "my chat.log", "hi\n")
        self.commit()
        self.assertIn("state/secret file", self.what())

    def test_deleting_a_state_file_is_fine(self):
        write(self.d, "old.log", "hi\n")
        self.commit()
        git(self.d, "update-ref", "refs/remotes/origin/" + leakcheck.config.UPSTREAM_BRANCH, "HEAD")
        git(self.d, "rm", "-q", "old.log")
        self.commit()
        self.assertEqual(self.what(), [])

    def test_added_line_starting_with_plus_plus(self):
        write(self.d, "a.txt", f"one\n++ {KEY}\n")
        self.commit()
        self.assertIn("aws key", self.what())

    def test_text_after_control_line_breaks(self):
        for sep in ("\f", "\r", "\u2028"):
            with self.subTest(sep=sep):
                write(self.d, "a.txt", f"one\nx{sep}{KEY}\n")
                self.assertIn("aws key", self.what())

    def test_non_utf8_file(self):
        write(self.d, "a.txt", b"caf\xe9 " + KEY.encode() + b"\n")
        self.assertIn("aws key", self.what())

    def test_bad_range_is_not_clean(self):
        with self.assertRaises(RuntimeError):
            leakcheck.check_diff(self.d, "nosuchref..HEAD")

    def test_file_name_is_checked_for_private_terms(self):
        leakcheck.private_terms.return_value = {"zorblax"}
        write(self.d, "docs/zorblax.md", "hi\n")
        self.assertIn("private term", self.what())


class LeakPatterns(Repo):
    def flagged(self, s):
        return [w for _, w, _ in leakcheck.check_text(s)]

    def test_id_and_ip_at_the_end_of_a_sentence(self):
        self.assertEqual(self.flagged(f"the channel is {ID}."), ["id " + ID])
        self.assertEqual(self.flagged(f"the box is {IP}."), ["ip " + IP])
        self.assertEqual(self.flagged(f"version {IP}.1"), [])

    def test_secret_in_a_prefixed_name_or_json_key(self):
        v = "hunter" + "2hunter2"
        self.assertIn("hardcoded secret", self.flagged("BOT_" + f'TOKEN = "{v}"'))
        self.assertIn("hardcoded secret", self.flagged('{"pass' + f'word": "{v}"' + "}"))

    def test_windows_home(self):
        for s in ("\\", "\\\\"):
            self.assertTrue(self.flagged("C:" + s + "Users" + s + "zorblax" + s + "x"))


class Bio(unittest.TestCase):
    OLD = "runs on prominence-chan, MIT · github.com/prominence-chan"

    def test_reworded_line_is_removed_whole(self):
        new = "MIT licensed, github.com/prominence-chan"
        self.assertEqual(attribution.fixed_bio("hi\n\n" + self.OLD, new, {self.OLD}), "hi\n\n" + new)

    def test_back_to_the_default_line(self):
        d = attribution.DEFAULT_LINE
        self.assertEqual(attribution.fixed_bio("hi\n\n" + self.OLD, d, {self.OLD}), "hi\n\n" + d)
        self.assertIsNone(attribution.fixed_bio("hi\n\n" + d, d, {self.OLD}))


class Batch(Repo):
    def setUp(self):
        super().setUp()
        write(self.d, "gone.py", "x = 1\n")
        self.commit()
        self.branch = git(self.d, "rev-parse", "--abbrev-ref", "HEAD")
        work = os.path.join(self.tmp, "contrib")
        self.clone = os.path.join(work, "repo")
        for obj, k, v in ((contribute, "WORK", work), (contribute, "CLONE", self.clone),
                          (contribute, "BASE", os.path.join(work, "base")),
                          (contribute, "STATE_FILE", os.path.join(self.tmp, "state.json")),
                          (contribute, "CHANGELOG", os.path.join(self.tmp, "CHANGELOG.md")),
                          (contribute, "batch_diff", lambda: ""), (contribute, "gh_login", lambda: "tester"),
                          (contribute, "coauthors", lambda login: []),
                          (contribute.upstream, "REMOTE", self.d), (contribute.upstream, "BRANCH", self.branch),
                          (leakcheck.config, "UPSTREAM_BRANCH", self.branch)):
            p = mock.patch.object(obj, k, v)
            p.start()
            self.addCleanup(p.stop)
        real = contribute.run
        p = mock.patch.object(contribute, "run", lambda cmd, **kw: "" if cmd[0] == "gh" else real(cmd, **kw))
        p.start()
        self.addCleanup(p.stop)
        contribute.save_state({"since": 0})

    def go(self, edit):
        def agent(prompt):
            edit()
            write(self.clone, "../result.json", '{"title": "t", "items": [{"title": "a", "why": "b"}]}')
            return subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(contribute, "agent", agent):
            return contribute.batch(dry_run=True)

    def test_leftovers_of_a_failed_batch_stay_out(self):
        def fail():
            write(self.clone, "a.txt", "half done\n")
            raise RuntimeError("timed out")
        with self.assertRaises(RuntimeError):
            self.go(fail)
        self.go(lambda: write(self.clone, "b.txt", "new\n"))
        self.assertEqual(git(self.clone, "show", "--name-only", "--format=", "HEAD"), "b.txt")

    def test_batch_that_deletes_a_module(self):
        self.go(lambda: os.remove(os.path.join(self.clone, "gone.py")))
        self.assertIn("pending", contribute.load_state())

    def test_baseline_survives_a_failed_fetch(self):
        write(contribute.BASE, "a.py", "x\n")
        with mock.patch.object(contribute, "core_files", side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                contribute.set_baseline()
        self.assertTrue(os.path.exists(os.path.join(contribute.BASE, "a.py")))

    def test_a_sent_batch_is_not_offered_again(self):
        self.go(lambda: write(self.clone, "b.txt", "new\n"))
        real = contribute.run
        with mock.patch.object(contribute, "run", lambda cmd, **kw: "" if "push" in cmd else real(cmd, **kw)), \
                mock.patch.object(contribute, "core_files", side_effect=RuntimeError("offline")):
            contribute.send()  # the issue and PR are out; only the new baseline couldn't be taken
        st = contribute.load_state()
        self.assertNotIn("pending", st)
        self.assertGreater(st["since"], 0)


if __name__ == "__main__":
    unittest.main()
