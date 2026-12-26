"""Audit tests: DM intake, message edits and workflow preflights in bot.py (functions pulled out, nothing launched).
Run: python3 -m unittest tests.test_audit_8   (from the repo root; touches only temp dirs)"""
import ast, collections, json, os, queue, re, subprocess, tempfile, threading, time, unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "bot.py")) as _f:
    TREE = ast.parse(_f.read())


def bot_ns(*names, **ns):
    """Exec the named top-level functions/assignments of bot.py into a fresh namespace."""
    ns.update(collections=collections, json=json, os=os, queue=queue, re=re, subprocess=subprocess,
              tempfile=tempfile, threading=threading, time=time, HERE=HERE)
    for node in TREE.body:
        name = node.name if isinstance(node, ast.FunctionDef) else \
            getattr(node.targets[0], "id", None) if isinstance(node, ast.Assign) else None
        if name in names:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class Stop(BaseException):
    """Ends an endless worker loop."""


class TestPreflight(unittest.TestCase):
    def setUp(self):
        self.ns = bot_ns("wf_preflight",
                         pulse=SimpleNamespace(last_real_run=lambda w: 0, must_force=lambda w: ""))

    def test_undecodable_output_still_runs_the_model(self):
        skip, note, _ = self.ns["wf_preflight"]({"id": "x", "preflight": r"printf 'new \377 thing'"})
        self.assertFalse(skip)
        self.assertIn("thing", note)


class TestEdits(unittest.TestCase):
    def test_symbol_edits_reach_the_model(self):
        ns = bot_ns("edit_matters", CLAUDE="fake", FAST_MODEL="fake")
        ran = mock.Mock(return_value=SimpleNamespace(stdout='{"result": "MATTERS"}'))
        with mock.patch.object(subprocess, "run", ran):
            for a, b in (("\U0001f44d", "\U0001f44e"), ("use C", "use C++"), ("pay 1.5", "pay 15"), ("5+3", "5-3")):
                self.assertTrue(ns["edit_matters"](a, b), (a, b))
            ran.reset_mock()
            for a, b in (("hello, there", "Hello there!"), ("do it", "**do it**"), ("dont", "don't")):
                self.assertFalse(ns["edit_matters"](a, b), (a, b))
            ran.assert_not_called()

    def test_edit_into_hidden_message_is_not_answered(self):
        started = mock.Mock()
        ns = bot_ns("message_edited", "edit_note", "hidden", "message_age", "EDIT_WINDOW", "EDIT_ANSWER_WINDOW",
                    BOT_ID="1", ADMIN_ID="2", seen_text={}, thread_tasks={}, dm_lock=threading.Lock(), dm_pending={},
                    dm_busy=set(), edit_matters=lambda a, b: True, budget_blocked=lambda m: False, logged_in=True,
                    dm_allow=lambda u, n: (1, False), owner_proc=None, owner_job={}, dm_responder=started)
        mid = str(int((time.time() * 1000 - 1420070400000)) << 22)
        for who in ("3", "2"):
            ns["seen_text"][mid] = "hi"
            ns["message_edited"]({"id": mid, "channel_id": "9", "content": "?never mind", "edited_timestamp": "x",
                                  "author": {"id": who}})
            self.assertEqual(ns["dm_pending"], {})
        started.assert_not_called()


class TestDmWorker(unittest.TestCase):
    def worker(self, **over):
        self.sent = []
        ns = dict(DM_POLL_EVERY=1, dm_last={"9": "1"}, BOT_ID="1", ADMIN_ID="2", hidden=lambda m, dm=False: False,
                  take_submissions=lambda ch, new: new, dm_text=lambda m: m["content"], owner_proc=None,
                  dm_lock=threading.Lock(), dm_pending={}, dm_busy=set(), dm_responder=lambda ch: None,
                  waiting_question=lambda: None, send_dm=lambda ch, t: self.sent.append(t), logged_in=True)
        ns.update(over)
        return bot_ns("dm_worker", "dm_loop", **ns)

    def run_until_stop(self, ns):
        with self.assertRaises(Stop):
            ns["dm_worker"]()

    def test_asker_cleaning_up_first_does_not_kill_the_worker(self):
        d = tempfile.mkdtemp(prefix="audit8_")
        gets = iter(["9"])

        def get(timeout):
            for ch in gets:
                return ch
            raise Stop
        # dm.py ask took the answer and removed its own ASK_FILE before the bot got to it
        ns = self.worker(ASK_FILE=os.path.join(d, "ask"), ANSWER_FILE=os.path.join(d, "answer"),
                         waiting_question=lambda: "q1", dm_queue=SimpleNamespace(get=get),
                         call=lambda *a: [{"id": "5", "content": "yes", "author": {"id": "2"}}])
        self.run_until_stop(ns)
        with open(os.path.join(d, "answer")) as f:
            self.assertEqual(json.load(f), {"id": "q1", "text": "yes"})

    def test_one_bad_fetch_does_not_end_dms(self):
        gets = iter(["9", "9"])

        def get(timeout):
            for ch in gets:
                return ch
            raise Stop
        # e.g. a 429 whose body isn't json makes call() raise
        call = mock.Mock(side_effect=[ValueError("not json"), [{"id": "5", "content": "yo", "author": {"id": "2"}}]])
        ns = self.worker(dm_queue=SimpleNamespace(get=get), call=call)
        self.run_until_stop(ns)
        self.assertEqual([m["id"] for m in ns["dm_pending"]["9"]], ["5"])


class TestBootDm(unittest.TestCase):
    def boot(self, latest):
        """Run bot.py's own boot lines for the owner's DM with a stubbed call()."""
        ns = bot_ns(ADMIN_ID="2", dm_last={}, call=lambda method, *a: {"id": "9"} if method == "POST" else latest)
        i = next(i for i, n in enumerate(TREE.body) if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", "") == "_owner_dm")
        exec(compile(ast.Module(TREE.body[i:i + 2], []), "bot.py", "exec"), ns)
        return int(ns["dm_last"]["9"])

    def test_failed_fetch_does_not_replay_the_whole_dm(self):
        now = int(time.time() * 1000 - 1420070400000) << 22
        self.assertLess(abs(self.boot(None) - now) >> 22, 60000)

    def test_normal_boots(self):
        self.assertEqual(self.boot([{"id": "77"}]), 77)
        self.assertEqual(self.boot([]), 0)


if __name__ == "__main__":
    unittest.main()
