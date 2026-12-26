"""The /optout list must survive a damaged or unreadable file.
Run: python3 -m unittest tests.test_audit_1b   (from the repo root; no network, touches only temp dirs)"""
import ast, glob, json, os, re, shutil, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WANT = {"save_json", "save_failed", "opted_out_ids", "set_opted_out", "_optouts"}


class OptOut(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "optout.json")
        self.ns = {"OPTOUT_FILE": self.path, "json": json, "os": os, "re": re, "shutil": shutil, "time": time,
                   "threading": threading, "print": lambda *a, **k: None}
        with open(os.path.join(HERE, "bot.py")) as f:
            for node in ast.parse(f.read()).body:
                names = ({node.name} if isinstance(node, ast.FunctionDef) else
                         {getattr(t, "id", "") for t in node.targets} if isinstance(node, ast.Assign) else set())
                if names & WANT:
                    exec(compile(ast.Module([node], []), "bot.py", "exec"), self.ns)
        self.ids, self.set = self.ns["opted_out_ids"], self.ns["set_opted_out"]

    def write(self, text):
        with open(self.path, "w") as f:
            f.write(text)

    def saved(self):
        with open(self.path) as f:
            return json.load(f)

    def test_damaged_after_a_good_read(self):
        self.write('["11", "22"]')
        self.assertEqual(self.ids(), {"11", "22"})
        self.write("")
        self.assertEqual(self.ids(), {"11", "22"})
        self.assertTrue(self.set("33", True))
        self.assertEqual(self.saved(), ["11", "22", "33"])

    def test_damaged_at_boot_keeps_whats_legible_and_the_file(self):
        self.write('["11", "22", "3')
        self.assertEqual(self.ids(), {"11", "22"})
        self.assertTrue(self.set("22", False))
        self.assertEqual(self.saved(), ["11"])
        self.assertEqual(self.ids(), {"11"})
        aside, = glob.glob(self.path + ".corrupt-*.json")  # .json: gitignored, it holds user ids
        with open(aside) as f:
            self.assertEqual(f.read(), '["11", "22", "3')

    def test_unreadable_file_is_not_overwritten(self):
        self.write('["11"]')
        with mock.patch.dict(self.ns, open=mock.Mock(side_effect=PermissionError("no"))):
            self.assertFalse(self.set("22", True))
        self.assertEqual(self.saved(), ["11"])

    def test_normal_use(self):
        self.assertEqual(self.ids(), set())
        self.assertTrue(self.set("11", True))
        self.assertTrue(self.set("11", False))
        self.assertEqual((self.ids(), self.saved()), (set(), []))
        self.assertEqual(glob.glob(self.path + ".*"), [])


if __name__ == "__main__":
    unittest.main()
