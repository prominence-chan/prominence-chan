"""Unit tests for replying in channels, partner threads and parallel work-mode runs in bot.py.
Run: python3 -m unittest tests.test_audit_11 -v   (hermetic: bot.py is never run, only single functions)"""
import ast, os, re, subprocess, tempfile, threading, unittest, urllib.parse, uuid
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bot_funcs(*names, **ns):
    """Single functions out of bot.py (importing it would connect to Discord)."""
    with open(os.path.join(HERE, "bot.py")) as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class TestLinkify(unittest.TestCase):
    def setUp(self):
        hist = [{"author": {"id": "7", "username": "sam"}}]
        self.link = bot_funcs("linkify_mentions", re=re, BOT_ID="1",
                              channel_history=lambda ch: hist)["linkify_mentions"]

    def test_handle_in_url_is_left_alone(self):
        self.assertEqual(self.link("see https://video.example/@sam/live", "5"), "see https://video.example/@sam/live")

    def test_plain_mentions_still_ping(self):
        self.assertEqual(self.link("@sam/@Sam look at https://a.example @sam `@sam`", "5"),
                         "<@7>/<@7> look at https://a.example <@7> `@sam`")


class TestPartner(unittest.TestCase):
    def test_failed_lookup_is_not_remembered(self):
        call = mock.Mock(side_effect=[None, {"parent_id": "50"}])
        ns = bot_funcs("partner_place", call=call, PARTNER_GUILD="9", PARTNER_CHANNEL="50", PARTNER_WORK={},
                       _partner_places={}, GUEST_CODE={}, GUEST_CHANNELS=set())
        self.assertFalse(ns["partner_place"]("51"))  # a network blip
        self.assertTrue(ns["partner_place"]("51"))
        self.assertTrue(ns["partner_place"]("51"))
        self.assertEqual(call.call_count, 2)  # a real answer is still cached

    def post(self, text):
        call, react = mock.Mock(return_value={"id": "99"}), mock.Mock()
        ns = bot_funcs("post_partner", re=re, call=call, react=react, PARTNER_ID="2", REPLY_MENTIONS={},
                       partner_thread_for=lambda ch, t: ch, linkify_mentions=lambda t, ch: t)
        ns["post_partner"](text, {"id": "3", "channel_id": "51", "author": {"id": "2"}}, "51")
        return call, react

    def test_react_in_backticks(self):
        for text in ("REACT 👍", "`REACT 👍`", "**REACT 👍**"):
            call, react = self.post(text)
            react.assert_called_once_with("51", "3", "👍")
            call.assert_not_called()

    def test_skip_and_react_after_the_mention(self):
        call, react = self.post("<@2> SKIP")
        call.assert_not_called()
        call, react = self.post("<@2> REACT 👍")
        react.assert_called_once_with("51", "3", "👍")
        call.assert_not_called()

    def test_real_answer_is_posted(self):
        call, react = self.post("skip the second run")
        self.assertEqual(call.call_args[0][2]["content"], "<@2> skip the second run")


class TestParallelRuns(unittest.TestCase):
    def test_queued_thread_followup_reacts_in_the_thread(self):
        lock, react, call = threading.Lock(), mock.Mock(), mock.Mock()
        lock.acquire()
        react.side_effect = lambda *a: lock.release()  # the earlier run ends once the wait is marked
        ns = bot_funcs("guest_turn", threading=threading, urllib=urllib, guest_running=0, react=react, call=call,
                       GUEST_CODE={"50": {}}, guest_channel_locks={"50": lock}, _guest_turn=mock.Mock())
        ns["guest_turn"]({"id": "3", "channel_id": "51"}, [], "50", key="51", resume="s")
        react.assert_called_once_with("51", "3", "⏳")
        self.assertIn("/channels/51/messages/3/", call.call_args[0][1])

    def test_side_run_registers_its_own_session(self):
        """A parallel run is a fork: its task must carry the fork's session id, or steers from its thread go to
        the main run (the hook looks for steer_<its own session>.json)."""
        d = tempfile.mkdtemp(prefix="audit_")
        sess = os.path.join(d, "session")
        with open(sess, "w") as f:
            f.write("main-session")
        lock = threading.Lock()
        lock.acquire()  # the main run is going
        start, popen = mock.Mock(), mock.Mock(side_effect=InterruptedError)
        ns = bot_funcs("server_turn", os=os, uuid=uuid, server_lock=lock, SERVER_SESSION_FILE=sess, CHANNEL="5",
                       channel_name=lambda c: "chat", AGENT_TOOLS="", HERE=d, standing_rules=lambda: "",
                       SERVER_SYSTEM="", NAMES={0: "n"}, MODE=0, OWNER_STYLE={0: ""}, MEMO_RULE="", GIT_ID={},
                       hidden=lambda h: False, config=mock.Mock(data=lambda n: os.path.join(d, n)),
                       fmt=lambda c: "", own_reactions=lambda c: "", readable=lambda m: "hi", images_in=lambda m: [],
                       is_image=lambda a: False, setup_news=lambda *a, **k: "", CLAUDE="claude", MODEL="m",
                       STEER_SETTINGS="{}", start_thread_task=start,
                       subprocess=mock.Mock(Popen=popen, PIPE=subprocess.PIPE))
        with self.assertRaises(InterruptedError):
            ns["server_turn"]({"id": "3"}, [])
        cmd, sid = popen.call_args[0][0], start.call_args[0][1]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "main-session")
        self.assertIn("--fork-session", cmd)
        self.assertNotEqual(sid, "main-session")
        self.assertEqual(cmd[cmd.index("--session-id") + 1], sid)


if __name__ == "__main__":
    unittest.main()
