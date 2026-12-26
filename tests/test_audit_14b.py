"""bot.py: an overlay answer to a waiting agent, and the anime-mode conversation starter, on stubs (no network).
Run: python3 -m unittest tests.test_audit_14b"""
import ast, contextlib, io, json, os, re, tempfile, threading, time, types, unittest, uuid
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "bot.py")) as f:
    TREE = ast.parse(f.read())


def run(nodes, ns):
    exec(compile(ast.Module(nodes, []), "bot.py", "exec"), ns)


class TestOverlayAnswer(unittest.TestCase):
    def test_asker_cleaning_up_first_does_not_fail_the_send(self):
        with tempfile.TemporaryDirectory() as d:
            ask, answer = os.path.join(d, "ask.json"), os.path.join(d, "answer.json")
            with open(ask, "w") as f:
                f.write("{}")
            ns = {"os": os, "json": json, "time": time, "uuid": uuid, "threading": threading,
                  "config": types.SimpleNamespace(data=lambda n: os.path.join(d, n), OWNER="o"),
                  "overlay_bridge": types.SimpleNamespace(Backend=object),
                  "overlay_local": types.SimpleNamespace(post=lambda *a, **k: "7"),
                  "owner_dm_channel": "5", "overlay_lock": threading.Lock(), "overlay_reqs": {}, "IMAGE_DIR": d,
                  "OVERLAY_NOTE": "", "OVERLAY_NOTE_LOCAL": "", "ADMIN_ID": "2", "ASK_FILE": ask, "ANSWER_FILE": answer,
                  "waiting_question": lambda: "q", "dm_text": lambda m, images=False: m["content"]}
            run([n for n in TREE.body if isinstance(n, ast.ClassDef) and n.name == "BotOverlay"], ns)
            replace = os.replace

            def replace_then_asker(src, dst):  # dm.py takes the answer the moment it lands
                replace(src, dst)
                if dst == answer:
                    os.remove(ask)
            with mock.patch.object(os, "replace", replace_then_asker), contextlib.redirect_stdout(io.StringIO()):
                got = ns["BotOverlay"]().send("yes", [])
            self.assertEqual(got["after"], "7")
            with open(answer) as f:
                self.assertEqual(json.load(f)["id"], "q")


class TestStarter(unittest.TestCase):
    def start(self, out):
        """What the main loop's conversation-starter block posts when the model says `out`."""
        posted = []
        ns = {"re": re, "time": mock.Mock(monotonic=lambda: 100.0, time=lambda: 10000.0),
              "random": mock.Mock(random=lambda: 0.0), "next_starter_roll": 0, "MODE": "anime girl", "logged_in": True,
              "imitating": None, "last_activity": 0, "QUIET_FOR": 900, "STARTER_CHANCE": 0.01, "cleared_at": "0",
              "recent": lambda n: [], "fmt": lambda h: "", "PERSONA": "", "API": "", "typing": lambda: None,
              "ask": lambda p, tagged: out, "clip": lambda t, n: t[:n],
              "call": lambda method, url, body: posted.append(body["content"])}
        run([n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "is_skip"], ns)
        block = [n for loop in TREE.body if isinstance(loop, ast.While) for n in loop.body
                 if isinstance(n, ast.If) and "next_starter_roll" in ast.unparse(n.test)]
        self.assertEqual(len(block), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            run(block, ns)
        return posted

    def test_opener_that_starts_with_the_word_skip_is_sent(self):
        self.assertEqual(self.start("skipping dinner again, anyone else?"), ["skipping dinner again, anyone else?"])

    def test_a_real_skip_stays_quiet(self):
        for out in ("SKIP", "skip.", "SKIP: nothing to say", ""):
            self.assertEqual(self.start(out), [])


if __name__ == "__main__":
    unittest.main()
