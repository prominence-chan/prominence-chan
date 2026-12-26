"""bot.py: channel mutes, /imitate cooldown and /collect. Run: python3 -m unittest tests.test_audit_5"""
import ast, json, os, random, re, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_section(start, end, **ns):
    """Run the top-level statements of bot.py from the one naming `start` up to the one naming `end`, on their
    own (importing bot.py connects to Discord)."""
    with open(os.path.join(HERE, "bot.py")) as f:
        src = f.read()
    body = ast.parse(src).body

    def names(node):
        return [getattr(node, "name", None)] + [getattr(t, "id", None) for t in getattr(node, "targets", [])]
    a = next(i for i, n in enumerate(body) if start in names(n))
    b = next(i for i, n in enumerate(body) if end in names(n))
    d = tempfile.mkdtemp(prefix="audit5_")
    ns.update(json=json, os=os, random=random, re=re, time=time,
              config=mock.Mock(data=lambda f: os.path.join(d, f)))
    exec(compile(ast.Module(body[a:b], []), "bot.py", "exec"), ns)
    return ns


class Mutes(unittest.TestCase):
    def setUp(self):
        self.calls, self.answers = [], {}
        self.timers = mock.Mock()

        def call(method, url, body=None, quiet=()):
            self.calls.append((method, body))
            hook = self.answers.get(method, {})
            return hook() if callable(hook) else hook
        self.ns = load_section("IMITATE_COOLDOWN", "run_command", CHANNEL="1", call=call,
                               threading=mock.Mock(Timer=self.timers, Lock=threading.Lock))

    def saved(self):
        return self.ns["_load_mutes"]()

    def test_failed_unmute_is_kept_and_retried(self):
        self.ns["_save_mutes"]({"7": {"until": 0, "before": None}})
        self.answers["DELETE"] = None
        self.ns["unmute"]("7")
        self.assertIn("7", self.saved())
        self.assertTrue(self.timers.called)
        self.answers["DELETE"] = {}
        self.ns["unmute"]("7")
        self.assertEqual(self.saved(), {})

    def test_mute_added_while_another_is_lifted_survives(self):
        self.ns["_save_mutes"]({"7": {"until": 0, "before": None}})

        def meanwhile():
            self.ns["mute_in_channel"]("8", 30)
            return {}
        self.answers["DELETE"] = meanwhile
        self.ns["unmute"]("7")
        self.assertEqual(list(self.saved()), ["8"])

    def test_no_mute_when_old_overwrite_is_unknown(self):
        self.answers["GET"] = None
        self.assertFalse(self.ns["mute_in_channel"]("7", 30))
        self.assertNotIn("PUT", [c[0] for c in self.calls])

    def test_no_cooldown_before_first_use_on_a_fresh_boot(self):
        with mock.patch.object(time, "monotonic", return_value=20.0):
            self.assertEqual(self.ns["cooldown_left"]({}, "7"), 0)
            self.assertEqual(self.ns["cooldown_left"]({"7": 10.0}, "7"), 110)


class Collect(unittest.TestCase):
    def setUp(self):
        def save_json(path, obj):
            with open(path, "w") as f:
                json.dump(obj, f)
        self.ns = load_section("COLLECT_FILE", "one_off", ADMIN_ID="1", save_json=save_json)

    def run_cmd(self, cmd):
        return self.ns["collect_command"]({"author": {"id": "2"}}, cmd)

    def fill(self, entries, **kw):
        self.ns["save_collection"]({"prompt": "p", "by": "2", "started": 0, "entries": entries,
                                    "names": {u: f"user{u}" for u in entries}, **kw})

    def test_split_with_closing_punctuation(self):
        alloc = self.ns["blotto_alloc"]
        self.assertEqual(alloc("10 20 30 20 20."), (10, 20, 30, 20, 20))
        self.assertEqual(alloc("1. 10\n2. 20\n3. 30\n4. 20\n5. 20"), (10, 20, 30, 20, 20))
        self.assertIsNone(alloc("10 20 30 20 19.5"))

    def test_reveal_posts_every_long_entry(self):
        self.fill({str(u): f"<{u}>" + "x" * 900 + f"</{u}>" for u in range(10, 15)})
        out = self.run_cmd("/collect reveal")
        parts = out if isinstance(out, list) else [out]
        for u in range(10, 15):
            self.assertIn(f"</{u}>", "\n".join(parts))
        self.assertTrue(all(len(p) <= 2000 for p in parts))

    def test_reveal_fits_with_many_names(self):
        self.fill({str(u): "hi" for u in range(100, 170)})
        c = self.ns["load_collection"]()
        c["names"] = {u: u + "n" * 29 for u in c["entries"]}
        self.ns["save_collection"](c)
        out = self.run_cmd("/collect reveal")
        parts = out if isinstance(out, list) else [out]
        self.assertTrue(all(len(p) <= 2000 for p in parts))
        self.assertIn("70. hi", "\n".join(parts))

    def test_blotto_reveal_becomes_the_last_round(self):
        self.fill({"3": "old"})
        self.run_cmd("/collect reveal")
        self.fill({"4": "10 20 30 20 20", "5": "20 20 20 20 20"}, game="blotto", prompt="castle game")
        self.run_cmd("/collect reveal")
        out = self.run_cmd("/collect answers")
        out = "\n".join(out) if isinstance(out, list) else out
        self.assertIn("castle game", out)
        self.assertNotIn("old", out)

    def test_reveal_between_two_submissions_stays_closed(self):
        self.fill({"3": "old"})
        self.ns["shown_name"] = lambda a: "user" + a["id"]
        self.ns["send_dm"] = lambda ch, text: self.run_cmd("/collect reveal")
        msgs = [{"author": {"id": "4"}, "content": f"submit {t}"} for t in ("one", "two")]
        rest = self.ns["take_submissions"]("9", msgs)
        self.assertIsNone(self.ns["load_collection"]())
        self.assertEqual(rest, msgs[1:])


if __name__ == "__main__":
    unittest.main()
