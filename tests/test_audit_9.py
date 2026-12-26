"""Regression tests for bot.py's workflow delivery, disk watch and background upkeep (reactions, memories).
Run: python3 -m unittest tests.test_audit_9 -v   (from the repo root; touches only temp dirs)"""
import ast, json, os, re, subprocess, sys, tempfile, time, unittest, uuid
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("PULSE_DIR", tempfile.mkdtemp(prefix="audit9_"))
import pulse  # noqa: E402
import workflows as wf  # noqa: E402

FUNCS = {"deliver", "flush_queued_texts", "run_group", "pulse_share", "wf_set", "start_disk_agent",
         "time_snowflake", "snowflake_time", "owner_msgs_between", "classify_reactions", "extract_memories"}
OWNER, BOT = "1", "2"


def bot_funcs(**extra):
    """The functions under test, pulled out of bot.py without running it (it connects to Discord on import)."""
    ns = {"json": json, "os": os, "re": re, "sys": sys, "time": time, "uuid": uuid, "subprocess": subprocess,
          "pulse": pulse, "wf": wf, "config": wf.config, "HERE": HERE, "owner_dm_channel": "9", "ADMIN_ID": OWNER,
          "BOT_ID": BOT, "TOPIC_SUPPRESSION": True, "AUTO_MEMORY": True, "REACTION_WINDOW": 1800,
          "MEMORY_IDLE": 1200, "MEMORY_MIN_MSGS": 4, "MEMORY_MAX_WAIT": 21600, "owner_chat_busy": lambda: False}
    with open(os.path.join(HERE, "bot.py")) as f:
        for node in ast.parse(f.read()).body:
            if isinstance(node, ast.FunctionDef) and node.name in FUNCS:
                exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    ns.update(extra)
    return ns


class Store(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="audit9_")
        for mod, names in ((wf, ("STORE", "LOCK", "OUTBOX", "CLOCK_FILE")),
                           (pulse, ("USAGE", "STATE", "SUPPRESS", "PENDING", "REACTIONS", "MEMORY_STATE"))):
            for k in names:
                p = mock.patch.object(mod, k, os.path.join(d, k.lower()))
                p.start()
                self.addCleanup(p.stop)
        p = mock.patch.object(pulse, "DIR", d)
        p.start()
        self.addCleanup(p.stop)

    def put(self, wid, **w):
        with wf.store() as data:
            data["workflows"][wid] = {"id": wid, "name": wid, "task": "t", "schedule": {"every": 3600}, "runs": 0,
                                      "enabled": True, "history": [], "next_run": time.time(), **w}


class TestReactions(Store):
    def outbox(self, ago, **kw):
        t = time.time() - ago
        with open(wf.OUTBOX, "a") as f:
            f.write(json.dumps({"time": t, "source": "workflow x", "text": "rent is due", "topic": "rent", **kw}) + "\n")
        return t

    def reply(self, ns, t):
        return {"id": ns["time_snowflake"](t), "author": {"id": OWNER}, "content": "stop telling me"}

    def test_queued_text_is_judged_when_sent_not_when_queued(self):
        self.outbox(7200, queued=True)
        pulse.queue_text("rent is due", "workflow x", "rent", time.time() - 7200)
        ns = bot_funcs(call=lambda *a, **k: [], send_dm=lambda c, t: None, owner_last_active=time.time)
        ns["classify_reactions"]()
        self.assertEqual(pulse.reactions(), [])  # still held: the owner hasn't seen it, so didn't ignore it
        ns["flush_queued_texts"]()
        sent = wf.told(1)[-1]
        self.assertEqual((sent["source"], sent.get("topic"), sent.get("queued")), ("workflow x", "rent", None))
        self.assertLess(time.time() - sent["time"], 60)
        ns["call"] = lambda *a, **k: [self.reply(ns, sent["time"] + 60)]
        with mock.patch.object(pulse, "cheap", lambda *a, **k: ("DECLINED", {})):
            ns["classify_reactions"](sent["time"] + 1900)
        self.assertTrue(pulse.is_suppressed("rent"))

    def test_failed_fetch_is_not_ignored(self):
        self.outbox(3600)
        ns = bot_funcs(call=lambda *a, **k: None)
        ns["classify_reactions"]()
        self.assertEqual(pulse.reactions(), [])
        ns["call"] = lambda *a, **k: []
        ns["classify_reactions"]()
        self.assertEqual([r["verdict"] for r in pulse.reactions()], ["ignored"])

    def test_model_outage_retries_the_verdict(self):
        t = self.outbox(3600)
        ns = bot_funcs()
        ns["call"] = lambda *a, **k: [self.reply(ns, t + 60)]
        with mock.patch.object(pulse, "cheap", lambda *a, **k: ("", {})):
            ns["classify_reactions"]()
        with mock.patch.object(pulse, "cheap", lambda *a, **k: ("DECLINED", {})):
            ns["classify_reactions"]()
        self.assertTrue(pulse.is_suppressed("rent"))


class TestMemories(Store):
    def test_full_page_of_bot_messages_does_not_stall(self):
        now = time.time()
        ns = bot_funcs()
        snow = ns["time_snowflake"]
        msgs = [{"id": snow(now - 9000 + i), "author": {"id": BOT}, "content": "ping"} for i in range(100)]
        msgs += [{"id": snow(now - 5000 + i), "author": {"id": OWNER}, "content": f"fact {i}"} for i in range(5)]

        def call(method, url, *a, **k):
            after = int(re.search(r"after=(\d+)", url).group(1))
            return [m for m in msgs if int(m["id"]) > after][:100]  # Discord gives the 100 right after `after`
        ns["call"] = call
        ns["subprocess"] = SimpleNamespace(run=lambda *a, **k: SimpleNamespace(stdout="", returncode=0),
                                           TimeoutExpired=subprocess.TimeoutExpired)
        prompts = []
        with mock.patch.object(pulse, "cheap", lambda p, **k: prompts.append(p) or ("[]", {})):
            ns["extract_memories"](now)
            ns["extract_memories"](now)
        self.assertEqual(len(prompts), 1)
        self.assertIn("fact 4", prompts[0])

    def test_long_conversation_is_read_in_full(self):
        now = time.time()
        ns = bot_funcs()
        msgs = [{"id": ns["time_snowflake"](now - 9000 + i), "author": {"id": OWNER},
                 "content": f"fact{i:02d} " + "word " * 70} for i in range(60)]
        ns["call"] = lambda m, url: [m for m in msgs if int(m["id"]) > int(re.search(r"after=(\d+)", url).group(1))]
        ns["subprocess"] = SimpleNamespace(run=lambda *a, **k: SimpleNamespace(stdout="", returncode=0),
                                           TimeoutExpired=subprocess.TimeoutExpired)
        prompts = []
        with mock.patch.object(pulse, "cheap", lambda p, **k: prompts.append(p) or ("[]", {})):
            for _ in range(4):
                ns["extract_memories"](now)
        self.assertEqual([i for i in range(60) if f"fact{i:02d}" not in "".join(prompts)], [])
        self.assertLess(max(map(len, prompts)), 12000 + len(pulse.MEMORY_PROMPT) + 100)


class TestDiskAgent(Store):
    def test_paused_cleanup_does_not_count_as_running(self):
        self.put("disk-clean", enabled=False)
        ran = []
        ns = bot_funcs(DISK_TASK="{mark}{free}{rate}", DISK_LEVELS=[15, 5, 1.5], subprocess=SimpleNamespace(
            run=lambda cmd, **k: ran.append(cmd) or SimpleNamespace(returncode=0)))
        self.assertTrue(ns["start_disk_agent"](1, 4.0, 0))
        self.assertEqual(len(ran), 1)


class TestRunGroup(Store):
    def run_it(self, ids, reply, **extra):
        for i in ids:
            self.put(i)
        ev = {"type": "result", "result": reply, "total_cost_usd": 0.4, "num_turns": 4}
        ns = bot_funcs(**{
            "workflow_message": lambda g, n: "m", "AGENT_TOOLS": "", "AGENT_TOOLS_LITE": "", "WORKFLOW_SYSTEM": "",
            "NAMES": {"m": "p"}, "OWNER_MODE": "m", "OWNER_STYLE": {"m": ""}, "WORKFLOW_EXTRA": "", "GIT_ID": {},
            "standing_rules": lambda: "", "workflow_cmd": lambda *a, **k: [], "WORKFLOW_TIMEOUT": 60,
            "run_budgeted": lambda *a: ([json.dumps(ev)], "", 0, "", 4), "api_failed": lambda t: False,
            "logged_in": False, "finalize_text": lambda t: t, "send_dm": lambda c, t: None, "held_since": {},
            "owner_last_active": time.time, "owner_status": lambda: "online", **extra})
        ws = wf.load()["workflows"]
        ns["run_group"]([{"w": ws[i], "pf_note": "", "tier": "mid", "focus": "", "early": False} for i in ids])

    def test_failed_batch_splits_its_cost(self):
        with mock.patch.object(wf, "retry", lambda *a, **k: False):  # retries used up
            self.run_it(["a", "b"], "boom", api_failed=lambda t: True)
        costs = [w["history"][-1]["usage"]["cost"] for w in wf.load()["workflows"].values()]
        self.assertEqual(costs, [0.2, 0.2])

    def test_text_is_filed_under_a_topic_that_is_not_muted(self):
        pulse.decline("rent", "stop")
        self.run_it(["a"], "exam moved to friday\nTOPIC: rent\nTOPIC: exam\nNOTE: x")
        self.assertEqual(wf.told(1)[-1]["topic"], "exam")

    def test_odd_followup_types_do_not_lose_the_run(self):
        """A crash here leaves the run unrecorded after its text went out, so it runs and texts again every 20s."""
        check = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 7200))
        fu = json.dumps({"key": 7, "question": ["rent paid?"], "check_at": check})
        self.run_it(["a"], f"rent is due\nFOLLOWUP: {fu}\nNOTE: told")
        self.assertEqual(self.wf_get("a")["runs"], 1)

    def wf_get(self, wid):
        return wf.load()["workflows"][wid]


if __name__ == "__main__":
    unittest.main()
