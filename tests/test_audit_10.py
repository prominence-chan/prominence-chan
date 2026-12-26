"""Work-mode gate and task-thread bookkeeping in bot.py (functions pulled out via ast; no network, no agents)."""
import ast, json, os, queue, re, subprocess, tempfile, threading, time, types, unittest, uuid

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "bot.py")) as _f:
    TREE = ast.parse(_f.read())


def load(names, **ns):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


def msg(i, text="hi", **kw):
    return {"id": str(i), "channel_id": "50", "content": text, "author": {"id": "7"}, **kw}


class FakeThread:
    """Collects thread starts so a test decides when they run."""
    started = []

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        FakeThread.started.append(self)


class TestTaskGate(unittest.TestCase):
    def gate(self, run, haiku=lambda p: "TASK"):
        sub = types.SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)
        return load({"task_request"}, imitating=None, ADMIN_ID="1", task_checked=set(), re=re, os=os, tempfile=tempfile,
                    subprocess=sub, CODEX="codex", GATE_MODEL="m", GUEST_CODE={"50": {}}, haiku_word=haiku,
                    TASK_GATE="casual {owner} {history}\n\nAnswer with", name=lambda m: "x", bang=lambda m: False,
                    TASK_GATE_WORK="work {owner} {history}\n\nAnswer with",
                    fmt=lambda h: h[-1]["content"], print=lambda *a, **k: None)

    def test_fallback_keeps_the_work_channel_gate(self):
        def down(*a, **k):
            raise OSError("no codex")
        asked = []
        g = self.gate(down, lambda p: asked.append(p) or "TASK")
        g["task_request"](msg(1), [msg(1)], need_bang=False)
        g["task_request"](msg(2, channel_id="60"), [msg(2)], need_bang=False)
        self.assertEqual([p.split()[0] for p in asked], ["work", "casual"])

    def test_concurrent_gates_keep_their_own_verdicts(self):
        """#general and the other channels classify from different threads at once."""
        inner = []

        def run(cmd, input, **k):
            with open(cmd[cmd.index("--output-last-message") + 1], "w") as f:
                f.write("TASK" if "do it" in input else "CHAT")
            if "do it" in input:  # the other thread's gate runs before this one reads its answer
                inner.append(g["task_request"](msg(4, "lol"), [msg(4, "lol")], need_bang=False))
        g = self.gate(run)
        self.assertTrue(g["task_request"](msg(3, "do it"), [msg(3, "do it")], need_bang=False))
        self.assertEqual(inner, [False])


class TestTaskThreads(unittest.TestCase):
    def setUp(self):
        FakeThread.started = []
        self.d = tempfile.mkdtemp(prefix="audit10_")
        self.server = {}  # (channel, message id) -> message, what Discord would return
        self.elsewhere = queue.Queue()

        def call(method, url, *a, **k):
            m = re.search(r"/channels/(\d+)/messages/(\d+)$", url)
            return self.server.get(m.groups()) if m else None

        def save(path, obj):
            with open(path, "w") as f:
                json.dump(obj, f)
        self.b = load({"running_tasks", "steer_running", "start_thread_task", "thread_steer", "thread_followup",
                       "finish_thread_task", "in_guild"},
                      task_turns=set(), json=json, os=os, time=time, uuid=uuid, call=call, save_json=save,
                      threading=types.SimpleNamespace(Thread=FakeThread), thread_lock=threading.Lock(),
                      dm_lock=threading.Lock(), thread_tasks={}, save_thread_tasks=lambda: None,
                      config=types.SimpleNamespace(data=lambda n: os.path.join(self.d, n)),
                      here=types.SimpleNamespace(guild="9"), GUILD="9", ADMIN_ID="1",
                      readable=lambda m: m.get("content") or "", name=lambda m: "x", hidden=lambda m: False,
                      pinged=lambda m: False, opted_out=lambda m: m["author"]["id"] == "out",
                      troll_muted=lambda i: i == "troll", GUEST_CODE={"50": {"roles": {"r1"}}}, react=lambda *a: None, channel_history=lambda c: [],
                      elsewhere_queue=self.elsewhere, print=lambda *a, **k: None)

    def test_chained_followup_stays_running(self):
        """A steer the follow-up missed starts another one; the first ending must not mark that one as done."""
        b = self.b
        late = msg(102, "also this", channel_id="100", member={"roles": ["r1"]})
        self.server[("100", "102")] = late

        def turn(m, history, channel, key, resume):
            b["start_thread_task"](key, resume, channel, "guest")
            if m["id"] == "101":
                self.assertTrue(b["thread_steer"](late))
            b["finish_thread_task"](key)
        b["guest_turn"] = turn
        b["thread_tasks"]["100"] = {"sid": "s", "channel": "50", "kind": "guest", "guild": "9", "running": False}
        self.assertTrue(b["thread_steer"](msg(101, "go on", channel_id="100", member={"roles": ["r1"]})))
        first = FakeThread.started.pop()
        first.target(*first.args)
        self.assertEqual(len(FakeThread.started), 1)
        self.assertTrue(b["thread_tasks"]["100"]["running"])
        second = FakeThread.started.pop()
        second.target(*second.args)
        self.assertFalse(b["thread_tasks"]["100"]["running"])

    def test_followup_that_never_starts_is_released(self):
        b = self.b
        b["guest_turn"] = lambda *a: None  # e.g. turned down as busy
        b["thread_tasks"]["100"] = {"sid": "s", "channel": "50", "kind": "guest", "guild": "9", "running": False}
        b["thread_steer"](msg(101, "go on", channel_id="100", member={"roles": ["r1"]}))
        t = FakeThread.started.pop()
        t.target(*t.args)
        self.assertFalse(b["thread_tasks"]["100"]["running"])

    def test_channel_steer_the_run_missed_is_requeued(self):
        """Steers from the parent channel aren't in the task's thread, so looking them up there finds nothing."""
        b = self.b
        b["start_thread_task"]("100", "s", "50", "guest")
        late = msg(103, "use the other file", guild_id="9")
        self.server[("50", "103")] = late
        self.assertTrue(b["steer_running"](late, "50"))
        b["finish_thread_task"]("100")
        self.assertEqual(self.elsewhere.get_nowait(), late)


    def test_thread_keeps_the_channels_rules(self):
        """People who opted out, are muted for trolling, or lack the channel's role can't work the bot from a thread."""
        b = self.b
        for running in (True, False):
            b["thread_tasks"]["100"] = {"sid": "s", "channel": "50", "kind": "guest", "guild": "9", "running": running}
            for who, roles in (("out", ["r1"]), ("troll", ["r1"]), ("8", [])):
                m = msg(110, "do more", channel_id="100", member={"roles": roles}, author={"id": who})
                self.assertFalse(b["thread_steer"](m), (who, running))
            self.assertTrue(b["thread_steer"](msg(111, "x", channel_id="100", author={"id": "1"})))

    def test_missed_thread_steer_needs_no_second_role_check(self):
        """Discord's REST copy of a message has no member roles; it was already let in when it was sent."""
        b = self.b
        b["start_thread_task"]("100", "s", "50", "guest")
        late = msg(112, "and this", channel_id="100")
        self.server[("100", "112")] = late
        self.assertTrue(b["thread_steer"](dict(late, member={"roles": ["r1"]})))
        b["finish_thread_task"]("100")
        self.assertEqual(len(FakeThread.started), 1)

    def test_crashed_turn_isnt_running_forever(self):
        """Otherwise every later message in the channel or thread is "handed" to a run that doesn't exist."""
        b = self.b

        def turn(m, history, channel):
            b["start_thread_task"](m["id"], "s", channel, "guest")
            raise FileNotFoundError("agent")
        with self.assertRaises(FileNotFoundError):
            b["in_guild"]("9", turn, msg(120), [], "50")
        self.assertEqual(b["running_tasks"]("50"), [])

    def test_restart_waits_for_the_reply_to_be_posted(self):
        """The agent has exited but its answer is still being reworded and sent."""
        class Stop(BaseException):
            pass

        path = os.path.join(self.d, "restart.json")
        with open(path, "w") as f:
            f.write("{}")
        exits, naps = [], []

        def sleep(s):
            naps.append(s)
            if len(naps) % 2 == 0:
                raise Stop

        def leave(code):
            exits.append(code)
            raise Stop
        fake_os = types.SimpleNamespace(environ={"PROMINENCE_SUPERVISED": "1"}, path=os.path, replace=os.replace, _exit=leave)
        w = load({"restart_watcher"}, os=fake_os, time=types.SimpleNamespace(sleep=sleep), json=json, dm_lock=threading.Lock(),
                 dm_busy=None, dm_pending={}, owner_proc=None, side_procs=set(), workflow_proc=None, workflow_wrapup=False,
                 server_proc=None, guest_running=0, ASK_FILE=path + ".ask", RESTART_FILE=path, TRIAL_FILE=path + ".trial",
                 gateway=[None], task_turns=self.b["task_turns"], print=lambda *a, **k: None)

        def check():
            naps.clear()
            with self.assertRaises(Stop):
                w["restart_watcher"]()
        self.b["in_guild"]("9", lambda m: check(), msg(121))
        self.assertEqual(exits, [])
        check()
        self.assertEqual(exits, [75])


class TestBang(unittest.TestCase):
    def test_bang_after_any_ping_of_the_bot(self):
        b = load({"bang"}, re=re, BOT_ID="5", ping_roles=lambda: {"6"})["bang"]
        for text, want in (("!go", True), ("<@5> !go", True), ("<@!5> !go", True), ("<@&6> !go", True),
                           ("<@&8> !go", False), ("<@8> !go", False), ("<@&6> go", False)):
            self.assertEqual(b(msg(1, text)), want, text)


if __name__ == "__main__":
    unittest.main()
