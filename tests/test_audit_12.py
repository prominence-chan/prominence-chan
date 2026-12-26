"""Summons outside the main channel: catch-up, the partner and passive workers, guest runs, status text.
bot.py starts the bot when imported, so single functions are lifted out of it and run with fakes."""
import ast, os, queue, random, re, subprocess, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE = ast.parse(open(os.path.join(HERE, "bot.py")).read())
BOT, OWNER, PARTNER = "1", "2", "3"


class Stop(BaseException):
    """Ends a worker's endless loop (they only catch Exception)."""


def lift(*names, **fakes):
    ns = {"BOT_ID": BOT, "ADMIN_ID": OWNER, "re": re, "time": time, "threading": threading, "queue": queue,
          "random": random, "print": lambda *a, **k: None, "here": types.SimpleNamespace(guild=None)}
    ns.update(fakes)
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


def msg(i, author="50", content="hi", **kw):
    return dict({"id": str(i), "channel_id": "9", "content": content, "author": author if isinstance(author, dict) else {"id": author}}, **kw)


class Clock:
    """time, without waiting: sleep just moves it on."""
    def __init__(self):
        self.now = 1_800_000_000.0

    def time(self):
        return self.now

    monotonic = time

    def sleep(self, s):
        self.now += s


class SyncThread:
    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


SYNC = types.SimpleNamespace(Thread=SyncThread)


class Feed:
    """A queue that hands out the given groups of messages, a quiet spell after each, then ends the worker."""
    def __init__(self, clock, *groups):
        self.clock, self.groups = clock, [list(g) for g in groups]

    def get(self, timeout=None):
        if not self.groups:
            raise Stop
        if not self.groups[0]:
            self.groups.pop(0)
            self.clock.sleep(1000)
            raise queue.Empty
        return self.groups[0].pop(0)

    get_nowait = get

    def empty(self):
        return not self.groups or not self.groups[0]


class CleanStatus(unittest.TestCase):
    def test_animated_emoji_and_command_mentions_are_rejected(self):
        clean = lift("clean_status")["clean_status"]
        self.assertIsNone(clean("vibing <a:dance:123>"))  # shows up as raw text in a status
        self.assertIsNone(clean("try </help:123>"))
        self.assertEqual(clean("i <3 naps"), "i <3 naps")


class PartnerWorker(unittest.TestCase):
    def turns(self, *groups):
        clock, got = Clock(), []
        ns = lift("partner_worker", time=clock, threading=SYNC, partner_queue=Feed(clock, *groups),
                  PARTNER_ID=PARTNER, PARTNER_BOT_TURN_CAP=2, partner_place=lambda c: True, name=lambda m: "x",
                  hidden=lambda m: m["content"].startswith("?"), channel_history=lambda c: [],
                  in_guild=lambda g, fn, m, h, c: got.append(m["id"]), server_turn=None, guest_turn=None)
        with self.assertRaises(Stop):
            ns["partner_worker"]()
        return got

    def test_ignored_last_message_does_not_drop_the_request_before_it(self):
        other_bot = msg(12, {"id": "77", "bot": True})
        self.assertEqual(self.turns([msg(11), msg(13, content="?aside")]), ["11"])
        self.assertEqual(self.turns([msg(11), other_bot]), ["11"])
        self.assertEqual(self.turns([other_bot]), [])

    def test_human_in_the_same_batch_resets_the_loop_guard(self):
        def p(i):
            return msg(i, author={"id": PARTNER, "bot": True})
        self.assertEqual(self.turns([p(1)], [p(2)], [p(3)]), ["1", "2"])
        self.assertEqual(self.turns([p(1)], [p(2)], [msg(3), p(4)]), ["1", "2", "4"])


class PassiveWorker(unittest.TestCase):
    def run_worker(self, groups, history, muted=(), code=None, work=False):
        clock, seen, turns = Clock(), [], []

        def decide(h, new, earlier):
            seen.append([m["id"] for m in new])
            return []
        ns = lift("passive_worker", time=clock, threading=SYNC, passive_queues={"9": Feed(clock, *groups)},
                  REPLY_EVERY=60, logged_in=True, imitating=None, forced=lambda m: m["content"].startswith("!"),
                  bang=lambda m: m["content"].startswith("!"), pinged=lambda m: False,
                  channel_history=lambda c: list(history), GUEST_CODE=code or {},
                  task_request=lambda m, h, need_bang=True: work, troll_muted=lambda u: u in muted,
                  in_guild=lambda g, fn, m, h, c: turns.append(m["id"]), server_turn=None, guest_turn=None,
                  typing=lambda c: None, decide=decide, earlier_context=lambda *a, **k: "",
                  reply_target=lambda new, h: new[-1], flush_note=lambda *a: None, channel_name=str,
                  name=lambda m: "x")
        with self.assertRaises(Stop):
            ns["passive_worker"]("9")
        return seen, turns

    def test_message_already_read_from_history_is_not_handled_twice(self):
        a, b = msg(11, content="!a"), msg(12, content="!b")
        # b lands while a is being handled: it's in the fetched history and still waiting in the queue
        self.assertEqual(self.run_worker([[a], [b]], [a, b])[0], [["11"], ["12"]])

    def test_own_messages_are_not_new(self):
        a = msg(11)
        self.assertEqual(self.run_worker([[a]], [a, msg(12, BOT)])[0], [["11"]])

    def test_troll_mute_and_roles_hold(self):
        a = msg(11, content="!do it")
        self.assertEqual(self.run_worker([[a]], [a], muted={"50"}, code={"9": {}}, work=True), ([], []))
        roles = {"9": {"roles": {"7"}}}
        self.assertEqual(self.run_worker([[a]], [a], code=roles, work=True), ([["11"]], []))
        member = dict(a, member={"roles": ["7"]})  # only the Gateway's copy says who has which role
        self.assertEqual(self.run_worker([[member]], [a], code=roles, work=True)[1], ["11"])


class CatchUp(unittest.TestCase):
    def catch_up(self, logged_in=True):
        clock, q, asked = Clock(), queue.Queue(), []
        m = msg((int(clock.now * 1000) - 1420070400000) << 22, content="!fix it")

        def call(method, url, body=None, **k):
            asked.append(url)
            if "/messages" in url:
                return [dict(m)]
            if "/members/" in url:
                return {"roles": ["7"]} if "/guilds/200/" in url else None
            return {"guild_id": "200"}
        ns = lift("catch_up_summons", time=clock, _catch_up_at=[0.0], GUEST_CHANNELS={"9"}, GUILD="100", call=call,
                  summons_seen=set(), hidden=lambda m: False, opted_out=lambda m: False, pinged=lambda m: False,
                  bang=lambda m: True, name=lambda m: "x", channel_name=str, elsewhere_queue=q, logged_in=logged_in)
        ns["catch_up_summons"]()
        return list(q.queue)

    def test_summons_in_another_server_keeps_its_own_server_and_roles(self):
        [m] = self.catch_up()
        self.assertEqual((m["guild_id"], m["member"]["roles"]), ("200", ["7"]))

    def test_nothing_while_logged_out(self):
        self.assertEqual(self.catch_up(logged_in=False), [])


class GuestTurn(unittest.TestCase):
    def test_run_that_cannot_start_is_answered_and_finished(self):
        said, finished = [], []

        def run(*a, **k):
            raise FileNotFoundError("claude")
        idle = types.SimpleNamespace(tool=lambda b: None, finish=lambda: None)
        blank = {k: (lambda *a, **k: "") for k in (
            "fmt", "own_reactions", "readable", "text_files", "revoice_public", "log_work", "start_thread_task",
            "react", "typing")}
        ns = lift("_guest_turn", **blank, subprocess=types.SimpleNamespace(
            run=run, TimeoutExpired=subprocess.TimeoutExpired), guest_lock=threading.Lock(),
            guest_runs={"times": [], "last": {}}, GUEST_CODE={}, GUEST_COOLDOWN=0, GUEST_DAILY=9, GUEST_SYSTEM="",
            NAMES={"x": "x"}, MODE="x", MEMO_RULE="", CLAUDE="claude", MODEL="m", STEER_SETTINGS="{}",
            GUEST_TIMEOUT=5, uuid=__import__("uuid"), tempfile=tempfile, images_in=lambda *a, **k: [],
            threading=types.SimpleNamespace(Event=threading.Event, Timer=lambda *a: types.SimpleNamespace(
                start=lambda: None)), TurnPresence=lambda *a: idle, guest_running=0, name=lambda m: "x",
            channel_name=str, refused_by_api=lambda o: False, api_failed=lambda o: False,
            take_memo=lambda o: (o, ""), partner_place=lambda c: False,
            post_general=lambda text, *a: said.append(text), finish_thread_task=finished.append)
        ns["_guest_turn"](msg(11), [], "9")
        self.assertEqual((said, finished, ns["guest_running"]), (["couldnt do that one"], ["11"], 0))


if __name__ == "__main__":
    unittest.main()
