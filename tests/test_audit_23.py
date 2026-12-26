"""Regressions from overlapping audit fixes in bot.py / workflows.py.
Run: python3 -m unittest tests.test_audit_23 -v   (hermetic: bot.py is never run, only single functions)"""
import ast, json, os, re, sys, tempfile, time, unittest, zipfile, zlib
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import workflows as wf


def bot_funcs(*names, **ns):
    """Single functions out of bot.py (importing it would connect to Discord)."""
    with open(os.path.join(HERE, "bot.py")) as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "bot.py", "exec"), ns)
    return ns


class TestRepliedToFiles(unittest.TestCase):
    """A reply pulls in the files of the message it answers, but not past /optout, "?" or the ignore list."""

    def read(self, ref_author, content="", out=(), ignored=(), asker="5"):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "7-0.txt"), "w") as f:
                f.write("file body")
            ref = {"id": "7", "content": content, "author": {"id": ref_author},
                   "attachments": [{"filename": "a.txt", "url": "https://files.example/a.txt", "size": 9}]}
            urls = mock.Mock()
            urls.request.urlopen.return_value.__enter__ = lambda r: mock.Mock(read=lambda *a: b"file body")
            urls.request.urlopen.return_value.__exit__ = lambda *a: False
            ns = bot_funcs("text_files", "hidden", "opted_out", "is_text_file", "is_zip", os=os, re=re, time=time,
                           zipfile=zipfile, zlib=zlib, urllib=urls, TEXT_DIR=d, IMAGE_KEEP=3600, HEADERS={"User-Agent": "x"},
                           TEXT_EXT=(".txt",), TEXT_MAX_DOWNLOAD=1000, ZIP_MAX_DOWNLOAD=1000, name=lambda m: "sam",
                           is_image=lambda a: False, budget_blocked=lambda m: False, ignored_ids=lambda: set(ignored), pinged=lambda m: False,
                           opted_out_ids=lambda: set(out))
            return ns["text_files"]([{"id": "8", "content": "summarize", "author": {"id": asker},
                                      "referenced_message": ref}])

    def test_ordinary_file_is_read(self):
        self.assertIn("file body", self.read("6"))

    def test_opted_out_author(self):
        self.assertNotIn("file body", self.read("6", out=["6"]))

    def test_hidden_message(self):
        self.assertNotIn("file body", self.read("6", content="? not for the bot"))

    def test_ignored_author(self):
        self.assertNotIn("file body", self.read("6", ignored=["6"]))

    def test_own_file_in_a_dm_still_works(self):  # /optout is only about the server
        self.assertIn("file body", self.read("5", out=["5"], ignored=["5"]))


class TestHeldTexts(unittest.TestCase):
    """A text held overnight is logged when queued and again when sent: it's still one text."""

    def told(self, *entries):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "outbox.jsonl")
            with open(path, "w") as f:
                f.writelines(json.dumps(e) + "\n" for e in entries)
            with mock.patch.object(wf, "OUTBOX", path):
                return wf.told(7)

    def test_listed_once_after_it_went_out(self):
        now = time.time()
        held = {"time": now - 900, "source": "workflow a", "text": "rent due", "queued": True}
        sent = {"time": now - 60, "source": "workflow a", "text": "rent due"}
        self.assertEqual(self.told(held, sent), [sent])

    def test_still_listed_while_held(self):
        held = {"time": time.time() - 900, "source": "workflow a", "text": "rent due", "queued": True}
        self.assertEqual(self.told(held), [held])


if __name__ == "__main__":
    unittest.main()
