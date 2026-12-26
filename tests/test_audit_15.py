"""Regression tests for pulse.py and preflight.py. Touches only temp dirs."""
import json, os, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("PULSE_DIR", tempfile.mkdtemp(prefix="pulse_test_"))
import pulse  # noqa: E402
import preflight  # noqa: E402
import workflows as wf  # noqa: E402


def ts(s):
    return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M"))


class TempStore(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="audit15_")
        self.addCleanup(d.cleanup)
        for obj, name, file in ((wf, "STORE", "workflows.json"), (wf, "LOCK", ".lock"), (pulse, "DIR", ""),
                                (pulse, "STATE", "state.json")):
            p = mock.patch.object(obj, name, os.path.join(d.name, file))
            p.start()
            self.addCleanup(p.stop)

    def put(self, **w):
        base = {"id": "x", "name": "x", "task": "t", "schedule": {"every": 900}, "created": 0, "runs": 0,
                "enabled": True, "until": None, "times": None, "state": "", "timeout": None, "history": [],
                "next_run": 1}
        base.update(w)
        with wf.store() as data:
            data["workflows"][base["id"]] = base


class TestFollowup(unittest.TestCase):
    NOW = ts("2026-12-01 10:00")

    def check(self, **kw):
        return pulse.validate_followup({"key": "a", "question": "q", "check_at": "2026-12-01 18:00", **kw}, self.NOW)

    def test_non_string_fields_do_not_crash(self):
        self.assertEqual(self.check(key=7)[0]["key"], "7")
        self.assertIsNotNone(self.check(question=["paid?"])[0])

    def test_expiring_at_check_time_still_gets_to_run(self):
        fu, _ = self.check(expires_at="2026-12-01 18:00")
        self.assertGreater(fu["expires_at"], fu["check_at"])


class TestJsonIn(unittest.TestCase):
    def test_brackets_inside_strings(self):
        v = pulse.parse_triage('ok: {"run": false, "why": "log ends with a stray }"} done')
        self.assertIsNotNone(v)
        self.assertFalse(v["run"])
        self.assertEqual(pulse.json_in('[{"text": "signs off with :]"}]'), [{"text": "signs off with :]"}])


class TestMemo(unittest.TestCase):
    def test_bare_date_does_not_eat_next_line(self):
        items = pulse.memo_items("DUE: 2026-12-02 20:30\nCHECK: 2026-11-30 18:00 package")
        self.assertEqual([(k, w) for k, _, w in items], [("DUE", ""), ("CHECK", "package")])


class TestFingerprint(TempStore):
    def test_compact_json_change_after_timestamp(self):
        def fp(at, items):
            return pulse.fingerprint(json.dumps({"generatedAt": at, "items": items}))
        self.assertNotEqual(fp("2026-12-01T10:00:00Z", ["a"]), fp("2026-12-01T11:00:00Z", ["a", "b"]))
        self.assertEqual(fp("2026-12-01T10:00:00Z", ["a"]), fp("2026-12-01T11:00:00Z", ["a"]))

    def test_key_shared_by_two_workflows(self):
        self.assertFalse(pulse.fp_check("mail", "h", "w1"))
        pulse.commit_fingerprints("w1")
        self.assertTrue(pulse.fp_check("mail", "h", "w1"))
        self.assertFalse(pulse.fp_check("mail", "h", "w2"))  # w2's model never saw it


class TestSkipGuard(TempStore):
    def test_guard_survives_history_trim(self):
        now = time.time()
        self.put(force_hours=12, max_skips=20)
        wf.finish("x", "real", False, now=now - 6 * 3600)
        for i in range(wf.KEEP_RUNS + 3):
            wf.finish("x", "(preflight skip) same", False, skip=True, now=now - 5 * 3600 + i * 900)
        w = wf.load()["workflows"]["x"]
        self.assertEqual(pulse.last_real_run(w), now - 6 * 3600)
        self.assertEqual(pulse.must_force(w, now), "")
        self.assertEqual(pulse.must_force(w, now + 7 * 3600), "force-hours")
        for i in range(5):
            wf.finish("x", "(preflight skip) same", False, skip=True, now=now + i)
        self.assertEqual(pulse.must_force(wf.load()["workflows"]["x"], now), "max-skips")


    def test_suppressed_run_was_a_real_run(self):
        now = time.time()
        w = {"force_hours": 12, "max_skips": 1, "history": [
            {"time": now - 20 * 3600, "note": "real"},
            {"time": now - 3600, "note": "(suppressed) muted topic(s) rent; drafted: hi | n"}]}
        self.assertEqual(pulse.last_real_run(w), now - 3600)
        self.assertEqual(pulse.must_force(w, now), "")


class TestPreflight(TempStore):
    def test_command_quoting(self):
        with mock.patch.object(preflight, "_sh", wraps=preflight._sh) as sh, mock.patch("sys.stdout") as out:
            preflight.cmd_unchanged(["k", "--", "printf", "<%s>", "a  b", "c"])
            preflight.cmd_unchanged(["k", "--", "echo one | tr o 0"])
            preflight.cmd_unchanged(["k", "--", "echo", "two", "|", "tr", "o", "0"])
        printed = "".join(c.args[0] for c in out.write.call_args_list)
        self.assertIn("<a  b><c>", printed)
        self.assertIn("0ne", printed)
        self.assertIn("tw0", printed)
        self.assertEqual(sh.call_count, 3)

    def test_undecodable_output(self):
        self.assertIn("ok", preflight._sh(r"printf '\377 ok'"))

    def test_memo_text_date_is_not_the_due_date(self):
        now = ts("2026-12-01 10:00")
        self.put(state="DUE: 2027-03-01 09:00 renew the lease signed 12-01")
        with mock.patch("sys.stdout"), mock.patch.object(preflight, "_sh", return_value=""):
            self.assertEqual(preflight.cmd_soon(["36h", "--wid", "x"], now), preflight.QUIET)


class TestOutput(unittest.TestCase):
    def test_tag_id_case(self):
        text, per, _ = pulse.split_output("hey\nNote[Check-In]: told", ["check-in"])
        self.assertEqual((text, per["check-in"]["NOTE"]), ("hey", ["told"]))


if __name__ == "__main__":
    unittest.main()
