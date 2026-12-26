"""upstream.py merges and selfupdate.py rollbacks, against throwaway git repos (no network, no DMs).
Run: python3 -m unittest tests.test_audit_19 -v"""
import contextlib, io, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import selfupdate  # noqa: E402
import upstream  # noqa: E402

BASE = "a = 1\n\n\n\n\nb = 1\n\n\n\n\nc = 1\n"


class Upstream(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="upstream_test_")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.remote, self.install = os.path.join(d, "remote"), os.path.join(d, "install")
        work = os.path.join(d, "work")
        for p in (self.remote, self.install):
            os.makedirs(p)
        self.git("init", "-q", "-b", "main")
        self.dms = []
        for k, v in {"HERE": self.install, "WORK": work, "CLONE": os.path.join(work, "repo"),
                     "PROPOSALS": os.path.join(work, "proposals"), "STATE_FILE": os.path.join(d, "state.json"),
                     "REMOTE": self.remote, "BRANCH": "main", "SKIP": [], "AUTO_HOURS": 36.0, "AUTO_SIMPLE": False,
                     "summarize": lambda prop: "news", "dm_owner": self.dms.append}.items():
            p = mock.patch.object(upstream, k, v)
            p.start()
            self.addCleanup(p.stop)
        # git()'s default cwd was bound to the real clone at import
        p = mock.patch.dict(upstream.git.__kwdefaults__, cwd=os.path.join(work, "repo"))
        p.start()
        self.addCleanup(p.stop)
        # stands in for snapshot / check / log / restart
        self.write(self.install, "selfupdate.py", "print('snapshot: x')\n")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                        *args], cwd=self.remote, check=True, capture_output=True)

    def write(self, root, name, text):
        with open(os.path.join(root, name), "w") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.install, name)) as f:
            return f.read()

    def commit(self, **files):
        for name, text in files.items():
            self.write(self.remote, name + ".py", text)
        self.git("add", "-A")
        self.git("commit", "-qm", "change")

    def run_cmd(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()):
            return upstream.main(list(argv))

    def start(self, **files):
        self.commit(**files)
        for name, text in files.items():
            self.write(self.install, name + ".py", text)
        self.run_cmd("check")

    def test_apply_keeps_edits_made_while_the_proposal_waited(self):
        self.start(x=BASE)
        self.commit(x=BASE.replace("a = 1", "a = 2"))
        self.run_cmd("check")
        self.write(self.install, "x.py", BASE.replace("c = 1", "c = 3"))
        self.assertEqual(self.run_cmd("apply"), 0)
        self.assertEqual(self.read("x.py"), BASE.replace("a = 1", "a = 2").replace("c = 1", "c = 3"))

    def test_auto_apply_stops_when_a_later_edit_conflicts(self):
        self.start(x=BASE)
        self.commit(x=BASE.replace("a = 1", "a = 2"))
        self.run_cmd("check")
        mine = BASE.replace("a = 1", "a = 3")
        self.write(self.install, "x.py", mine)
        st = upstream.load_state()
        st["auto_at"] = 1
        upstream.save_state(st)
        self.dms.clear()
        self.run_cmd("check")
        self.assertEqual(self.read("x.py"), mine)
        self.assertNotIn("auto_at", upstream.load_state())
        self.assertEqual(len(self.dms), 1)  # it had promised to go in on its own

    def test_apply_after_porting_a_conflict_by_hand(self):
        self.start(x=BASE)
        self.write(self.install, "x.py", BASE.replace("a = 1", "a = 3"))
        new = BASE.replace("a = 1", "a = 2")
        self.commit(x=new)
        self.run_cmd("check")
        self.assertEqual(self.run_cmd("apply"), 1)
        self.write(self.install, "x.py", new)
        self.assertEqual(self.run_cmd("apply"), 0)
        self.assertNotIn("proposal", upstream.load_state())

    def test_rollback_of_a_partial_apply_offers_the_files_again(self):
        self.start(x=BASE, y=BASE)
        self.write(self.install, "x.py", BASE.replace("a = 1", "a = 3"))
        new = BASE.replace("a = 1", "a = 2")
        self.commit(x=new, y=new)
        self.run_cmd("check")
        self.assertEqual(self.run_cmd("apply", "--clean-only"), 0)
        self.assertEqual(self.read("y.py"), new)
        self.run_cmd("rollback")
        self.assertEqual(self.read("y.py"), BASE)
        self.run_cmd("apply", "--clean-only")
        self.assertEqual(self.read("y.py"), new)

    def test_files_taken_by_a_partial_apply_merge_from_there(self):
        self.start(x=BASE, y=BASE)
        self.write(self.install, "x.py", BASE.replace("a = 1", "a = 3"))
        two, five = BASE.replace("a = 1", "a = 2"), BASE.replace("a = 1", "a = 5")
        self.commit(x=two, y=two, z=two)
        self.run_cmd("check")
        self.run_cmd("apply", "--clean-only")
        self.commit(y=five, z=five)
        self.run_cmd("check")
        self.run_cmd("apply", "--clean-only")
        self.assertEqual((self.read("y.py"), self.read("z.py")), (five, five))
        # undoing the second one goes back to the first, and it can be taken again
        self.run_cmd("rollback")
        self.assertEqual((self.read("y.py"), self.read("z.py")), (two, two))
        self.run_cmd("apply", "--clean-only")
        self.assertEqual((self.read("y.py"), self.read("z.py")), (five, five))

    def test_non_ascii_file_name(self):
        self.start(x=BASE)
        self.commit(**{"caf\u00e9": "z = 1\n"})
        self.run_cmd("check")
        self.assertEqual(self.run_cmd("apply"), 0)
        self.assertEqual(self.read("caf\u00e9.py"), "z = 1\n")

    def test_failed_dm_is_retried_and_never_starts_the_timer(self):
        self.start(x=BASE)
        self.commit(x=BASE.replace("a = 1", "a = 2"))
        with mock.patch.object(upstream, "dm_owner", side_effect=OSError("down")):
            with self.assertRaises(OSError):
                self.run_cmd("check")
        self.assertNotIn("auto_at", upstream.load_state())
        self.run_cmd("check")
        self.assertEqual(len(self.dms), 1)
        self.assertIn("auto_at", upstream.load_state())


class Rollback(unittest.TestCase):
    def test_takes_the_name_status_prints(self):
        d = tempfile.mkdtemp(prefix="selfupdate_test_")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        snap = os.path.join(d, "versions", "20200101-000000")
        os.makedirs(snap)
        with open(os.path.join(snap, "x.py"), "w") as f:
            f.write("old = 1\n")
        with mock.patch.object(selfupdate, "HERE", d), \
                mock.patch.object(selfupdate, "SNAPSHOTS", os.path.dirname(snap)), \
                mock.patch.object(selfupdate, "check", return_value=[]), \
                mock.patch.object(selfupdate, "supervised", return_value=True), \
                mock.patch.object(selfupdate, "queue_restart"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(selfupdate.main(["rollback", "20200101-000000"]), 0)
        self.assertTrue(os.path.exists(os.path.join(d, "x.py")))


if __name__ == "__main__":
    unittest.main()
