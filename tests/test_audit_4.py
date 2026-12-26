"""Regression tests for bot.py's Gateway loop, message index and /imitate sampling.
Run: python3 -m unittest tests/test_audit_4.py"""
import ast, json, math, os, random, re, sys, tempfile, threading, time, types, unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(names, **ns):
    """Pull top-level functions, classes and constants out of bot.py without running it."""
    with open(os.path.join(HERE, "bot.py")) as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        targets = [getattr(t, "id", None) for t in node.targets] if isinstance(node, ast.Assign) else []
        if getattr(node, "name", None) in names or set(targets) & set(names):
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class Stop(BaseException):
    """Ends one of the bot's endless loops from inside a stub."""


def msg(i, author="u1", text="hey"):
    return {"id": str(i), "author": {"id": author}, "content": text}


class TestIndex(unittest.TestCase):
    def make(self, history, passes=1, fail=(), channels=None, opted_out=()):
        """An Index over `history` {channel: [messages]}, crawled `passes` times."""
        self.calls, self.passes = 0, passes
        self.history = history

        def call(method, url):
            if url.endswith("/channels"):
                return channels() if channels else [{"id": c, "type": 0} for c in self.history]
            self.calls += 1
            if self.calls in fail:
                return None
            cid = url.split("/channels/")[1].split("/")[0]
            ms = sorted(self.history[cid], key=lambda m: -int(m["id"]))
            if "&after=" in url:
                return [m for m in ms if int(m["id"]) > int(url.split("&after=")[1])][-2:]
            if "&before=" in url:
                ms = [m for m in ms if int(m["id"]) < int(url.split("&before=")[1])]
            return ms[:2]

        def sleep(s):
            if s >= 5:
                self.passes -= 1
                self.on_pass()
                if self.passes <= 0:
                    raise Stop

        ns = load({"Index", "VIEW_CHANNEL"}, threading=threading, json=json, os=os, call=call, GUILD="g",
                  INDEX_FILE=os.path.join(tempfile.mkdtemp(prefix="idx_"), "i.json"), hidden=lambda m: False,
                  opted_out_ids=lambda: set(opted_out), time=types.SimpleNamespace(sleep=sleep))
        return ns["Index"]()

    def on_pass(self):
        pass

    def crawl(self, index):
        with self.assertRaises(Stop):
            index.crawl()
        return set(index.data["messages"])

    def test_channel_empty_at_first_is_picked_up_later(self):
        index = self.make({"c": []}, passes=2)
        self.on_pass = lambda: self.history["c"].extend(msg(i) for i in (1, 2, 3, 4, 5))
        self.assertEqual(self.crawl(index), {"1", "2", "3", "4", "5"})

    def test_scattered_blips_dont_end_the_backfill(self):
        index = self.make({"c": [msg(i) for i in range(1, 13)]}, passes=6, fail={2, 5, 8})
        self.assertEqual(len(self.crawl(index)), 12)

    def test_channel_gone_private_is_dropped(self):
        shut = {"id": "a", "type": 0, "permission_overwrites": [{"id": "g", "deny": str(1 << 10)}]}
        lists = [[{"id": "a", "type": 0}, {"id": "b", "type": 0}], [shut, {"id": "b", "type": 0}]]
        index = self.make({"a": [msg(1)], "b": [msg(2)]}, passes=2, channels=lambda: lists.pop(0))
        self.assertEqual(self.crawl(index), {"2"})

    def test_failed_channel_list_drops_nothing(self):
        lists = [[{"id": "a", "type": 0}], None]
        index = self.make({"a": [msg(1)]}, passes=2, channels=lambda: lists.pop(0))
        self.assertEqual(self.crawl(index), {"1"})

    def test_opted_out_is_not_indexed_or_sampled(self):
        index = self.make({}, opted_out={"u2"})
        index.data["messages"]["1"] = ["1", "c", "u2", "from before they opted out"]
        index.add("c", [msg(2, "u2"), msg(3)])
        self.assertNotIn("2", index.data["messages"])
        self.assertIn("3", index.data["messages"])
        self.assertEqual(index.by_author("u2"), [])


class TestSamples(unittest.TestCase):
    def setUp(self):
        self.ns = load({"pick_samples", "usable", "snowflake_time", "SAMPLE_COUNT", "SAMPLE_MAX_LEN",
                        "HALF_LIFE_DAYS", "CONVO_GAP_MIN", "PER_CONVO_MAX"}, time=time, random=random, math=math)

    def msgs(self, n, days_ago, text="m{}"):
        start = time.time() - days_ago * 86400
        return [[str(int((start + i * 3600) * 1000 - 1420070400000) << 22), "c", "u", text.format(i)] for i in range(n)]

    def test_old_messages_are_still_sampled_at_random(self):
        ms = self.msgs(600, 400)
        random.seed(1)
        a = self.ns["pick_samples"](ms)
        b = self.ns["pick_samples"](ms)
        self.assertEqual(len(a), 200)
        self.assertNotEqual(a, b)

    def test_only_long_messages(self):
        got = self.ns["pick_samples"](self.msgs(250, 20, "{} " + "x" * 250))
        self.assertEqual(len(got), 200)
        self.assertLessEqual(max(map(len, got)), 300)


class TestControlTraffic(unittest.TestCase):
    def setUp(self):
        self.f = load({"control_traffic", "ADMIN_COMMANDS", "IMITATE_OUTPUT", "ADMIN_MARK"}, BOT_ID="bot")["control_traffic"]

    def test_ordinary_replies_stay_visible(self):
        for text in ("i switched to linux last year", "still learning from my mistakes", "it booted in 4 seconds"):
            self.assertFalse(self.f(msg(1, "bot", text)), text)

    def test_command_output_is_still_hidden(self):
        for text in ("```\n✻ switched to dry texter mode · now x\n```", "```\n✻ x is online · booted in y mode\n```",
                     "```\n⎿ Found 9 messages from x, learning from 9\n  Now talking as x.\n```", "```\n⚙ x is now an admin\n```"):
            self.assertTrue(self.f(msg(1, "bot", text)), text)


class TestFindUser(unittest.TestCase):
    def test_bare_at_sign_matches_nobody(self):
        """"/op @" must not make whoever spoke first in the last 100 messages an admin."""
        ns = load({"find_user"}, re=re, urllib=urllib, GUILD="g", call=lambda *a: None,
                  recent=lambda n: [{"author": {"id": "u1", "username": "someone"}}])
        self.assertIsNone(ns["find_user"]("@"))
        self.assertEqual(ns["find_user"]("@some")["id"], "u1")


class TestGateway(unittest.TestCase):
    def run_gateway(self, events, presence_file=None):
        """stay_online over a scripted connection whose clock moves 0.05s a frame. Returns what it sent."""
        clock, sent, events = [100.0], [], iter(events)

        class WS:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def send(self, raw): sent.append(json.loads(raw))
            def recv(self, timeout=None):
                clock[0] += 0.05
                try:
                    return json.dumps(next(events))
                except StopIteration:
                    raise Stop from None

        client = types.ModuleType("websockets.sync.client")
        client.connect = lambda *a, **k: WS()
        fake_time = types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 5000.0, strftime=time.strftime,
                                          localtime=time.localtime, sleep=mock.Mock(side_effect=Stop))
        ns = load({"stay_online", "owner_presence_seen", "owner_presence_text"}, json=json, random=random, threading=threading,
                  os=os, time=fake_time, gateway=[None], gateway_heard=[0.0], presence=lambda: {}, presence_refused=[False],
                  TOKEN="t", GUILDS=1, GUILD_PRESENCES=2, GUILD_MESSAGES=4, DIRECT_MESSAGES=8, MESSAGE_CONTENT=16,
                  ADMIN_ID="own", OWNER_CAP="Owner", owner_presence_lock=threading.Lock(), OWNER_PRESENCE_FILE=presence_file,
                  save_json=lambda p, d: open(p, "w").write(json.dumps(d)) and None)
        mods = {"websockets": types.ModuleType("websockets"), "websockets.sync": types.ModuleType("websockets.sync"),
                "websockets.sync.client": client}
        with mock.patch.dict(sys.modules, mods), self.assertRaises(Stop):
            ns["stay_online"]()
        return sent

    HELLO = {"op": 10, "d": {"heartbeat_interval": 1000}}

    def test_heartbeat_goes_out_under_constant_traffic(self):
        sent = self.run_gateway([self.HELLO] + [{"op": 0, "t": "TYPING_START", "s": i, "d": {}} for i in range(1, 101)])
        self.assertGreaterEqual(sum(s["op"] == 1 for s in sent), 3)

    def presence_after(self, *guilds):
        path = os.path.join(tempfile.mkdtemp(prefix="pres_"), "p.json")
        with open(path, "w") as f:
            json.dump({"status": "online", "since": 1000, "last_active": 1000, "history": []}, f)
        ready = {"op": 0, "t": "READY", "s": 1, "d": {"guilds": [{"id": "g1"}, {"id": "g2"}]}}
        self.run_gateway([self.HELLO, ready] + [{"op": 0, "t": "GUILD_CREATE", "s": 2, "d": {"id": g, "presences": p}}
                                                for g, p in guilds], path)
        with open(path) as f:
            return json.load(f)["status"]

    def test_owner_who_left_while_disconnected_reads_offline(self):
        self.assertEqual(self.presence_after(("g1", []), ("g2", [])), "offline")

    def test_owner_online_in_any_server_stays_online(self):
        here = [{"user": {"id": "own"}, "status": "idle"}]
        self.assertEqual(self.presence_after(("g1", here), ("g2", [])), "idle")
        self.assertEqual(self.presence_after(("g1", [])), "online")  # not every server has reported yet


if __name__ == "__main__":
    unittest.main()
