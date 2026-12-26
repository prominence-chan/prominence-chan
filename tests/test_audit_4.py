"""Regression tests for bot.py's Gateway loop, message index and /imitate sampling.
Run: python3 -m unittest tests/test_audit_4.py"""
import ast, json, math, os, random, sys, tempfile, threading, time, types, unittest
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
