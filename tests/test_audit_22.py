"""Settings, the supervisor, the steer hook and tools/mouse.py.
Run: python3 -m unittest tests.test_audit_22 -v   (from the repo root; touches only temp dirs)"""
import json, os, re, shutil, signal, subprocess, sys, tempfile, textwrap, time, types, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp(prefix="audit22_"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def env(self, **extra):
        keep = {k: v for k, v in os.environ.items() if not k.startswith("PROMINENCE_") and k != "DISCORD_TOKEN"}
        return {**keep, "PROMINENCE_CONFIG": os.path.join(self.d, "config.json"), "PYTHONPATH": HERE, **extra}

    def write(self, name, text):
        path = os.path.join(self.d, name)
        with open(path, "w") as f:
            f.write(text)
        return path


class TestConfig(Temp):
    def run_config(self, code, cwd=None, **env):
        r = subprocess.run([sys.executable, "-c", "import config, os, subprocess, sys; " + code], cwd=cwd or self.d,
                           env=self.env(**env), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_token_from_prominence_env(self):
        self.write("config.json", json.dumps({"token": "from-file", "data_dir": self.d}))
        self.assertEqual(self.run_config("print(config.token())"), "from-file")
        self.assertEqual(self.run_config("print(config.token())", PROMINENCE_TOKEN="from-env"), "from-env")

    def test_relative_data_dir_is_the_same_from_any_folder(self):
        self.write("config.json", json.dumps({"data_dir": "state"}))
        dirs = {self.run_config("print(config.DATA_DIR)", cwd=c) for c in (self.d, HERE)}
        self.assertEqual(dirs, {os.path.join(HERE, "state")})

    def test_relative_config_file_reaches_helpers_in_other_folders(self):
        self.write("my.json", json.dumps({"name": "x-bot"}))
        child = "subprocess.run([sys.executable, '-c', 'import config; print(config.NAME)'], cwd='/')"
        self.assertEqual(self.run_config(child, PROMINENCE_CONFIG="my.json"), "x-bot")

    def test_example_lists_every_key_the_code_reads(self):
        with open(os.path.join(HERE, "config.example.json")) as f:
            example = set(json.load(f))
        used = set()
        for name in os.listdir(HERE):
            if name.endswith(".py"):
                with open(os.path.join(HERE, name)) as f:
                    pat = r"(?:\bconfig\.|(?<![\w.]))" if name == "config.py" else r"\bconfig\."
                    used |= set(re.findall(pat + r'get(?:_bool|_list|_dict)?\("([a-z_]+)"', f.read()))
        self.assertIn("owner_id", used)
        self.assertEqual(used - example, set())


class TestSupervise(Temp):
    def setUp(self):
        super().setUp()
        for name in ("supervise.py", "config.py", "attribution.py"):
            shutil.copy(os.path.join(HERE, name), self.d)
        self.write("dm.py", "def send(text): print('DM:', text)\n")
        self.write("config.json", "{}")

    def start(self, bot, trial_seconds):
        self.write("bot.py", textwrap.dedent(bot))
        code = f"import supervise as s; s.TRIAL_SECONDS = {trial_seconds}; s.main()"
        p = subprocess.Popen([sys.executable, "-u", "-c", code], cwd=self.d, env=self.env(PYTHONPATH=self.d),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def test_stop_is_prompt_after_the_trial_period(self):
        # a blocking wait() holds Popen's lock, so a handler waiting for the same child never saw it exit
        p = self.start("""
            import os, signal, time
            signal.signal(signal.SIGTERM, lambda *a: os._exit(0))
            open("up", "w").close()
            time.sleep(30)
            """, 0.3)
        end = time.time() + 10
        while not os.path.exists(os.path.join(self.d, "up")) and time.time() < end:
            time.sleep(0.02)
        time.sleep(0.6)  # into the wait after the trial period
        p.send_signal(signal.SIGTERM)
        try:
            self.assertEqual(p.wait(4), 0)
        except subprocess.TimeoutExpired:
            self.fail("the supervisor was still waiting for a bot.py that had already exited")

    def test_clean_exit_during_trial_keeps_the_update(self):
        os.mkdir(os.path.join(self.d, "snap"))
        self.write("snap/helper.py", "old\n")
        self.write("helper.py", "new\n")
        self.write("restart_trial.json", json.dumps({"why": "w", "snapshot": os.path.join(self.d, "snap")}))
        # killed by hand once (exit 0), then stays up until the supervisor is stopped
        p = self.start("""
            import os, signal, sys, time
            if not os.path.exists("ran"):
                open("ran", "w").close()
                sys.exit(0)
            os.kill(os.getppid(), signal.SIGTERM)
            time.sleep(30)
            """, 60)
        out = p.communicate(timeout=20)[0]
        with open(os.path.join(self.d, "helper.py")) as f:
            self.assertEqual(f.read(), "new\n", out)
        self.assertNotIn("DM:", out)
        self.assertTrue(os.path.exists(os.path.join(self.d, "restart_trial.json")))  # still on trial

    def test_crash_during_trial_still_rolls_back(self):
        os.mkdir(os.path.join(self.d, "snap"))
        self.write("snap/bot.py", "import os, signal, time\nos.kill(os.getppid(), signal.SIGTERM)\ntime.sleep(30)\n")
        self.write("restart_trial.json", json.dumps({"why": "w", "snapshot": os.path.join(self.d, "snap")}))
        out = self.start("import sys\nsys.exit(1)\n", 60).communicate(timeout=20)[0]
        self.assertIn("DM: my update broke me", out)


class TestSteerHook(Temp):
    def hook(self, **payload):
        r = subprocess.run([sys.executable, os.path.join(HERE, "steer_hook.py")], input=json.dumps(payload),
                           env=self.env(PROMINENCE_DATA_DIR=self.d), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_subagent_tool_call_leaves_the_message_for_the_main_agent(self):
        path = self.write("steer_s1.json", json.dumps([{"id": "1", "text": "use blue"}]))
        self.assertEqual(self.hook(session_id="s1", agent_id="a1", agent_type="Explore"), "")
        self.assertTrue(os.path.exists(path))
        self.assertIn("use blue", self.hook(session_id="s1"))
        self.assertFalse(os.path.exists(path))


class TestMouse(unittest.TestCase):
    def test_scroll_n_lines(self):
        import runpy
        q = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"Quartz": q}):
            m = types.SimpleNamespace(**runpy.run_path(os.path.join(HERE, "tools", "mouse.py")))
        for n in (3, -2):
            q.CGEventCreateScrollWheelEvent.reset_mock()
            m.scroll("1", "1", str(n))
            lines = sum(c.args[3] for c in q.CGEventCreateScrollWheelEvent.call_args_list)
            self.assertEqual(lines, -n)  # Quartz: positive wheel = up


if __name__ == "__main__":
    unittest.main()
