"""State files next to the chat workers: pending bits, scripted replies and troll strikes survive a full disk,
a malformed file and two runs ending at once. Functions are lifted out of bot.py (importing it starts the bot)."""
import ast, json, os, queue, re, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE = ast.parse(open(os.path.join(HERE, "bot.py")).read())


class Stop(BaseException):
    """Ends a worker's endless loop (it only catches Exception)."""


def lift(*names, **fakes):
    ns = {"json": json, "os": os, "re": re, "time": time, "threading": threading, "save_failed": {},
          "print": lambda *a, **k: None}
    ns.update(fakes)
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class FinishBit(unittest.TestCase):
    BITS = [{"guild": "1", "hint": "a"}, {"guild": "1", "hint": "b"}]

    def finish(self, **fakes):
        path = os.path.join(tempfile.mkdtemp(prefix="audit12b_"), "bits.json")
        with open(path, "w") as f:
            json.dump(self.BITS, f)
        lift("finish_bit", "save_json", BITS_FILE=path, **fakes)["finish_bit"](self.BITS[0])
        with open(path) as f:
            return json.load(f)

    def test_done_bit_is_removed(self):
        self.assertEqual(self.finish(), self.BITS[1:])

    def test_full_disk_keeps_the_bits_and_the_reply(self):
        def dump(obj, f):
            f.write("[{")
            raise OSError(28, "No space left on device")
        self.assertEqual(self.finish(json=types.SimpleNamespace(load=json.load, dump=dump)), self.BITS)


class ScriptedReply(unittest.TestCase):
    def ping(self, text):
        """One owner ping with `text` in the scripted-reply file: (what was posted, was the file taken away)."""
        d = tempfile.mkdtemp(prefix="audit12b_")
        path = os.path.join(d, "next_reply_9.json")
        with open(path, "w") as f:
            f.write(text)
        m = {"id": "11", "channel_id": "9", "content": "hey", "author": {"id": "2"}}
        feed, sent = [m], []

        def get():
            if not feed:
                raise Stop
            return feed.pop()

        def call(method, url, body=None, **k):
            sent.append(body["content"])
            return {"id": "12"}
        ns = lift("elsewhere_worker", elsewhere_queue=types.SimpleNamespace(get=get), GUILD="1", ADMIN_ID="2",
                  here=types.SimpleNamespace(), channel_history=lambda c: [m], call=call, REPLY_MENTIONS={},
                  config=types.SimpleNamespace(data=lambda n: os.path.join(d, n)), typing=lambda *a: None,
                  time=types.SimpleNamespace(sleep=lambda s: None), log_work=lambda *a: None, GUEST_CODE={},
                  GUEST_CHANNELS=set(), task_request=lambda *a, **k: False, earlier_context=lambda *a, **k: "",
                  pending_bit=lambda *a: None, decide=lambda *a: ["usual"], flush_note=lambda *a: None,
                  channel_name=str, name=lambda m: "x")
        with self.assertRaises(Stop):
            ns["elsewhere_worker"]()
        return sent, not os.path.exists(path)

    def test_good_script_is_posted(self):
        self.assertEqual(self.ping('{"replies": ["one", "two"]}'), (["one", "two"], True))

    def test_malformed_script_is_set_aside_and_the_ping_answered(self):
        for bad in ('{"replies": ["one"', '["one"]', '{"memo": "x"}', '{"replies": "one"}', '{"replies": [1]}'):
            with self.subTest(bad):
                self.assertEqual(self.ping(bad), (["usual"], True))


class TrollCount(unittest.TestCase):
    def test_two_runs_ending_at_once_both_count(self):
        path = os.path.join(tempfile.mkdtemp(prefix="audit12b_"), "strikes.json")
        both = threading.Barrier(2)
        ns = lift("troll_count", "troll_state", "save_json", TROLL_FILE=path, TROLL_LIMIT=3,
                  TROLL_DECAY_SECONDS=14400, TROLL_MUTE_SECONDS=10800, troll_lock=threading.Lock())
        read = ns["troll_state"]

        def slow_read():  # holds a reader until the other one has read too, if nothing keeps it out
            st = read()
            try:
                both.wait(0.2)
            except threading.BrokenBarrierError:
                pass
            return st
        ns["troll_state"] = slow_read
        runs = [threading.Thread(target=ns["troll_count"], args=(u, True)) for u in ("50", "51")]
        for t in runs:
            t.start()
        for t in runs:
            t.join()
        self.assertEqual(sorted(read()), ["50", "51"])


if __name__ == "__main__":
    unittest.main()
