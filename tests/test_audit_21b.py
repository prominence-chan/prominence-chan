"""More of dm.py, mod.py and discord_react.py. No network."""
import contextlib, io, json, os, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="audit21b_")
os.environ.update(PROMINENCE_DATA_DIR=TMP, DISCORD_TOKEN="fake", PROMINENCE_OWNER_ID="1",
                  PROMINENCE_MAIN_CHANNEL_ID="10")
import dm, discord_react, mod  # noqa: E402,E401


def quiet(f, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        f(*a)
    return out.getvalue()


class Ask(unittest.TestCase):
    def test_question_file_is_never_seen_half_written(self):
        seen, real = [], json.dump

        def dump(obj, f, **k):  # the bot polls right as the question is being written
            if os.path.exists(dm.ASK_FILE):
                with open(dm.ASK_FILE) as g:
                    seen.append(g.read())
            real(obj, f, **k)
        with mock.patch.object(dm.json, "dump", dump), mock.patch.object(dm, "send", lambda t: None):
            self.assertIsNone(dm.ask("ok?", 0))
        self.assertEqual(seen, [])  # bot.py deletes a file it can't parse, and the answer goes astray
        self.assertFalse(os.path.exists(dm.ASK_FILE))


class Ban(unittest.TestCase):
    def run_mod(self, *argv, user=None):
        calls = []

        def urlopen(req, timeout=None):
            path = req.full_url.split("/v10")[1]
            calls.append((req.get_method(), path))
            if "/members/" in path:
                raise mod.urllib.error.HTTPError(req.full_url, 404, "x", {}, io.BytesIO(
                    b'{"message": "Unknown Member", "code": 10007}'))
            body = {"id": user or "5", "username": "bob"} if path.startswith("/users/") else {"guild_id": "2"}
            return io.BytesIO(json.dumps(body).encode())
        with mock.patch.object(mod.urllib.request, "urlopen", urlopen):
            try:
                quiet(mod.main, [*argv, "--quiet"])
            except SystemExit:
                pass
        return calls

    def test_ban_by_id_after_they_left(self):
        self.assertIn(("PUT", "/guilds/2/bans/5"), self.run_mod("ban", "5", "spam"))

    def test_owner_stays_off_limits_after_leaving(self):
        with mock.patch.object(mod, "OWNER", "1"):
            self.assertNotIn("PUT", [m for m, _ in self.run_mod("ban", "1", user="1")])

    def test_kick_still_needs_a_member(self):
        self.assertEqual({m for m, _ in self.run_mod("kick", "5")}, {"GET"})


class React(unittest.TestCase):
    def react(self, who, members):
        # REST messages carry no "member", so the nickname has to come from the server
        msgs = [{"id": "8", "content": "", "author": {"id": "3", "username": "zed"}},
                {"id": "7", "content": "", "author": {"id": "2", "username": "bob"}}]
        puts = []

        def call(method, url):
            if method == "PUT":
                puts.append(url)
            elif "/members/search" in url:
                return members
            elif url.endswith("/channels/10"):
                return {"guild_id": "2"}
            return msgs
        with mock.patch.object(discord_react, "call", call), mock.patch.object(discord_react, "log"):
            quiet(discord_react.main, ["last", who, "x", "10"])
        return puts

    def test_last_matches_a_server_nickname(self):
        puts = self.react("Captain", [{"nick": "Captain", "user": {"id": "2", "username": "bob"}}])
        self.assertIn("/messages/7/", puts[0])

    def test_exact_nickname_beats_a_newer_partial_one(self):
        puts = self.react("cap", [{"nick": "captain", "user": {"id": "3", "username": "zed"}},
                                  {"nick": "cap", "user": {"id": "2", "username": "bob"}}])
        self.assertIn("/messages/7/", puts[0])

    def test_unknown_name_still_reacts_to_nobody(self):
        with self.assertRaises(SystemExit):
            self.react("nobody", [])


if __name__ == "__main__":
    unittest.main()
