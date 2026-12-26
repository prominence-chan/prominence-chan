"""Regression tests for bot.py's prompt-building helpers (attachments, claude outage notices).
bot.py connects on import, so its top-level definitions are pulled out one by one.
Run: python3 -m unittest tests.test_audit_2"""
import ast, io, json, os, re, subprocess, tempfile, threading, time, types, unittest, urllib.request, zipfile, zlib
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(names, **extra):
    """The named functions and constants of bot.py in a fresh namespace, without running the rest."""
    with open(os.path.join(HERE, "bot.py")) as f:
        tree = ast.parse(f.read())
    ns = dict(extra)
    for node in tree.body:
        got = [node.name] if isinstance(node, ast.FunctionDef) else \
            [t.id for t in node.targets if isinstance(t, ast.Name)] if isinstance(node, ast.Assign) else []
        if set(got) & set(names):
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class TestAttachments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.served = {}
        self.ns = load({"IMAGE_EXT", "VIDEO_EXT", "TEXT_EXT", "IMAGE_KEEP", "TEXT_MAX_DOWNLOAD", "ZIP_MAX_DOWNLOAD",
                        "ZIP_MAX_TEXT", "is_image", "is_video", "is_text_file", "is_zip", "zip_text", "text_files"},
                       os=os, io=io, time=time, zipfile=zipfile, zlib=zlib, urllib=urllib, TEXT_DIR=self.tmp.name,
                       HEADERS={"User-Agent": "test"}, name=lambda m: "someone")
        p = mock.patch.object(urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(self.served[req.full_url]))
        p.start()
        self.addCleanup(p.stop)

    def msg(self, i, filename=None, raw=b"", **more):
        m = {"id": str(i), "attachments": [], **more}
        if filename:
            url = f"https://files.invalid/{i}"
            self.served[url] = raw
            m["attachments"] = [{"filename": filename, "url": url, "size": len(raw)}]
        return m

    def test_corrupt_zip_member_does_not_break_the_reply(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("a.txt", "hello " * 500)
        raw = bytearray(buf.getvalue())
        start = 30 + len("a.txt")
        raw[start:start + 8] = b"\xff" * 8  # an invalid deflate block: zlib.error, not BadZipFile
        out = self.ns["text_files"]([self.msg(1, "notes.txt", b"still here"), self.msg(2, "bad.zip", bytes(raw))])
        self.assertIn("still here", out)

    def test_zip_says_which_big_text_files_it_left_out(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("small.txt", "hi")
            z.writestr("huge.log", "x" * (self.ns["TEXT_MAX_DOWNLOAD"] + 1))
        self.assertIn("(not read, too big: huge.log)", self.ns["zip_text"](buf.getvalue()))

    def test_replying_to_a_text_file_brings_it_in(self):
        ref = self.msg(1, "plan.md", b"the plan body")
        out = self.ns["text_files"]([self.msg(2, referenced_message=ref)])
        self.assertIn("the plan body", out)
        out = self.ns["text_files"]([ref, self.msg(2, referenced_message=ref)])
        self.assertEqual(out.count("the plan body"), 1)

    def test_typescript_is_not_a_video(self):
        a = {"filename": "index.ts", "content_type": "video/mp2t; charset=utf-8"}  # guessed from the extension
        self.assertFalse(self.ns["is_video"](a))
        self.assertTrue(self.ns["is_text_file"](a))
        self.assertTrue(self.ns["is_video"]({"filename": "clip.mp4", "content_type": "video/mp4"}))


class TestOutageNotices(unittest.TestCase):
    def setUp(self):
        self.dms = []
        self.ns = load({"AUTH_FAILURE", "USAGE_LIMIT", "auth_failed", "api_failed", "auth_alerted", "_ask", "ask_cost"},
                       re=re, time=time, json=json, tempfile=tempfile, threading=threading, CLAUDE="claude", MODEL="m",
                       owner_dm_channel="1", send_dm=lambda c, t: self.dms.append(t))

    def ask(self, **event):
        out = json.dumps({"type": "result", **event})
        self.ns["subprocess"] = types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(stdout=out),
                                                      TimeoutExpired=subprocess.TimeoutExpired)
        with mock.patch("builtins.print"):
            return self.ns["_ask"]("hi")

    def test_dead_login_notices(self):
        for text in ("Not logged in · Please run /login", "Login expired · Please run /login",
                     "OAuth token revoked · Please run /login"):
            self.assertTrue(self.ns["auth_failed"](text), text)
        self.assertEqual(self.ask(result="Not logged in · Please run /login", is_error=True), "")
        self.assertEqual(len(self.dms), 1)
        self.assertFalse(self.ns["auth_failed"]("not logged in rn, try later"))

    def test_usage_limit_notices(self):
        with mock.patch("builtins.print"):
            for text in ("You've hit your limit · resets 8pm", "You've hit your Opus limit · resets 8pm",
                         "You've hit your monthly spend limit · run /usage-credits",
                         "You've hit your org's monthly usage limit · resets 8pm",
                         "You're out of extra usage · resets 8pm"):
                self.assertTrue(self.ns["api_failed"](text), text)
            self.assertFalse(self.ns["api_failed"]("you've hit your cringe limit for today"))

    def test_error_result_is_never_the_reply(self):
        self.assertEqual(self.ask(result="Credit balance is too low", is_error=True), "")
        self.assertEqual(self.ask(result="hello", is_error=False), "hello")


if __name__ == "__main__":
    unittest.main()
