"""Unit tests for how bot.py's server_turn ends: a stopped run, and a saved session that no longer exists.
Run: python3 -m unittest tests.test_audit_11b -v   (hermetic: bot.py is never run, only single functions)"""
import ast, json, os, subprocess, tempfile, threading, time, unittest, uuid
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_server_turn(returncode, stderr=(), stderr_delay=0.0):
    """server_turn with a fake agent that prints nothing and exits; (posted text, whether the session is kept)."""
    d = tempfile.mkdtemp(prefix="audit_")
    sess = os.path.join(d, "session")
    with open(sess, "w") as f:
        f.write("main-session")
    exited = threading.Event()

    def errors():
        exited.wait(5)
        time.sleep(stderr_delay)  # the reader thread gets to it a beat after the exit
        yield from stderr

    proc = mock.Mock(stdout=[], stderr=errors(), returncode=returncode, pid=0)
    proc.poll.return_value = returncode
    proc.wait.side_effect = exited.set
    post = mock.Mock(return_value=[])
    ns = dict(os=os, uuid=uuid, json=json, threading=threading, server_lock=threading.Lock(), server_proc=None,
              side_procs=set(), SERVER_SESSION_FILE=sess, SERVER_TIMEOUT=60, CHANNEL="5", ADMIN_ID="1",
              channel_name=lambda c: "chat", AGENT_TOOLS="", HERE=d, standing_rules=lambda: "", SERVER_SYSTEM="",
              NAMES={0: "n"}, MODE=0, OWNER_STYLE={0: ""}, MEMO_RULE="", GIT_ID={}, hidden=lambda h: False,
              config=mock.Mock(data=lambda n: os.path.join(d, n)), fmt=lambda c: "", own_reactions=lambda c: "",
              readable=lambda m: "hi", name=lambda m: "sam", images_in=lambda m: [], is_image=lambda a: False,
              setup_news=lambda *a, **k: "", CLAUDE="claude", MODEL="m", STEER_SETTINGS="{}",
              start_thread_task=mock.Mock(), finish_thread_task=mock.Mock(), TurnPresence=mock.Mock(),
              typing=mock.Mock(), set_working=mock.Mock(), work_label=mock.Mock(), keep_result=lambda a, b: b or a,
              refused_by_api=lambda o: False, api_failed=lambda o: False, take_status=lambda o, a: o,
              take_memo=lambda o: (o, ""), partner_place=lambda c: False, revoice_public=lambda o, q: o,
              post_general=post, log_work=mock.Mock(),
              subprocess=mock.Mock(Popen=mock.Mock(return_value=proc), PIPE=subprocess.PIPE))
    with open(os.path.join(HERE, "bot.py")) as f:
        tree = ast.parse(f.read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "server_turn")
    exec(compile(ast.Module([fn], []), "bot.py", "exec"), ns)
    ns["server_turn"]({"id": "3"}, [])
    return post.call_args[0][0], os.path.exists(sess)


class TestServerTurnEnd(unittest.TestCase):
    def test_stop_is_not_an_error(self):
        # claude catches the SIGTERM and exits 143 by itself; -15 is a kill before it got that far
        for code in (143, -15):
            self.assertEqual(run_server_turn(code), ("stopped", True))

    def test_a_real_failure_still_says_so(self):
        self.assertEqual(run_server_turn(1), ("couldnt do that one, something broke", True))

    def test_gone_session_is_dropped_even_if_stderr_comes_late(self):
        out, kept = run_server_turn(1, ["No conversation found with session ID: main-session\n"], 0.1)
        self.assertFalse(kept)


if __name__ == "__main__":
    unittest.main()
