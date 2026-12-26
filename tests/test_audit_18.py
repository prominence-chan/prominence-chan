"""Desktop overlay regressions: the endpoint file (overlay_bridge.py), the local store (overlay_local.py)
and paired devices (overlay_remote.py)."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import overlay_bridge as ob  # noqa: E402
import overlay_local as ol  # noqa: E402
import overlay_remote as R  # noqa: E402


class TempDir(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)


class EndpointFileTest(TempDir):
    def test_relative_path_without_a_folder(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        ob.write_private("ep.json", {"port": 1})
        with open(os.path.join(self.dir, "ep.json")) as f:
            self.assertEqual(json.load(f), {"port": 1})

    def test_damaged_file_is_ignored(self):
        path = os.path.join(self.dir, "ep.json")
        for bad in ("null", "[]", '"x"', '{"token": 5}', '{"token": null}'):
            with open(path, "w") as f:
                f.write(bad)
            with mock.patch.object(ob, "endpoint_files", return_value=[path]):
                self.assertIsNone(ob.saved_token(), bad)

    def test_wsl_user_name_in_a_windows_code_page(self):
        real_run = subprocess.run

        def run(cmd, **kw):  # cmd.exe answers in the console's code page: 0x82 is e-acute in cp437
            return real_run([sys.executable, "-c", r"import sys; sys.stdout.buffer.write(b'D:\\x\x82')"], **{
                k: v for k, v in kw.items() if k != "cwd"})
        with mock.patch.dict(os.environ), mock.patch.object(ob.sys, "platform", "linux"), \
                mock.patch.object(ob, "open", mock.mock_open(read_data="Linux microsoft-WSL2"), create=True), \
                mock.patch.object(ob.subprocess, "run", run):
            os.environ.pop("PROMINENCE_OVERLAY_ENDPOINT", None)
            self.assertEqual(ob.endpoint_files(), [ob.user_file()])


class LocalStoreTest(TempDir):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(ol, "DIR", os.path.join(self.dir, "store"))
        p.start()
        self.addCleanup(p.stop)

    def test_file_with_a_non_ascii_extension_can_be_fetched(self):
        path = os.path.join(self.dir, "notes.日本")
        with open(path, "w") as f:
            f.write("hi")
        ol.post(files=[path])
        got = ol.since(0)[0]["files"][0]
        self.assertEqual(got["name"], "notes.日本")
        self.assertIsNotNone(ol.media_path(got["url"].removeprefix("/media?k=")))

    def test_post_after_a_half_written_line(self):
        ol.post("one")
        with open(os.path.join(ol.DIR, "messages.jsonl"), "a") as f:
            f.write('{"id": "5", "te')  # a full disk or a kill mid-write
        ol.post("two")
        self.assertEqual([m["text"] for m in ol.since(0)], ["one", "two"])


class RevokeTest(TempDir):
    def test_revoke_from_the_cli_survives_a_last_seen_write(self):
        path = os.path.join(self.dir, "devices.json")
        child = ("import sys; sys.path.insert(0, sys.argv[1]); import overlay_remote as R; R.DEVICES_FILE = sys.argv[2]; "
                 "print('go', flush=True); R.revoke('d1')")
        real_read, procs = R._read, []

        def read(p, default):  # the bot has read the devices to note last_seen; now `overlay_pair.py revoke` runs
            got = real_read(p, default)
            if R._seen_write and not procs:
                procs.append(subprocess.Popen([sys.executable, "-c", child, os.path.dirname(R.__file__), path],
                                              stdout=subprocess.PIPE))
                procs[0].stdout.readline()
                try:
                    procs[0].wait(0.5)
                except subprocess.TimeoutExpired:
                    pass  # it waits for our write, as it should
            return got
        with mock.patch.object(R, "DEVICES_FILE", path), mock.patch.object(R, "_seen_write", {}), \
                mock.patch.object(R, "_read", read):
            R._write_private(path, {"devices": {"d1": {"name": "x", "hash": R._h("s")}}})
            self.assertEqual(R.check_token("d1.s")["id"], "d1")
            procs[0].communicate(timeout=10)
            self.assertEqual(R.devices(), {})


if __name__ == "__main__":
    unittest.main()
