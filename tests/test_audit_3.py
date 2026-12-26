"""Chat-reply decisions in bot.py: who counts as addressing the bot, the gate, SKIP and TIMEOUT parsing.
Functions are pulled out of bot.py without running it; nothing touches the network."""
import ast, os, random, re, subprocess, tempfile, threading, time, unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUIET = "Nobody is talking to you directly, so stay quiet."
FUNCS = {"engagement", "earlier_context", "gate", "_decide", "split_messages", "clip", "take_timeout",
         "snowflake_time", "is_skip", "mentions_word"}


def load(**extra):
    with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    ns = {"re": re, "os": os, "time": time, "random": random, "tempfile": tempfile, "threading": threading,
          "subprocess": subprocess, "BOT_ID": "1", "ADMIN_ID": "2", "GUILD": "9", "CHANNEL": "8", "MODE": "dry texter",
          "NAME_WORDS": ("robin",), "NAMES": {"dry texter": "robin"}, "imitating": None, "QUIET_NUDGE": QUIET,
          "FABLE_BUTT_IN_CHANCE": 0, "ANIME_BUTT_IN_CHANCE": 0, "BUTT_IN_CHANCE": 0,
          "forced": lambda m: (m.get("content") or "").startswith("!"), "fmt": lambda h: "\n".join(m["content"] for m in h),
          "load_admin": lambda: "", "doing_now": lambda: "", "images_in": lambda *a, **k: [], "IMAGES_NOTE": ""}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in FUNCS:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    ns.update(extra)
    return ns


def msg(n, text, who="5", **kw):
    return {"id": str(n << 22), "content": text, "author": {"id": who, "username": f"user{who}"}, **kw}


class TestEngagement(unittest.TestCase):
    def test_bot_inside_another_word_is_not_its_name(self):
        ns = load()
        for text in ("we should both go", "it's at the bottom", "don't bother"):
            m = msg(10, text)
            self.assertEqual(ns["engagement"]([m], [m]), QUIET, text)
        for text in ("is the bot up", "Bot?", "the bots are down", "hey robin"):
            m = msg(10, text)
            self.assertIn("Your name came up", ns["engagement"]([m], [m]), text)

    def test_reply_to_a_message_older_than_the_window(self):
        ns = load()
        m = msg(500, "wait what did you mean", referenced_message=msg(3, "yes", who="1"))
        self.assertIn("replied directly", ns["engagement"]([m], [m]))


class TestGate(unittest.TestCase):
    def test_gates_in_different_chats_keep_their_own_verdict(self):
        written, d = threading.Barrier(2, timeout=5), tempfile.mkdtemp(prefix="gate_test_")

        def run(cmd, input="", **kw):
            word = "REPLY" if "chat-a" in input else "SKIP"
            with turn:
                with open(cmd[cmd.index("--output-last-message") + 1], "w") as f:
                    f.write(word)
            written.wait()  # both wrote before either reads
            return SimpleNamespace(stdout="")
        turn, got = threading.Lock(), {}
        ns = load(subprocess=SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired), CODEX="x", GATE_MODEL="x",
                  GATE="{history}", GATE_PACE={"default": ""}, haiku_word=lambda p: "")
        with mock.patch.object(tempfile, "gettempdir", return_value=d):
            ts = [threading.Thread(target=lambda c=c: got.update({c: ns["gate"]([msg(10, c)], "")})) for c in ("chat-a", "chat-b")]
            [t.start() for t in ts]
            [t.join(10) for t in ts]
        self.assertEqual(got, {"chat-a": True, "chat-b": False})

    def test_new_message_stays_marked_new_when_something_was_posted_after_it(self):
        old, new, after = msg(10, "older"), msg(20, "robin you up?"), msg(30, "a scheduled post", who="1")
        seen = []
        ns = load(gate=lambda history, nudge, count, images: seen.extend(history[-count:]) or False)
        ns["_decide"]([old, new, after], [new])
        self.assertEqual(seen, [new, after])


class TestSkip(unittest.TestCase):
    def decide(self, out):
        same = lambda o, *a: o  # noqa: E731
        ns = load(ask=lambda *a, **k: out, PERSONA="{history}{engagement}", own_reactions=lambda *a: "",
                  current_guild=lambda: "9", text_files=lambda m: "", status_tool=lambda: "", react_tool=lambda: "",
                  TIMEOUT_TOOL="", GAP_TOOL="", CONTEXT_TOOL="", take_gap=same, take_status=same, take_context=same,
                  take_react=same, print=lambda *a, **k: None)
        m = msg(10, "!what about this song")
        return ns["_decide"]([m], [m])

    def test_a_reply_that_starts_with_the_word_skip_is_sent(self):
        for out in ("skip that one", "Skip it lol", "skipping breakfast"):
            self.assertEqual(self.decide(out), [out])

    def test_staying_quiet_still_works(self):
        for out in ("", "SKIP", "skip", "Skip.", "SKIP\nnot for me", "SKIP - they're talking to each other", "`SKIP`"):
            self.assertEqual(self.decide(out), [], out)

    def test_a_trailing_skip_is_never_posted(self):
        self.assertEqual(self.decide("yes\nSKIP"), ["yes"])


class TestTimeoutLine(unittest.TestCase):
    def test_malformed_directive_is_not_posted(self):
        calls = []
        ns = load(call=lambda *a: calls.append(a))
        m = msg(10, "time them out")
        for line in ("TIMEOUT: user5", "TIMEOUT: user5 for a bit"):
            self.assertEqual(ns["take_timeout"](f"bye\n{line}", [m], [m]), "bye")
        self.assertEqual(ns["take_timeout"]("timeout: a history", [m], [m]), "timeout: a history")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
