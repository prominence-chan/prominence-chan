"""Regression tests for bot.py's owner turns and DM responder: reply cleanup, DM rate limits, leftover steers.
Run: python3 -m unittest tests.test_audit_7 -v   (from the repo root; touches only temp dirs)"""
import ast, json, math, os, re, tempfile, threading, time, unittest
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


if __name__ == "__main__":
    unittest.main()
