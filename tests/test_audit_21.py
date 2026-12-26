"""The Discord helper scripts: dm.py, send.py, mod.py, discord_read.py, discord_react.py. No network."""
import contextlib, io, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="audit21_")
os.environ.update(PROMINENCE_DATA_DIR=TMP, DISCORD_TOKEN="fake", PROMINENCE_OWNER_ID="1",
                  PROMINENCE_MAIN_CHANNEL_ID="10")
import dm, discord_react, discord_read, mod, send  # noqa: E402,E401


def quiet(f, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        f(*a)
    return out.getvalue()


class Send(unittest.TestCase):
    def test_long_part_is_split_not_cut(self):
        sent = []
        with mock.patch.object(send, "call", lambda m, p, b=None: sent.append(b) or {"id": "5"}):
            quiet(send.main, ["a" * 2500 + "END", "--reply", "7"])
        self.assertEqual("".join(b["content"] for b in sent), "a" * 2500 + "END")
        self.assertEqual([("message_reference" in b) for b in sent], [True, False])


class Dm(unittest.TestCase):
    def setUp(self):
        self.sent, self.uploads = [], []
        for p in (mock.patch.object(dm, "LOCAL", False), mock.patch.object(dm, "channel", lambda: "9"),
                  mock.patch.object(dm.workflows, "log_sent", lambda *a, **k: None),
                  mock.patch.object(dm.promises, "spawn", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)

    def upload(self, req, timeout=None):
        self.uploads.append(req.data)
        return io.BytesIO(b'{"id": "5"}')

    def send_file(self, name, text):
        path = os.path.join(TMP, name)
        with open(path, "wb") as f:
            f.write(b"x")
        with mock.patch.object(dm.urllib.request, "urlopen", self.upload), \
                mock.patch.object(dm, "api", lambda m, p, b=None: self.sent.append(b["content"]) or {"id": "6"}):
            dm.send_file(path, text)
        return self.uploads[0]

    def test_file_text_over_the_limit_is_all_sent(self):
        body = self.send_file("a.txt", "b" * 2000 + "END")
        payload = json.loads(body.split(b"\r\n\r\n")[1].split(b"\r\n")[0])
        self.assertEqual(payload["content"] + "".join(self.sent), "b" * 2000 + "END")

    def test_quote_in_file_name_keeps_the_header_valid(self):
        body = self.send_file('my "best" clip.txt', "")
        header = next(l for l in body.split(b"\r\n") if b'name="files[0]"' in l)
        self.assertEqual(header.count(b'"'), 4)

    def test_answer_in_the_last_poll_gap_is_returned(self):
        now = [1000.0]

        def sleep(s):  # the bot writes the answer while the final sleep runs out the clock
            now[0] += s
            with open(dm.ASK_FILE) as f:
                qid = json.load(f)["id"]
            with open(dm.ANSWER_FILE, "w") as f:
                json.dump({"id": qid, "text": "yes"}, f)
        with mock.patch.object(dm, "send", lambda t: None), \
                mock.patch.object(dm, "time", mock.Mock(time=lambda: now[0], sleep=sleep)):
            self.assertEqual(dm.ask("ok?", 1 / 60), "yes")

    def test_recent_shows_attachments(self):
        msg = {"id": "4194304", "author": {"id": "1"}, "content": "", "attachments": [{"filename": "cat.png"}]}
        with mock.patch.object(dm, "api", lambda *a: [msg]), \
                mock.patch.object(dm.overlay_local, "recent", lambda n: []):
            self.assertIn("[file: cat.png]", quiet(dm.main, ["recent"]))

    def test_react_keeps_a_leading_a_in_the_emoji_name(self):
        urls = []
        # OWNER is pinned: in a whole-suite run another file may have loaded config first
        with mock.patch.multiple(dm, OWNER="1", LOCAL=False), \
                mock.patch.object(dm, "api", lambda *a: [{"id": "3", "author": {"id": "1"}}]), \
                mock.patch.object(dm.urllib.request, "urlopen", lambda r, timeout=None: urls.append(r.full_url)):
            for e in ("apple:123", "<a:apple:123>", "<:apple:123>"):
                quiet(dm.react, e)
        self.assertEqual([u.split("/")[-2] for u in urls], ["apple%3A123"] * 3)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_encode_odd_height(self):
        src, out = os.path.join(TMP, "odd.mkv"), os.path.join(TMP, "odd.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=64x49:d=0.2",
                        "-pix_fmt", "yuv420p", "-c:v", "ffv1", src], check=True)
        dm.encode(src, out, 0, 0.2, 100)
        self.assertGreater(os.path.getsize(out), 0)


class Mod(unittest.TestCase):
    def test_find_looks_past_the_first_thousand_members(self):
        def m(i, name):
            return {"user": {"id": str(i), "username": name}, "roles": []}
        everyone = [m(i, f"u{i}") for i in range(1, 1000)] + [m(1000, "samuel"), m(1001, "sam")]

        def api(method, path, *a, **k):
            after = int(path.split("after=")[1].split("&")[0]) if "after=" in path else 0
            return [x for x in everyone if int(x["user"]["id"]) > after][:1000]
        with mock.patch.object(mod, "api", api):
            self.assertEqual(mod.find("2", "sam")["user"]["id"], "1001")  # not samuel, the only page-one match

    def test_long_timeout_says_the_day(self):
        member = {"user": {"id": "5", "username": "bob"}, "roles": []}
        shown = []
        with mock.patch.object(mod, "api", lambda *a, **k: {"guild_id": "2"}), \
                mock.patch.object(mod, "find", lambda g, q: member), \
                mock.patch.object(mod, "indicator", lambda c, cmd, res: shown.append(res)):
            out = quiet(mod.main, ["timeout", "bob", str(3 * 24 * 60)])
        day = (mod.datetime.now(mod.timezone.utc) + mod.timedelta(days=3)).astimezone().strftime("%b %-d")
        self.assertIn(day, out)
        self.assertIn(day, shown[0])


class React(unittest.TestCase):
    def test_last_prefers_the_exact_name(self):
        msgs = [{"id": "8", "content": "", "author": {"id": "3", "username": "sally"}},
                {"id": "7", "content": "", "author": {"id": "2", "username": "sal"}}]
        puts = []

        def call(method, url):
            puts.extend([url] if method == "PUT" else [])
            return msgs
        with mock.patch.object(discord_react, "call", call), mock.patch.object(discord_react, "log"):
            quiet(discord_react.main, ["last", "sal", "x"])
        self.assertIn("/messages/7/", puts[0])


class Read(unittest.TestCase):
    def test_reply_to_a_deleted_message_credits_nobody(self):
        msgs = [{"id": "102", "author": {"id": "50", "username": "bot", "bot": True}, "type": 19,
                 "message_reference": {"message_id": "100"}, "referenced_message": None},
                {"id": "101", "author": {"id": "3", "username": "bystander"}, "content": "hi"}]
        with mock.patch.dict(discord_read._me, id="50"), mock.patch.object(discord_read, "get", lambda p: msgs):
            self.assertEqual(discord_read.scan_talk("10", False, 0)[0], {})


if __name__ == "__main__":
    unittest.main()
