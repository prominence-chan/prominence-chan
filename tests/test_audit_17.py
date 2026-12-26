"""Regression tests for workflows.py scheduling and promises.py deferral checks.
Run: python3 -m unittest tests.test_audit_17   (from the repo root; touches only temp dirs)"""
import contextlib, io, json, os, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("PULSE_DIR", tempfile.mkdtemp(prefix="pulse_test_"))
import workflows as wf  # noqa: E402
import promises  # noqa: E402


def ts(s):
    return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M"))


class Store(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="wf_test_")
        for k, name in (("STORE", "workflows.json"), ("LOCK", ".lock"), ("OUTBOX", "outbox.jsonl")):
            p = mock.patch.object(wf, k, os.path.join(d, name))
            p.start()
            self.addCleanup(p.stop)

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = wf.main(list(args))
        return rc, out.getvalue()

    def get(self, wid):
        return wf.load()["workflows"].get(wid)


class TestMidRun(Store):
    """`ran` is the workflow as the bot loaded it when the run started."""

    def test_followup_that_reschedules_itself_survives_its_run(self):
        now = time.time()
        fu = {"key": "rent", "question": "paid?", "check_at": now - 5, "expires_at": now + 86400}
        wf.add_followup("check-in", fu, now - 3600)
        ran = self.get("fu-rent")
        wf.add_followup("fu-rent", {**fu, "check_at": now + 7200}, now)
        wf.finish("fu-rent", "not yet", False, now, ran=ran)
        w = self.get("fu-rent")
        self.assertTrue(w["enabled"])
        self.assertEqual(w["next_run"], now + 7200)
        self.assertEqual(w["history"][-1]["note"], "not yet")
        wf.finish("fu-rent", "done", True, now + 7200, ran=w)  # and still ends after the new run
        self.assertFalse(self.get("fu-rent")["enabled"])

    def test_one_off_edited_by_its_own_run_survives(self):
        self.cli("add", "t", "--name", "x", "--in", "1h")
        ran = self.get("x")
        self.cli("edit", "x", "--in", "5h")
        wf.finish("x", "moved", False, ran=ran)
        w = self.get("x")
        self.assertTrue(w["enabled"])
        self.assertEqual(w["next_run"], w["schedule"]["at"])

    def test_trigger_during_a_run_is_kept(self):
        self.cli("add", "t", "--name", "ev", "--event", "--times", "3")
        wf.trigger("ev")
        ran = self.get("ev")
        wf.trigger("ev")
        wf.finish("ev", "one", False, ran=ran)
        self.assertEqual([w["id"] for w in wf.due()], ["ev"])
        wf.finish("ev", "two", False, ran=self.get("ev"))
        self.assertEqual(wf.due(), [])

    def test_cron_pulled_forward_into_a_batch_doesnt_rerun_its_slot(self):
        with wf.store() as data:
            data["workflows"]["c"] = {"id": "c", "name": "c", "task": "t", "schedule": {"cron": "0 11 * * *"},
                                      "created": ts("2026-11-01 00:00"), "next_run": ts("2026-11-30 11:00")}
        wf.finish("c", "early", False, ts("2026-11-30 10:55"), ran=self.get("c"))
        self.assertEqual(self.get("c")["next_run"], ts("2026-12-01 11:00"))

    def test_bot_passes_the_run_record(self):
        src = open(os.path.join(HERE, "bot.py")).read()
        body = src[src.index("def run_group("):src.index("def pulse_share(")]
        self.assertEqual(body.count("wf.finish("), body.count('ran=p["w"]'))


class TestCli(Store):
    def test_resuming_an_event_workflow_waits_for_its_trigger(self):
        self.cli("add", "t", "--name", "ev", "--event")
        self.cli("pause", "ev")
        self.cli("resume", "ev")
        self.assertEqual(wf.due(time.time() + 5), [])
        self.assertTrue(self.get("ev")["enabled"])

    def test_cron_that_never_matches_is_refused(self):
        rc, out = self.cli("add", "t", "--name", "c", "--cron", "0 9 31 2 *")
        self.assertEqual(rc, 1)
        self.assertIn("error", out)
        self.assertIsNone(self.get("c"))

    def test_duration_isnt_half_read(self):
        for bad in ("1h30", "1 month", "2mo"):
            with self.assertRaises(ValueError, msg=bad):
                wf.parse_duration(bad)
        for ok, n in (("2h30m", 9000), ("1.5h", 5400), ("45 minutes", 2700), ("1 hour and 30 mins", 5400),
                      ("2 days, 3 hrs", 183600), ("1w", 604800), ("90 sec", 90)):
            self.assertEqual(wf.parse_duration(ok), n)

    def test_memo_starting_with_dashes_is_saved(self):
        self.cli("add", "t", "--name", "m", "--every", "1h")
        with mock.patch.object(sys, "stdin", io.StringIO("")):
            self.cli("state", "m", "--- open items\nDUE: x")
        self.assertEqual(self.get("m")["state"], "--- open items\nDUE: x")

    def test_show_and_edit_without_an_id(self):
        for cmd in ("show", "edit"):
            self.assertEqual(self.cli(cmd)[0], 1)

    def test_editing_an_event_workflow_keeps_its_pending_trigger(self):
        self.cli("add", "t", "--name", "ev", "--event")
        self.cli("trigger", "ev")
        self.cli("edit", "ev", "--times", "3")
        self.assertEqual([w["id"] for w in wf.due()], ["ev"])

    def test_until_with_a_time_ends_then(self):
        self.cli("add", "t", "--name", "u", "--every", "1h", "--until", "2099-01-02 22:00")
        self.assertEqual(self.get("u")["until"], ts("2099-01-02 22:00"))
        self.cli("edit", "u", "--until", "2099-01-02")  # a bare date still means through the end of it
        self.assertEqual(self.get("u")["until"], ts("2099-01-02 00:00") + 86399)


class TestPromises(Store):
    def test_curly_apostrophe_and_vague_hours(self):
        for t in ("I\u2019ll look that up tomorrow", "i'll check in a few hours", "i'll look in a couple of hours"):
            self.assertTrue(promises.looks_deferred(t), t)
        self.assertFalse(promises.looks_deferred("that was a few hours ago"))

    def test_null_time_from_the_judge(self):
        ans = json.dumps({"result": '{"at": null, "name": "followup-x", "task": "t"}'})
        with mock.patch.object(subprocess, "run", return_value=mock.Mock(stdout=ans)):
            self.assertIsNone(promises.judge("i'll check tomorrow"))


if __name__ == "__main__":
    unittest.main()
