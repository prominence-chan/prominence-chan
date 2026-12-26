"""Regression tests for bot.py's owner turns and DM responder: reply cleanup, DM rate limits, leftover steers.
Run: python3 -m unittest tests.test_audit_7 -v   (from the repo root; touches only temp dirs)"""
import ast, json, math, os, re, subprocess, sys, tempfile, threading, time, unittest, uuid
from types import SimpleNamespace

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bot_parts(*names, **extra):
    """Top-level functions and constants out of bot.py without running it (it connects to Discord on import)."""
    ns = {"json": json, "math": math, "os": os, "re": re, "threading": threading, "time": time, **extra}
    for node in ast.parse(open(os.path.join(HERE, "bot.py")).read()).body:
        named = [node.name] if isinstance(node, ast.FunctionDef) else \
            [t.id for t in node.targets if isinstance(t, ast.Name)] if isinstance(node, ast.Assign) else []
        if set(named) & set(names):
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class TestReplyCleanup(unittest.TestCase):
    def setUp(self):
        self.ns = bot_parts("AUTH_FAILURE", "USAGE_LIMIT", "keep_result", "tidy", OWNER_MODE="dry texter")

    def test_usage_limit_never_joins_the_real_answer(self):
        limit = "You've hit your weekly limit · resets 8pm"
        self.assertEqual(self.ns["keep_result"]("moved the files", limit), "moved the files")
        self.assertEqual(self.ns["keep_result"](limit, "moved the files"), "moved the files")

    def test_tidy_leaves_inline_code_alone(self):
        self.assertEqual(self.ns["tidy"]("Use `x**2 + y**2` for **that**"), "use `x**2 + y**2` for that")
        self.assertEqual(self.ns["tidy"]("**run `ls` first**"), "run `ls` first")


class TestDmBank(unittest.TestCase):
    def test_debt_from_an_expensive_reply_is_not_forgiven(self):
        path = os.path.join(tempfile.mkdtemp(prefix="audit7_"), "limits.json")
        ns = bot_parts("dm_allow", "save_json", "save_failed", "DM_BANK", "DM_REFILL_SECONDS",
                       DM_LIMITS_FILE=path, dm_limits_lock=threading.Lock())
        with open(path, "w") as f:
            json.dump({"u": {"tokens": -15.0, "at": time.time(), "warned": True}}, f)
        self.assertEqual(ns["dm_allow"]("u", 1), (0, False))
        self.assertLess(json.load(open(path))["u"]["tokens"], -14)


class TestLeftoverSteers(unittest.TestCase):
    def test_other_agents_steers_survive_the_owners_turn_ending(self):
        d = tempfile.mkdtemp(prefix="audit7_")
        mine, theirs = os.path.join(d, "steer_owner.json"), os.path.join(d, "steer_task.json")
        for path, mid in ((mine, "1"), (theirs, "2")):
            with open(path, "w") as f:
                json.dump([{"id": mid, "text": "hi"}], f)
        ns = bot_parts("unclaimed_steers", steer_items={"1": {"id": "1"}},
                       config=SimpleNamespace(DATA_DIR=d, data=lambda n: os.path.join(d, n)))
        self.assertEqual(ns["unclaimed_steers"](), [{"id": "1"}])
        self.assertFalse(os.path.exists(mine))
        self.assertTrue(os.path.exists(theirs))


class TestOwnerTurn(unittest.TestCase):
    """owner_turn end to end with a fake claude (a script that logs its stdin) and everything else stubbed."""

    def turn(self, script, session="", side_news=None):
        self.d = d = tempfile.mkdtemp(prefix="audit7_")
        path = lambda n: os.path.join(d, n)
        with open(path("claude"), "w") as f:
            f.write(f"#!{sys.executable}\nimport json, os, sys\nD = {d!r}\nsaid = sys.stdin.read()\n"
                    "open(os.path.join(D, 'said.txt'), 'w').write(said)\n"
                    "def result(t): print(json.dumps({'type': 'result', 'result': t}))\n" + script)
        os.chmod(path("claude"), 0o755)
        for n, text in (("session", session), ("side", json.dumps(side_news) if side_news else "")):
            if text:
                with open(path(n), "w") as f:
                    f.write(text)
        same = lambda *a, **k: ""
        presence = SimpleNamespace(tool=same, finish=same, working=False)
        ns = bot_parts(
            "owner_turn", "keep_result", "AUTH_FAILURE", "USAGE_LIMIT", "auth_failed", "api_failed", "refused_by_api",
            "save_json", "save_failed",
            subprocess=subprocess, uuid=uuid, CLAUDE=path("claude"), OWNER_SESSION_FILE=path("session"),
            OWNER_SEEN_FILE=path("seen"), SIDE_NEWS_FILE=path("side"), AGENT_TOOLS="", OWNER_SYSTEM="", CODEX="",
            HERE=d, NAMES={"m": "bot"}, OWNER_MODE="m", OWNER_STYLE={"m": ""}, MODEL="x", STEER_SETTINGS="{}",
            GIT_ID={}, ADMIN_ID="1", OWNER_IDLE=60, OWNER_MAX=60, standing_rules=same, status_tool=same,
            owner_presence_text=same, setup_news=same, set_working=same, overlay_working=same, dm_typing=same,
            reading_time=lambda b: 0, is_local=lambda b: False, dm_text=lambda m, images=False: m["content"],
            TurnPresence=lambda *a: presence, take_status=lambda t, who: t, revoice=lambda t: t,
            wait_for_api=lambda: True, side_procs=set(), owner_job={}, owner_proc=None,
            wf=SimpleNamespace(told=lambda since: [e for e in [{"time": time.time() - 60, "source": "check-in",
                                                               "text": "disk is full"}] if e["time"] > since],
                               fmt=str))
        reply = ns["owner_turn"]("c", [{"id": "5", "content": "what was that"}])
        with open(path("said.txt")) as f:
            return reply, f.read()

    side = [{"time": "now", "said": "book it", "reply": "booked"}]

    def test_news_survives_a_lost_session(self):
        reply, said = self.turn("if '--resume' in sys.argv:\n    sys.exit('No conversation found with session ID')\n"
                                "result('ok')\n", session="old", side_news=self.side)
        self.assertEqual(reply, "ok")
        self.assertIn("disk is full", said)
        self.assertIn("booked", said)

    def test_news_survives_a_retry_of_a_fresh_session(self):
        reply, said = self.turn("p = os.path.join(D, 'tried')\nif not os.path.exists(p):\n    open(p, 'w').close()\n"
                                "    result('API Error: Connection error.')\n    sys.exit(1)\nresult('ok')\n",
                                side_news=self.side)
        self.assertEqual(reply, "ok")
        self.assertIn("disk is full", said)
        self.assertIn("booked", said)

    def test_stop_stays_quiet_when_claude_exits_on_sigterm_itself(self):
        self.assertEqual(self.turn("sys.exit(143)\n")[0], "")

    def test_usage_limit_is_not_called_an_internet_problem(self):
        reply, _ = self.turn("result(\"You've hit your weekly limit \\u00b7 resets 8pm\")\nsys.exit(1)\n")
        self.assertIn("resets 8pm", reply)
        self.assertNotIn("internet", reply)


if __name__ == "__main__":
    unittest.main()
