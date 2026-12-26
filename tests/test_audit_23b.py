"""Replied-to messages the bot may not read, and extended mutes, in bot.py.
Run: python3 -m unittest tests.test_audit_23b -v   (hermetic: bot.py is never run, only single functions)"""
import ast, os, tempfile, time, unittest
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


def gates(out=(), ignored=()):
    return {"budget_blocked": lambda m: False, "ignored_ids": lambda: set(ignored), "pinged": lambda m: False,
            "opted_out_ids": lambda: set(out)}


def reply(ref_author, content="", asker="5"):
    ref = {"id": "7", "content": content, "author": {"id": ref_author, "username": "u" + ref_author},
           "attachments": [{"filename": "a.png", "url": "https://files.example/a.png", "size": 9}]}
    return {"id": "8", "content": "look", "author": {"id": asker, "username": "u" + asker}, "referenced_message": ref}


class TestRepliedToImages(unittest.TestCase):
    def images(self, m, **kw):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "7-0.jpg"), "w") as f:  # already downloaded, so nothing is fetched
                f.write("x")
            ns = bot_funcs("images_in", "may_quote", "hidden", "opted_out", os=os, time=time, IMAGE_DIR=d,
                           IMAGE_KEEP=3600, IMAGE_MAX_DOWNLOAD=99, is_image=lambda a: True, is_video=lambda a: False,
                           **gates(**kw))
            return len(ns["images_in"]([m]))

    def test_unreadable_authors(self):
        self.assertEqual(self.images(reply("6"), out=["6"]), 0)
        self.assertEqual(self.images(reply("6"), ignored=["6"]), 0)
        self.assertEqual(self.images(reply("6", "? not for the bot")), 0)

    def test_others_and_own_still_work(self):
        self.assertEqual(self.images(reply("6")), 1)
        self.assertEqual(self.images(reply("5"), out=["5"], ignored=["5"]), 1)  # a DM: /optout is about the server


class TestRepliedToQuote(unittest.TestCase):
    def log(self, m, **kw):
        ns = bot_funcs("fmt", "may_quote", "hidden", "opted_out", work_memos=dict, WORK_MEMOS_SHOWN=4, BOT_ID="1",
                       name=lambda m: m["author"]["username"], readable=lambda m: m["content"],
                       embeds_text=lambda m: "", aliases=lambda a: [], is_image=lambda a: True,
                       is_video=lambda a: False, **gates(**kw))
        return ns["fmt"]([m])

    def test_unreadable_messages_are_not_quoted(self):
        for m, kw in ((reply("6", "private words"), {"out": ["6"]}), (reply("6", "private words"), {"ignored": ["6"]}),
                      (reply("6", "? private words"), {})):
            self.assertEqual(self.log(m, **kw), "u5 (replying to u6): look")

    def test_others_are(self):
        self.assertEqual(self.log(reply("6", "hey all")), "u5 (replying to u6: 'hey all'): look")


class TestExtendedMute(unittest.TestCase):
    def test_first_timer_does_not_end_an_extended_mute(self):
        call, timers, now = mock.Mock(return_value={}), [], [1000.0]
        mutes = {}
        ns = bot_funcs("mute_in_channel", "unmute", call=call, CHANNEL="3", SEND_MESSAGES=1 << 11,
                       time=mock.Mock(time=lambda: now[0]), _load_mutes=lambda: dict(mutes),
                       _set_mute=lambda u, e: mutes.update({u: e}) if e else mutes.pop(u, None),
                       threading=mock.Mock(Timer=lambda s, fn, args: timers.append((now[0] + s, fn, args)) or mock.Mock()))
        ns["mute_in_channel"]("7", 60)
        now[0] += 40
        ns["mute_in_channel"]("7", 60)
        lifted = []
        while timers:
            timers.sort(key=lambda t: t[0])
            now[0], fn, args = timers.pop(0)
            fn(*args)
            if "7" not in mutes and not lifted:
                lifted.append(now[0])
        self.assertEqual(lifted, [1100.0])


if __name__ == "__main__":
    unittest.main()
