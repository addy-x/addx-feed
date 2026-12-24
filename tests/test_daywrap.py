"""daywrap 단위 시험. 키나 네트워크 없이 돈다. 저장소 이름은 모두 가짜다."""
import contextlib, io, json, os, sys, tempfile, unittest, urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import daywrap
import geminiapi

OPEN = {"truncated": False, "tree": [{"path": "README.md"}]}


class FakeGitHub:
    """repos: 이름 -> {가지: tree 답}. tree 답이 숫자면 그 오류를 낸다"""

    def __init__(self, repos, branches_error=None, commits_error=None):
        self.repos, self.asked = repos, []
        self.branches_error, self.commits_error = branches_error or {}, commits_error or {}

    def __call__(self, req, timeout=0):
        path = req.full_url.split("api.github.com")[1].split("?")[0]
        self.asked.append(path)
        return io.BytesIO(json.dumps(self.answer(path)).encode())

    def fail(self, code):
        if code == "timeout":
            raise TimeoutError("read timed out")
        raise urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b""))

    def answer(self, path):
        if path.endswith("/repos"):
            return [{"name": n, "owner": {"login": daywrap.OWNER}, "pushed_at": "2999-01-01T00:00:00Z"} for n in self.repos]
        _, _, _, name, what = path.split("/", 4)
        if what == "branches":
            if name in self.branches_error:
                self.fail(self.branches_error[name])
            return [{"name": b} for b in self.repos[name]]
        if what.startswith("git/trees/"):
            tree = self.repos[name][what.rsplit("/", 1)[1].replace("%2F", "/")]
            return tree if isinstance(tree, dict) else self.fail(tree)
        if name in self.commits_error:
            self.fail(self.commits_error[name])
        return [{"sha": name, "author": {"login": "me"}, "commit": {"message": f"{name} 비밀 제목", "author": {"name": "me"}}}]


class DaywrapTest(unittest.TestCase):
    def run_main(self, github, listed, gemini=True):
        """(디스코드 글, Gemini에 보낸 것, 실행 기록)"""
        sent, log = [], io.StringIO()

        def generate(body, *a, **k):
            sent.append(json.dumps(body, ensure_ascii=False))
            if not gemini:
                raise geminiapi.GeminiError("busy")
            return {"candidates": [{"content": {"parts": [{"text": "정리했어요"}]}}]}, "m"

        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "daywrap.txt")
            with mock.patch("urllib.request.urlopen", github), mock.patch.object(geminiapi, "generate", generate), \
                    mock.patch.object(daywrap, "OUT", out), mock.patch("time.sleep"), contextlib.redirect_stdout(log), \
                    mock.patch.dict(os.environ, {"DAYWRAP_REPOS": listed, "GEMINI_API_KEY": "k", "READ_TOKEN": "t"}):
                try:
                    daywrap.main()
                except SystemExit as e:
                    return None, sent, log.getvalue() + str(e)
            with open(out, encoding="utf-8") as f:
                return f.read(), sent, log.getvalue()

    def check_left_out(self, github, name, listed):
        for gemini in (True, False):  # Gemini가 실패하면 커밋 제목을 그대로 보내므로 둘 다 본다
            text, sent, log = self.run_main(github, listed, gemini)
            self.assertNotIn(name, text + "".join(sent) + log)
            self.assertIn("mine", "".join(sent))
            self.assertIn("저장소 1개는 뺐어요", text)

    def test_unlisted_repo_is_never_read(self):
        g = FakeGitHub({"mine": {"main": OPEN}, "fake-work": {"main": OPEN}})
        self.check_left_out(g, "fake-work", "mine")
        self.assertFalse([p for p in g.asked if "fake-work" in p])

    def test_listed_but_locked_on_any_branch(self):
        for path in (".claude/gemini-off", "sub/dir/.claude/gemini-off"):
            locked = {"truncated": False, "tree": [{"path": path}]}
            self.check_left_out(FakeGitHub({"mine": {"main": OPEN}, "fake-work": {"main": OPEN, "feat/x": locked}}), "fake-work", "mine,fake-work")

    def test_listed_but_not_checked(self):
        for tree in (404, 403, 500, "timeout", {"truncated": True, "tree": []}, {"message": "odd"}):
            self.check_left_out(FakeGitHub({"mine": {"main": OPEN}, "fake-work": {"main": tree}}), "fake-work", "mine,fake-work")
        for e in (404, 403, 500, "timeout"):
            self.check_left_out(FakeGitHub({"mine": {"main": OPEN}, "fake-work": {"main": OPEN}}, branches_error={"fake-work": e}), "fake-work", "mine,fake-work")
        many = {f"b{i}": OPEN for i in range(daywrap.MAX_BRANCHES)}
        self.check_left_out(FakeGitHub({"mine": {"main": OPEN}, "fake-work": many}), "fake-work", "mine,fake-work")

    def test_similar_name_is_not_listed(self):
        self.check_left_out(FakeGitHub({"mine": {"main": OPEN}, "mine-work": {"main": OPEN}}), "mine-work", "mine")

    def test_no_list_reads_nothing(self):
        for listed in ("", " , \n"):
            text, sent, _ = self.run_main(FakeGitHub({"mine": {"main": OPEN}}), listed)
            self.assertIn("DAYWRAP_REPOS", text)
            self.assertNotIn("제목", text)
            self.assertEqual(sent, [])

    def test_listed_repos_work_with_any_case_and_separator(self):
        text, sent, _ = self.run_main(FakeGitHub({"Mine": {"main": OPEN}, "other": {"feat/x": OPEN}}), " mine ,\nOTHER\n")
        self.assertIn("Mine 비밀 제목", sent[0])
        self.assertIn("other 비밀 제목", sent[0])
        self.assertNotIn("뺐어요", text)

    def test_only_left_out_repos(self):
        text, sent, _ = self.run_main(FakeGitHub({"fake-work": {"main": OPEN}}), "mine")
        self.assertIn("정리할 커밋이 없어요", text)
        self.assertIn("1개는 뺐어요", text)
        self.assertEqual(sent, [])

    def test_public_log_never_names_a_repo(self):
        for e in (403, 500, "timeout"):
            text, sent, log = self.run_main(FakeGitHub({"mine": {"main": OPEN}}, commits_error={"mine": e}), "mine")
            self.assertIsNone(text)
            self.assertIn("GitHub", log)
            self.assertNotIn("mine", log)


if __name__ == "__main__":
    unittest.main()
