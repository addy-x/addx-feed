"""geminiapi 단위 시험. API 키나 네트워크 없이 돈다.

사용: python3 -I -m unittest discover -s tests
"""
import io, json, os, sys, unittest, urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import geminiapi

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
        self.assertEqual(c, ["gemini-3.8-flash", "gemini-flash-latest"])

    def test_env_first_and_deduped(self):
        c = geminiapi.candidates("gemini-3.6-flash", "k", lambda k: LIST)
        self.assertEqual(c, ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-flash-latest"])

    def test_list_failure_still_has_fallbacks(self):
        c = geminiapi.candidates("", "k", lambda k: [])
        self.assertEqual(c, [geminiapi.FALLBACK_MODEL, geminiapi.LATEST_ALIAS])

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
        self.assertEqual(model, "gemini-3.8-flash")
        self.assertEqual(calls, ["gemini-3.8-flash"])

    def test_404_moves_to_next(self):
        (res, model), calls = self.run_with(lambda m, n: http(404) if m == "gemini-9-flash" else ok(m), env="gemini-9-flash")
        self.assertEqual(model, "gemini-3.8-flash")
        self.assertEqual(calls, ["gemini-9-flash", "gemini-3.8-flash"])

    def test_transient_retried_then_ok(self):
        (res, model), calls = self.run_with(lambda m, n: http(503) if n < 3 else ok(m))
        self.assertEqual(calls, ["gemini-3.8-flash"] * 3)

    def test_quota_exhausted_moves_on(self):
        (res, model), calls = self.run_with(lambda m, n: http(429) if m == "gemini-3.8-flash" else ok(m))
        self.assertEqual(model, "gemini-flash-latest")
        self.assertEqual(calls, ["gemini-3.8-flash"] * 3 + ["gemini-flash-latest"])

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
        self.assertEqual(set(calls), {"gemini-3.8-flash"})

    def test_timeout_moves_to_next_model(self):
        (res, model), calls = self.run_with(lambda m, n: TimeoutError("read timed out") if m == "gemini-3.8-flash" else ok(m))
        self.assertEqual(calls, ["gemini-3.8-flash", "gemini-flash-latest"])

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


if __name__ == "__main__":
    unittest.main()
