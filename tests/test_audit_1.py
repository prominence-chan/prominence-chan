"""Regression tests for bot.py's shared helpers: REST calls, state files, name caches, message text.
Run: python3 -m unittest tests.test_audit_1   (from the repo root; no network, touches only temp dirs)"""
import ast, http.client, io, json, math, os, re, tempfile, threading, time, types, unittest, urllib.error, urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "bot.py")) as _f:
    TREE = ast.parse(_f.read())


def load(names, **ns):
    """Pull top-level functions and assignments out of bot.py without running it."""
    for node in TREE.body:
        got = ([node.name] if isinstance(node, ast.FunctionDef) else
               [t.id for t in node.targets if isinstance(t, ast.Name)] if isinstance(node, ast.Assign) else [])
        if set(got) & set(names):
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return types.SimpleNamespace(ns=ns, **{n: ns[n] for n in names})


class Call(unittest.TestCase):
    def setUp(self):
        self.slept = []
        clock = types.SimpleNamespace(sleep=self.slept.append)
        self.bot = load(["call"], json=json, urllib=urllib, http=http, time=clock, HEADERS={}, print=lambda *a, **k: None)

    def error(self, body, headers=()):
        return urllib.error.HTTPError("http://x", 429, "slow down", dict(headers), io.BytesIO(body))

    def reply(self, body):
        r = mock.MagicMock()
        r.__enter__.return_value.read.side_effect = body if isinstance(body, Exception) else [body]
        return r

    def test_html_rate_limit_page_waits_and_retries(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=[self.error(b"<html>1015</html>", {"Retry-After": "7"}), self.reply(b'{"id": "1"}')]):
            self.assertEqual(self.bot.call("GET", "http://x/api/v10/a"), {"id": "1"})
        self.assertEqual(self.slept, [7.0])

    def test_reply_cut_off_midway_is_a_network_blip(self):
        with mock.patch("urllib.request.urlopen", side_effect=[self.reply(http.client.IncompleteRead(b"{"))]):
            self.assertIsNone(self.bot.call("GET", "http://x/api/v10/a"))


class SaveJson(unittest.TestCase):
    def test_two_threads_saving_one_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            bot = load(["save_json", "save_failed"], json=json, os=os, time=time, threading=threading,
                       print=lambda *a, **k: None)
            real, results = os.replace, []

            def replace(a, b):  # the other thread saves right between our write and our rename
                with mock.patch("os.replace", real):
                    t = threading.Thread(target=lambda: results.append(bot.save_json(path, ["other"])))
                    t.start()
                    t.join()
                real(a, b)
            with mock.patch("os.replace", replace):
                results.append(bot.save_json(path, ["mine"]))
            self.assertEqual(results, [True, True])
            with open(path) as f:
                self.assertEqual(json.load(f), ["mine"])
            self.assertEqual(os.listdir(d), ["s.json"])

    def test_failed_save_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as d:
            bot = load(["save_json", "save_failed"], json=json, os=os, time=time, threading=threading,
                       print=lambda *a, **k: None)
            with mock.patch("os.replace", side_effect=OSError("disk full")):
                self.assertFalse(bot.save_json(os.path.join(d, "s.json"), []))
            self.assertEqual(os.listdir(d), [])


class Caches(unittest.TestCase):
    def setUp(self):
        self.now, self.answers = 0.0, []
        clock = types.SimpleNamespace(time=lambda: 1e9 + self.now, monotonic=lambda: 30.0 + self.now)
        self.bot = load(["nicknames", "_nicks", "channel_name", "_channel_names", "_channel_retry", "ping_roles", "_my_roles"],
                        time=clock, math=math, call=lambda *a: self.answers.pop(0), PING_ROLES=set(), GUILD="1", BOT_ID="2")

    def test_nicknames_right_after_the_machine_boots(self):  # monotonic counts from boot: 30s here
        self.answers = [[{"user": {"id": "5"}, "nick": "nicky"}]]
        self.assertEqual(self.bot.nicknames("1"), {"5": "nicky"})

    def test_nicknames_retry_soon_after_a_failed_fetch(self):
        self.now, self.answers = 1000, [None, [{"user": {"id": "5"}, "nick": "nicky"}]]
        self.assertEqual(self.bot.nicknames("1"), {})
        self.now += 5
        self.assertEqual(self.bot.nicknames("1"), {})  # not on every message: a failed call blocks for seconds
        self.now += 60
        self.assertEqual(self.bot.nicknames("1"), {"5": "nicky"})

    def test_ping_roles_retry_soon_after_a_failed_fetch(self):
        self.answers = [None, {"roles": ["9"]}]
        self.assertEqual(self.bot.ping_roles(), set())
        self.now += 5
        self.assertEqual(self.bot.ping_roles(), set())
        self.now += 60
        self.assertEqual(self.bot.ping_roles(), {"9"})

    def test_channel_name_failure_is_not_cached(self):
        self.answers = [None, {"name": "general"}]
        self.assertEqual(self.bot.channel_name("7"), "7")
        self.now += 61
        self.assertEqual(self.bot.channel_name("7"), "general")
        self.assertEqual(self.bot.channel_name("7"), "general")


class Text(unittest.TestCase):
    def test_forwarded_embed_and_components_are_readable(self):
        bot = load(["forwarded", "embeds_text", "component_text"])
        self.assertIn("rare card", bot.forwarded({"message_snapshots": [
            {"message": {"content": "", "embeds": [{"title": "rare card"}]}}]}))
        self.assertIn("hello", bot.forwarded({"message_snapshots": [
            {"message": {"content": "", "components": [{"type": 10, "content": "hello"}]}}]}))

    def test_name_starting_with_a_separator(self):  # "" would be "in" every message
        self.assertEqual(load(["NAME_WORDS"], re=re, NAMES={"a": "_fable_", "b": "zed-chan"}).NAME_WORDS,
                         ("fable", "zed"))


if __name__ == "__main__":
    unittest.main()
