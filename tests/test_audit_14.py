"""bot.py's fake activity sessions, activity labels and overlay backend, run on stubs (nothing touches the network).
Run: python3 -m unittest tests.test_audit_14"""
import ast, contextlib, io, json, os, random, re, tempfile, threading, time, types, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WANT = {"session_timeline", "take_activity_request", "play_session", "activity_worker", "_uses_browser", "work_label",
        "BotOverlay"}


class Backend:
    pass


class Stop(BaseException):
    """Ends a worker loop from inside a fake clock."""


def load(d, **extra):
    """The slice of bot.py under test, without running the rest (it connects to Discord on import)."""
    ns = {"os": os, "re": re, "json": json, "random": random, "threading": threading, "time": time, "urllib": mock.MagicMock(),
          "config": types.SimpleNamespace(data=lambda n: os.path.join(d, n)),
          "overlay_bridge": types.SimpleNamespace(Backend=Backend), "PLAYING": 0, "LISTENING": 2, "BOT_ID": "1",
          "OVERLAY_MARK": "(overlay)", "OWNER_MAX": 3600, "owner_dm_channel": "5", "overlay_lock": threading.Lock(),
          "overlay_reqs": {}, "overlay_cache": {}, "overlay_label": None, "working": None,
          "overlay_local": types.SimpleNamespace(since=lambda after: []), "overlay_owner_idle": lambda: True,
          "component_text": lambda m: "", "embeds_text": lambda m: "",
          "is_image": lambda a: a.get("content_type", "").startswith("image/")}
    ns.update(extra)
    for node in ast.parse(open(os.path.join(HERE, "bot.py")).read()).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in WANT:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class Clock:
    """Fake time: sleep() advances it; too many looks at it without sleeping means a busy loop."""
    def __init__(self, end, on_sleep=lambda now: None):
        self.now, self.end, self.on_sleep, self.idle = 1000.0, 1000.0 + end, on_sleep, 0
        self.spun = False

    def time(self):
        self.idle += 1
        if self.idle > 500:
            self.spun = True
            raise Stop
        return self.now

    monotonic = time

    def sleep(self, s):
        self.idle = 0
        self.now += s
        self.on_sleep(self.now)
        if self.now >= self.end:
            raise Stop


class TestActivity(unittest.TestCase):
    def run_worker(self, clock, logged_in=True, chance=0, plan=None):
        shown = []
        ns = load(self.d, time=clock, logged_in=logged_in, imitating=None, ACTIVITY_CHANCE=chance,
                  ACTIVITY_EVERY=(7200, 7200), ACTIVITY_PROMPT="", ACTIVITY_PERSONA={"m": ""}, MODE="m", MUSIC_LEANS=["x"],
                  fmt=lambda h: "", recent=lambda n: [], ask=lambda p: json.dumps(plan),
                  set_activity=lambda k, name, state: shown.append((clock.now, name)))
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"ACTIVITY_NOW": "1"}):
            with self.assertRaises(Stop):
                ns["activity_worker"]()
        return shown

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = tmp.name
        self.req = os.path.join(self.d, "activity_now.json")

    def ask_for(self, text):
        with open(self.req, "w") as f:
            f.write(text)

    def test_malformed_request_does_not_spin(self):
        self.ask_for('{"kind": "league"')
        n = []

        def look(*a):
            n.append(1)
            if len(n) > 200:
                raise Stop
        clock = Clock(600)
        with mock.patch.object(json, "load", side_effect=lambda f: (look(), json.loads(f.read()))[1]):
            self.run_worker(clock)
        self.assertLess(len(n), 10)
        self.assertFalse(os.path.exists(self.req))

    def test_request_while_logged_out_waits_without_spinning(self):
        self.ask_for('{"kind": "minecraft"}')
        clock = Clock(600)
        self.run_worker(clock, logged_in=False)
        self.assertFalse(clock.spun)
        self.assertTrue(os.path.exists(self.req))  # kept for after /login

    def test_request_replaces_a_running_session_within_seconds(self):
        done = []

        def on_sleep(now):
            if now >= 1100 and not done:
                done.append(now)
                self.ask_for('{"kind": "music", "tracks": [["a", "b"]]}')
        shown = self.run_worker(Clock(1000, on_sleep), chance=1, plan={"kind": "minecraft"})
        self.assertIn("Minecraft", [n for _, n in shown])
        at = [t for t, n in shown if n == "Spotify"]
        self.assertTrue(at, shown)
        self.assertLess(at[0] - done[0], 30)

    def test_label_for_a_script_that_is_not_utf8(self):
        path = os.path.join(self.d, "old.py")
        with open(path, "wb") as f:
            f.write(b"# caf\xe9\nimport playwright\n")
        ns = load(self.d)
        self.assertEqual(ns["work_label"]({"name": "Bash", "input": {"command": f"python3 {path}"}})[0],
                         "Headless Browser")


class TestOverlay(unittest.TestCase):
    def test_mirrored_question_images_are_not_replies(self):
        # a question with 3 images goes out as 3 DM messages; only the first has the marker text
        rows = [{"id": str(i), "author": {"id": "1"}, "content": "", "attachments": [
            {"url": "u", "filename": f"region-{i}.jpg", "content_type": "image/jpeg"}]} for i in (2, 3)]
        rows += [{"id": "4", "author": {"id": "1"}, "content": "", "attachments": [
            {"url": "chart", "filename": "chart.png", "content_type": "image/png"}]},
            {"id": "5", "author": {"id": "1"}, "content": "answer"}]
        o = load("/nonexistent", call=lambda *a: rows)["BotOverlay"]()
        self.assertEqual([m["id"] for m in o.messages("1")], ["4", "5"])

    def test_failed_fetch_does_not_end_the_request_without_its_answer(self):
        answers = [None, [{"id": "9", "author": {"id": "1"}, "content": "answer"}]]
        ns = load("/nonexistent", call=lambda *a: answers.pop(0))
        ns["overlay_reqs"]["r"] = {"msg_id": "1", "route": "queue", "done": True, "at": time.time(), "local": False}
        o = ns["BotOverlay"]()
        self.assertFalse(o.status("r", "1")["done"])
        got = o.status("r", "1")
        self.assertTrue(got["done"])
        self.assertEqual([m["text"] for m in got["messages"]], ["answer"])

    def test_avatar_survives_a_failed_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.png")
            with open(path, "wb") as f:
                f.write(b"mine")
            os.utime(path, (1, 1))  # past its week
            ns = load(d, call=lambda *a: None)
            ns["urllib"].request.urlopen.return_value.__enter__.return_value.read.return_value = b"default"
            self.assertEqual(ns["BotOverlay"]().avatar(path), b"mine")
            with open(path, "rb") as f:
                self.assertEqual(f.read(), b"mine")


if __name__ == "__main__":
    unittest.main()
