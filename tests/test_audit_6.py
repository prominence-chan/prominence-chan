"""Regression tests for bot.py's DM helpers: splitting, reading attachments, staying quiet, the steer hook command.
Run: python3 -m unittest tests.test_audit_6   (no network, temp dirs only)"""
import ast, json, os, re, shlex, tempfile, types, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pull(names, **ns):
    """Top-level functions and constants out of bot.py without running it (it connects to Discord on import)."""
    with open(os.path.join(HERE, "bot.py")) as f:
        tree = ast.parse(f.read())
    ns = {"re": re, "os": os, "json": json, "shlex": shlex, **ns}
    for node in tree.body:
        if (isinstance(node, ast.FunctionDef) and node.name in names) or (
                isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in names):
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class TestDmParts(unittest.TestCase):
    def setUp(self):
        self.parts = pull({"dm_parts"})["dm_parts"]

    def test_one_line_code_block_does_not_stop_the_split(self):
        self.assertEqual(self.parts("run this\n\n```make test```\n\nthen tell me"),
                         ["run this", "```make test```", "then tell me"])

    def test_code_block_opened_mid_line_stays_whole(self):
        block = "try this: ```py\na = 1\n\nb = 2\n```"
        self.assertEqual(self.parts(block + "\n\ndone"), [block, "done"])

    def test_plain_code_block_stays_whole(self):
        self.assertEqual(self.parts("```\na\n\nb\n```\n\nok"), ["```\na\n\nb\n```", "ok"])


class TestDmText(unittest.TestCase):
    def text(self, m, copies):
        ns = pull({"dm_text", "is_image", "is_video", "IMAGE_EXT", "VIDEO_EXT"}, BOT_ID="1",
                  forwarded=lambda m: "", images_in=lambda ms: copies)
        return ns["dm_text"](m, images=True)

    def test_images_without_a_local_copy_are_still_linked(self):
        m = {"id": "7", "content": "compare these", "attachments": [
            {"url": f"https://cdn.example/{k}.png", "filename": f"{k}.png"} for k in range(5)]}
        text = self.text(m, [f"/tmp/x/7-{k}.jpg" for k in range(1, 5)])  # images_in only keeps the newest 4
        self.assertIn("[attachment: https://cdn.example/0.png]", text)
        self.assertNotIn("https://cdn.example/1.png", text)

    def test_file_in_the_replied_to_message_is_passed_on(self):
        m = {"id": "8", "content": "summarize this", "referenced_message": {
            "id": "7", "content": "", "author": {"id": "2"},
            "attachments": [{"url": "https://cdn.example/a.pdf", "filename": "a.pdf"}]}}
        self.assertIn("https://cdn.example/a.pdf", self.text(m, []))


class TestDmChat(unittest.TestCase):
    def chat(self, answer, fetched):
        self.prompts = []

        def ask(prompt, *a, **k):
            self.prompts.append(prompt)
            return answer
        ns = pull({"dm_chat", "DM_REST"},
                  call=lambda method, url: fetched if "/messages" in url else None, hidden=lambda m, dm=False: False,
                  typing_after=lambda *a: types.SimpleNamespace(cancel=lambda: None), reading_time=lambda b: 0,
                  GUILD="1", earlier_context=lambda *a, **k: "", fmt=lambda ms: "\n".join(m["content"] for m in ms),
                  IDENTITY="", SAFETY="", DM_STYLES={"m": ""}, MODE="m", NAMES={"m": "bot"}, TEXTING="", IMAGES_NOTE="",
                  images_in=lambda *a, **k: [], text_files=lambda ms: "", status_tool=lambda: "", GAP_TOOL="", ask=ask,
                  take_gap=lambda out, *a: out, take_status=lambda out, *a: out, name=lambda m: "someone")
        return ns["dm_chat"]("5", [{"id": "9", "content": "should i watch it", "author": {"id": "2"}}])

    def test_reply_starting_with_the_word_skip_is_sent(self):
        self.assertEqual(self.chat("skip it, the book is better", []), "skip it, the book is better")

    def test_skip_marker_stays_quiet(self):
        for out in ("SKIP", "skip", "Skip.", "`SKIP`", "SKIP\nnothing to add", "SKIP: just an emoji"):
            self.assertEqual(self.chat(out, []), "", out)

    def test_answers_the_message_when_the_history_fetch_fails(self):
        self.chat("yea", None)
        self.assertIn("should i watch it", self.prompts[0])


class TestSendDm(unittest.TestCase):
    def send(self, text):
        sent = []
        ns = pull({"dm_parts", "dm_pieces", "send_dm"}, dm_typing=lambda ch: None, owner_dm_channel="0",
                  time=types.SimpleNamespace(sleep=lambda s: None),
                  call=lambda method, url, body: sent.append(body["content"]))
        ns["send_dm"]("5", text)
        return sent

    def test_long_code_block_keeps_its_fences_in_every_message(self):
        code = "".join(f"x{n} = {n}\n" for n in range(400))
        sent = self.send("```py\n" + code + "```")
        self.assertGreater(len(sent), 1)
        for piece in sent:
            self.assertTrue(piece.startswith("```py\n") and piece.endswith("```"), piece[:20] + piece[-20:])
            self.assertLessEqual(len(piece), 2000)
        self.assertEqual("".join(p[len("```py\n"):-3] for p in sent), code)

    def test_long_line_in_a_code_block(self):
        sent = self.send("```\n" + "a" * 4000 + "\n```")
        self.assertTrue(all(p.count("```") == 2 and len(p) <= 2000 for p in sent), [p[:9] for p in sent])
        self.assertEqual("".join(sent).count("a"), 4000)

    def test_long_plain_text_is_unchanged(self):
        lines = "".join(f"line {n}\n" for n in range(600))
        self.assertEqual("".join(self.send(lines)), lines.rstrip("\n"))


class TestSetupNews(unittest.TestCase):
    def test_a_parallel_copy_does_not_use_up_the_main_sessions_news(self):
        d = tempfile.mkdtemp(prefix="audit6_")
        ns = pull({"setup_news"}, config=types.SimpleNamespace(data=lambda n: os.path.join(d, n)))
        news = ns["setup_news"]
        news("owner", "old rules", seed_only=True)
        self.assertIn("new rules", news("owner", "new rules", record=False))  # the parallel copy
        self.assertIn("new rules", news("owner", "new rules"))  # the main session still hears it, once
        self.assertEqual(news("owner", "new rules"), "")

    def test_owner_turn_records_only_for_the_main_session(self):
        with open(os.path.join(HERE, "bot.py")) as f:
            tree = ast.parse(f.read())
        turn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "owner_turn")
        calls = [ast.unparse(n) for n in ast.walk(turn) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "setup_news" and "seed_only" not in ast.unparse(n)]
        self.assertTrue(calls and all("record=not side" in c for c in calls), calls)


class TestSteerHook(unittest.TestCase):
    def test_command_survives_a_space_in_the_folder(self):
        folder = os.path.join(tempfile.gettempdir(), "my bots")
        settings = json.loads(pull({"STEER_SETTINGS"}, HERE=folder)["STEER_SETTINGS"])
        command = settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
        self.assertEqual(shlex.split(command), ["python3", os.path.join(folder, "steer_hook.py")])


if __name__ == "__main__":
    unittest.main()
