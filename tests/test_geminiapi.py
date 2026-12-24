"""geminiapi 단위 시험. API 키나 네트워크 없이 돈다.

사용: python3 -I -m unittest discover -s tests
"""
import io, json, os, sys, tempfile, unittest, urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import daywrap
import geminiapi
import update

LIST = [
    {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent", "countTokens"]},
    {"name": "models/gemini-3.6-flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-3-flash-preview", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-3.8-flash-tts", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-omni-1.1-flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-4-argon", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-embedding-2", "supportedGenerationMethods": ["embedContent"]},
]


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def ok(model):
    return FakeResp(json.dumps({"candidates": [{"content": {"parts": [{"text": "hi"}]}}], "modelVersion": model}).encode())


def quota(quota_id, delay="0s"):
    return http(429, json.dumps({"error": {"code": 429, "message": "You exceeded your current quota. " + "x" * 400, "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaId": quota_id, "quotaValue": "20", "quotaDimensions": {"model": "gemini-3.8-flash"}}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}}, indent=2))


def http(code, msg="err"):
    return urllib.error.HTTPError("u", code, msg, {}, io.BytesIO(msg.encode()))


class PickTest(unittest.TestCase):
    def test_picks_newest_stable_flash(self):
        self.assertEqual(geminiapi.pick_stable_flash(LIST), "gemini-3.8-flash")

    def test_new_major_version_wins(self):
        models = LIST + [{"name": "models/gemini-4-flash", "supportedGenerationMethods": ["generateContent"]},
                         {"name": "models/gemini-4.1-flash-preview", "supportedGenerationMethods": ["generateContent"]}]
        self.assertEqual(geminiapi.pick_stable_flash(models), "gemini-4-flash")

    def test_version_compare_is_numeric(self):
        models = [{"name": "models/gemini-3.10-flash", "supportedGenerationMethods": ["generateContent"]},
                  {"name": "models/gemini-3.9-flash", "supportedGenerationMethods": ["generateContent"]}]
        self.assertEqual(geminiapi.pick_stable_flash(models), "gemini-3.10-flash")

    def test_needs_generate_content(self):
        models = [{"name": "models/gemini-9-flash", "supportedGenerationMethods": ["embedContent"]}]
        self.assertIsNone(geminiapi.pick_stable_flash(models))

    def test_empty(self):
        self.assertIsNone(geminiapi.pick_stable_flash([]))


class CandidatesTest(unittest.TestCase):
    def test_order_without_env(self):
        c = geminiapi.candidates("", "k", lambda k: LIST)
        self.assertEqual(c, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])

    def test_env_first_and_deduped(self):
        c = geminiapi.candidates("gemini-3.6-flash", "k", lambda k: LIST)
        self.assertEqual(c, ["gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"])

    def test_list_failure_still_has_fallbacks(self):
        c = geminiapi.candidates("", "k", lambda k: [])
        self.assertEqual(c, [geminiapi.DEFAULT_LITE, geminiapi.DEFAULT_FLASH])

    def test_bad_env_name_skipped(self):
        c = geminiapi.candidates("../evil?x", "k", lambda k: [])
        self.assertNotIn("../evil?x", c)


class GenerateTest(unittest.TestCase):
    def run_with(self, side_effect, env="", lister=lambda k: LIST):
        calls = []

        def fake(req, timeout=0):
            calls.append(req.full_url.split("/models/")[1].split(":")[0])
            r = side_effect(calls[-1], len(calls))
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch("urllib.request.urlopen", fake):
            out = geminiapi.generate({"x": 1}, "SECRETKEY", env, attempts=3, wait=0, lister=lister, sleep=lambda s: None)
        return out, calls

    def test_first_works(self):
        (res, model), calls = self.run_with(lambda m, n: ok(m))
        self.assertEqual(model, "gemini-3.5-flash-lite")
        self.assertEqual(calls, ["gemini-3.5-flash-lite"])

    def test_404_moves_to_next(self):
        (res, model), calls = self.run_with(lambda m, n: http(404) if m == "gemini-9-flash" else ok(m), env="gemini-9-flash")
        self.assertEqual(model, "gemini-3.5-flash-lite")
        self.assertEqual(calls, ["gemini-9-flash", "gemini-3.5-flash-lite"])

    def test_transient_retried_then_ok(self):
        (res, model), calls = self.run_with(lambda m, n: http(503) if n < 3 else ok(m))
        self.assertEqual(calls, ["gemini-3.5-flash-lite"] * 3)

    def test_minute_quota_moves_on(self):
        (res, model), calls = self.run_with(lambda m, n: quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier") if m == "gemini-3.5-flash-lite" else ok(m))
        self.assertEqual(model, "gemini-3.8-flash")
        self.assertEqual(calls, ["gemini-3.5-flash-lite"] * 3 + ["gemini-3.8-flash"])

    DAY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"

    def fail_with(self, side_effect):
        """모두 실패할 때 (예외, 부른 모델들)"""
        calls = []

        def se(m, n):
            calls.append(m)
            return side_effect(m, n)
        with self.assertRaises(geminiapi.GeminiError) as cm:
            self.run_with(se)
        return cm.exception, calls

    def test_daily_quota_tries_the_other_model(self):
        (res, model), calls = self.run_with(lambda m, n: quota(self.DAY) if m == "gemini-3.5-flash-lite" else ok(m))
        self.assertEqual(model, "gemini-3.8-flash")
        self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])

    def test_daily_quota_on_both_stops_and_names_the_limits(self):
        e, calls = self.fail_with(lambda m, n: quota(self.DAY))
        self.assertIsInstance(e, geminiapi.DailyQuotaError)
        self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])
        self.assertEqual(str(e).count(self.DAY + " (값 20"), 2)

    def test_other_model_is_called_only_once_after_daily_quota(self):
        for other in (lambda: http(503), lambda: quota("GenerateRequestsPerMinutePerProjectPerModel"), lambda: urllib.error.URLError("down")):
            e, calls = self.fail_with(lambda m, n: quota(self.DAY) if m == "gemini-3.5-flash-lite" else other())
            self.assertNotIsInstance(e, geminiapi.DailyQuotaError)  # 나중에 다시 돌리면 될 수 있다
            self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])

    def test_busy_then_daily_quota_is_not_all_daily(self):
        e, calls = self.fail_with(lambda m, n: http(503) if m == "gemini-3.5-flash-lite" else quota(self.DAY))
        self.assertNotIsInstance(e, geminiapi.DailyQuotaError)
        self.assertEqual(calls, ["gemini-3.5-flash-lite"] * 3 + ["gemini-3.8-flash"])

    def test_refused_thinking_does_not_use_up_the_single_try(self):
        def se(m, n):
            return quota(self.DAY) if n == 1 else http(400, "thinking not supported") if n == 2 else ok(m)
        (res, model), calls = self.run_with(se)
        self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.8-flash"])

    def test_day_wrap_uses_the_same_order(self):
        sent = []

        def fake(req, timeout=0):
            if req.full_url.endswith("pageSize=1000"):
                return FakeResp(json.dumps({"models": LIST}).encode())
            sent.append(req.full_url.split("/models/")[1].split(":")[0])
            if len(sent) == 1:
                raise quota(self.DAY)
            return ok("m")
        with mock.patch("urllib.request.urlopen", fake), mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k", "GEMINI_MODEL": ""}):
            self.assertEqual(daywrap.gemini({"repo": ["일"]}), "hi")
        self.assertEqual(sent, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])

    def test_waits_as_long_as_the_server_asks(self):
        waits = []
        answers = [quota("GenerateRequestsPerMinutePerProjectPerModel", "37.5s"), ok("m")]
        with mock.patch("urllib.request.urlopen", mock.Mock(side_effect=answers)):
            geminiapi.generate({}, "k", wait=20, lister=lambda k: LIST, sleep=waits.append)
        self.assertEqual(waits, [37.5])

    def test_odd_429_bodies_are_not_daily(self):
        for raw in ("", "not json", "[]", '{"error": "x"}', '{"error": {"details": [{"violations": [{}]}]}}'):
            self.assertEqual(geminiapi.quota_info(raw), ("", False, 0))

    def test_low_thinking_and_dropped_when_refused(self):
        sent = []

        def fake(req, timeout=0):
            sent.append(json.loads(req.data)["generationConfig"])
            if len(sent) == 1:
                raise http(400, "Thinking level is not supported for this model.")
            return ok("m")
        body = {"generationConfig": {"responseMimeType": "application/json"}}
        with mock.patch("urllib.request.urlopen", fake):
            geminiapi.generate(body, "k", lister=lambda k: LIST, sleep=lambda s: None)
        self.assertEqual(sent, [{"responseMimeType": "application/json", "thinkingConfig": {"thinkingLevel": "low"}},
                                {"responseMimeType": "application/json"}])
        self.assertNotIn("thinkingConfig", body["generationConfig"])

    def test_bad_key_stops_and_masks(self):
        with self.assertRaises(geminiapi.GeminiError) as cm:
            self.run_with(lambda m, n: http(403, "key SECRETKEY denied"))
        self.assertNotIn("SECRETKEY", str(cm.exception))

    def test_network_down_stops(self):
        calls = []
        with self.assertRaises(geminiapi.GeminiError):
            def se(m, n):
                calls.append(m)
                return urllib.error.URLError("down")
            self.run_with(se)
        self.assertEqual(set(calls), {"gemini-3.5-flash-lite"})

    def test_timeout_moves_to_next_model(self):
        (res, model), calls = self.run_with(lambda m, n: TimeoutError("read timed out") if m == "gemini-3.5-flash-lite" else ok(m))
        self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])

    def test_budget_stops(self):
        t = [0]

        def fake(req, timeout=0):
            t[0] += timeout  # 매번 제한 시간을 다 쓰고 멈춘 것처럼
            raise TimeoutError("read timed out")

        with mock.patch("urllib.request.urlopen", fake):
            with self.assertRaises(geminiapi.GeminiError):
                geminiapi.generate({}, "k", "gemini-a-1", timeout=240, budget=600, lister=lambda k: LIST,
                                   sleep=lambda s: None, clock=lambda: t[0])
        self.assertLessEqual(t[0], 600)

    def test_all_fail(self):
        with self.assertRaises(geminiapi.GeminiError):
            self.run_with(lambda m, n: http(404))

    def test_used_model_shows_real_name(self):
        self.assertEqual(geminiapi.used_model({"modelVersion": "gemini-3.8-flash"}, "gemini-flash-latest"),
                         "gemini-flash-latest (gemini-3.8-flash)")
        self.assertEqual(geminiapi.used_model({}, "gemini-3.8-flash"), "gemini-3.8-flash")


class DailyQuotaSignalTest(unittest.TestCase):
    """하루 한도 초과가 update.py -> feed.yml -> Code.gs로 전해지는지"""

    def ask(self, error):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out")
            open(out, "w").close()
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k", "GITHUB_OUTPUT": out}), \
                    mock.patch.object(update, "WORK", d), mock.patch.object(geminiapi, "generate", side_effect=error):
                with self.assertRaises(SystemExit):
                    update.ask()
            with open(out, encoding="utf-8") as f:
                return f.read()

    def test_only_daily_quota_sets_output(self):
        self.assertEqual(self.ask(geminiapi.DailyQuotaError("x")), "daily_quota=1\n")
        self.assertEqual(self.ask(geminiapi.GeminiError("x")), "")

    def test_step_name_matches_apps_script(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        with open(os.path.join(root, "apps-script", "Code.gs"), encoding="utf-8") as f:
            name = f.read().split("const QUOTA_STEP = '")[1].split("'")[0]
        with open(os.path.join(root, ".github", "workflows", "feed.yml"), encoding="utf-8") as f:
            self.assertIn(f"- name: {name}\n", f.read())


if __name__ == "__main__":
    unittest.main()
