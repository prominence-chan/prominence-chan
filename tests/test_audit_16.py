"""Unit tests for context.py: the notes and search index, and how it follows changing sources.
Run: python3 -m unittest tests.test_audit_16   (from the repo root; touches only temp dirs)"""
import contextlib, io, json, os, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import context  # noqa: E402

BASE = 200_000_000_000_000_000  # a fake message id; the low bits below don't survive a float


def mid(minutes, low=0):
    return BASE + ((minutes * 60_000) << 22) + low


class ContextCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="context_test_")
        self.addCleanup(tmp.cleanup)
        self.d = tmp.name
        self.projects = os.path.join(self.d, "projects")
        os.makedirs(self.projects)
        for k, v in {"DB": os.path.join(self.d, "context.db"), "HOME": self.d, "DOC_ROOTS": [],
                     "PROJECT_ROOTS": [self.projects], "SESSION_DIRS": [],
                     "CHAT_INDEX": os.path.join(self.d, "message_index.json")}.items():
            p = mock.patch.object(context, k, v)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(context, "_chat_names", return_value=({}, {}))
        self.names = p.start()
        self.addCleanup(p.stop)

    def add(self, *items):
        con = context.db()
        ids = [context._add(con, kind, title, body, source=source) for kind, title, body, source in items]
        con.commit()
        con.close()
        return ids

    def chat(self, *msgs):
        with open(context.CHAT_INDEX, "w") as f:
            json.dump({"messages": {str(i): [str(i), "7", "8", text] for i, text in msgs}}, f)
        con = context.db()
        done = context.index_chat(con)
        con.commit()
        bodies = [r[0] for r in con.execute("SELECT body FROM fts JOIN item ON item.id = fts.rowid "
                                            "WHERE kind = 'chat' ORDER BY item.mtime")]
        con.close()
        return done, bodies


class TestNotes(ContextCase):
    def test_tag_filter_ignores_spaces_and_case(self):
        with contextlib.redirect_stdout(io.StringIO()):
            context.main(["note", "always answer in lowercase", "--tags", "style, Rule"])
        self.assertEqual(len(context.notes("rule")), 1)


class TestSearch(ContextCase):
    def test_note_outranks_many_better_scoring_files(self):
        self.add(*[("doc", "passport", "passport passport", f"/d/{k}") for k in range(40)])
        i = context.note("the " + "filler words " * 40 + "passport is in the drawer", title="where things are")
        self.assertEqual(context.search("passport", n=4)[0][0], i)

    def test_hidden_sessions_do_not_crowd_out_results(self):
        self.add(*[("session", "passport", "passport passport", f"/s/{k}") for k in range(40)])
        con = context.db()
        con.executemany("INSERT INTO sess(source, noise) VALUES(?, 1)", [(f"/s/{k}",) for k in range(40)])
        con.commit()
        con.close()
        i, = self.add(("doc", "travel", "filler words " * 40 + "passport", "/d/x"))
        self.assertEqual([r[0] for r in context.search("passport", n=4)], [i])


class TestRelated(ContextCase):
    def test_words_the_stemmer_changes_still_relate(self):
        self.add(*[("doc", f"d{k}", f"unrelated{k}", f"/d/{k}") for k in range(80)])
        a, b = self.add(("doc", "a", "kayaking deadlines", "/d/a"), ("doc", "b", "kayaking deadlines", "/d/b"))
        res = context.related(a)
        self.assertTrue(res)
        self.assertEqual([r[0] for r in res[1]], [b])


class TestIndex(ContextCase):
    def test_deleted_project_leaves_the_index(self):
        p = os.path.join(self.projects, "oldthing")
        os.makedirs(p)
        context.index(quiet=True)
        self.assertEqual(len(context.search("oldthing")), 1)
        os.rmdir(p)
        context.index(quiet=True)
        self.assertEqual(context.search("oldthing"), [])

    def test_uppercase_docx_is_converted_not_read_raw(self):
        p = os.path.join(self.d, "Essay.DOCX")
        with open(p, "wb") as f:
            f.write(b"PK\x03\x04 raw zip bytes")
        with mock.patch.object(context.subprocess, "run", return_value=mock.Mock(stdout="the essay")):
            self.assertEqual(context._read_doc(p), "the essay")

    def test_patched_file_path_with_spaces(self):
        p = os.path.join(self.d, "s.jsonl")
        patch = "*** Begin Patch\n*** Update File: /w/My Project/a.md\n@@\n"
        with open(p, "w") as f:
            for payload in ({"type": "custom_tool_call", "input": patch},
                            {"type": "function_call", "arguments": json.dumps({"input": patch})}):
                f.write(json.dumps({"payload": payload}) + "\n")
        self.assertEqual(context._parse_session(p)[0]["files"], ["/w/My Project/a.md"])

    def test_no_write_lock_held_while_chat_names_are_fetched(self):
        os.makedirs(os.path.join(self.projects, "p"))
        seen = []
        with mock.patch.object(context, "index_chat", side_effect=lambda con: seen.append(con.in_transaction) or 0):
            context.index(quiet=True)
        self.assertEqual(seen, [False])


class TestChat(ContextCase):
    def test_backfilled_history_is_indexed(self):
        new = [(mid(1000), "newest talk")]
        self.chat(*new)
        done, bodies = self.chat((mid(0), "ancient talk"), (mid(990), "just before"), *new)
        self.assertEqual(done, 2)
        self.assertEqual(len(bodies), 2)  # the conversation that grew backwards isn't there twice
        self.assertIn("ancient talk", bodies[0])
        self.assertIn("just before", bodies[1])
        self.assertIn("newest talk", bodies[1])

    def test_unchanged_channel_is_not_redone(self):
        # stored as a float, this id comes back smaller than it was
        msgs = [(mid(0, low=9), "hello there")]
        self.assertEqual(self.chat(*msgs)[0], 1)
        self.names.reset_mock()
        self.assertEqual(self.chat(*msgs)[0], 0)
        self.names.assert_not_called()


if __name__ == "__main__":
    unittest.main()
