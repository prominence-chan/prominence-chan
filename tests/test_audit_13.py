"""Emoji/reaction, idea-watch and status-check regressions.
Run: python3 -m unittest tests.test_audit_13 -v   (from the repo root; touches only temp dirs)"""
import ast, json, os, re, subprocess, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "bot.py")) as _f:
    TREE = ast.parse(_f.read())


def load(names, **ns):
    """Top-level functions/assignments out of bot.py without running it (it connects on import)."""
    ns.update({"json": json, "os": os, "re": re, "subprocess": subprocess, "tempfile": tempfile, "time": time})
    for node in TREE.body:
        got = ([node.name] if isinstance(node, ast.FunctionDef) else
               [t.id for t in node.targets if isinstance(t, ast.Name)] if isinstance(node, ast.Assign) else [])
        if set(got) & set(names):
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


def msg(i, who="alice", **kw):
    return {"id": str(i), "author": {"id": "u-" + who, "username": who}, "content": "hi", **kw}


class TestReactions(unittest.TestCase):
    def test_exact_name_beats_newer_prefix_match(self):
        ns = load(["react_target"], name=lambda m: m["author"]["username"], aliases=lambda a: [])
        msgs = [msg(1, "sam"), msg(2, "samantha")]
        self.assertEqual(ns["react_target"]("Sam", msgs)["id"], "1")
        self.assertEqual(ns["react_target"]("saman", msgs)["id"], "2")
        self.assertEqual(ns["react_target"]("sam", msgs[1:])["id"], "2")  # partial names still work

    def test_server_emoji_fetched_soon_after_boot(self):
        ns = load(["_emoji_cache", "server_emoji"], GUILD="g",
                  call=mock.Mock(return_value=[{"name": "pog", "id": "1"}]))
        with mock.patch.object(time, "monotonic", return_value=120.0):  # the machine just started
            self.assertEqual([e["name"] for e in ns["server_emoji"]()], ["pog"])
            ns["server_emoji"]()
        ns["call"].assert_called_once()

    def test_dm_reactions_stay_out_when_guild_unknown(self):
        d = tempfile.mkdtemp(prefix="audit13_")
        log = os.path.join(d, "reactions.jsonl")
        with open(log, "w") as f:
            f.write(json.dumps({"time": time.time(), "channel": "dm", "guild": None, "id": "5",
                                "author": "bob", "text": "a secret", "emoji": "x"}) + "\n")
        ns = load(["own_reactions", "_json_or_none"], REACT_LOG=log, REACTIONS_MAX_AGE=9999,
                  REACTIONS_SHOWN=6, current_guild=lambda: None, channel_name=lambda c: c)
        self.assertNotIn("a secret", ns["own_reactions"]([]))


class TestIdeaWatch(unittest.TestCase):
    def test_bad_gap_line_keeps_the_other_known_ideas(self):
        d = tempfile.mkdtemp(prefix="audit13_")
        gaps = os.path.join(d, "gaps.jsonl")
        with open(gaps, "w") as f:
            f.write("\n" + '{"gap": "torn\n' + '{"kind": "idea"}\n'
                    + json.dumps({"gap": "poll maker", "outcome": "declined"}) + "\n")
        ns = load(["idea_watch", "_json_or_none"], IDEA_WATCH_FILE=os.path.join(d, "w.json"), GAPS_FILE=gaps,
                  IDEA_WATCH="{known_as}{known}{history}", NAMES={"m": "bot"}, MODE="m", NAME_WORDS=["bot"],
                  recent=lambda n: [msg(i) for i in range(1, 9)], fmt=lambda ms: "", images_in=lambda *a, **k: [],
                  CODEX="none", GATE_MODEL="m", IMAGES_NOTE="", save_json=mock.Mock(), take_gap=mock.Mock())
        with mock.patch.object(subprocess, "run", side_effect=OSError) as run:
            ns["idea_watch"]()
        self.assertIn("- poll maker -> declined", run.call_args.kwargs["input"])


class TestStatusCheck(unittest.TestCase):
    def check(self, dm_log, answer):
        log = os.path.join(tempfile.mkdtemp(prefix="audit13_"), "dm_log.jsonl")
        with open(log, "w") as f:
            f.write(dm_log)
        status = {"text": "", "history": [], "checked_id": None, "dm_lines": 0}
        ask = mock.Mock(return_value=answer)
        ns = load(["status_check", "_json_or_none"], status=status, DM_LOG=log, ask=ask, BOT_ID="b",
                  recent=lambda n: [msg(i) for i in range(1, 31)], pinged=lambda m: False, fmt=lambda ms: "",
                  snowflake_time=lambda i: time.time(), STATUS_PROMPT="{stats}", STATUS_STYLE={"m": ""}, MODE="m",
                  clean_status=lambda t: t, set_status=mock.Mock(), save_status=mock.Mock())
        ns["status_check"]()
        return status, ask

    def test_torn_dm_log_line_does_not_block_checks(self):
        status, ask = self.check('{"user": "torn\n' + json.dumps({"user": "u1"}) + "\n", "KEEP")
        self.assertIn("1 DMs answered from 1 people", ask.call_args.args[0])
        self.assertEqual((status["checked_id"], status["dm_lines"]), ("30", 2))

    def test_model_outage_keeps_the_material_for_next_time(self):
        status, _ = self.check(json.dumps({"user": "u1"}) + "\n", "")
        self.assertEqual((status["checked_id"], status["dm_lines"]), (None, 0))


class TestSessionTimeline(unittest.TestCase):
    def test_valorant_overtime_is_won_by_two(self):
        rolls = [0.0, 1.0] * 12 + [0.0] * 5  # 12 - 12, then one side pulls ahead
        rng = mock.Mock(uniform=lambda a, b: a, random=mock.Mock(side_effect=rolls))
        ns = load(["session_timeline"], random=rng, PLAYING=0, LISTENING=2)
        states = [s[2] for s in ns["session_timeline"]({"kind": "valorant", "map": "Bind"})]
        self.assertEqual(states[-2], "Competitive · Bind · 14 - 12")


if __name__ == "__main__":
    unittest.main()
