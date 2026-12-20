import sys, json, pathlib, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scraper"))
import scrape as S

def J(i, sk="a", **k):
    d = dict(id=i, url="https://x/" + i, sk=sk, source="A", company="C" + i, title="T" + i, location="Tel Aviv", status="active", misses=0, firstSeen="2026-01-01T00:00Z")
    d.update(k); return d
OK = lambda n: {"name": n, "status": "ok", "count": 1, "error": None}
FAIL = lambda n: {"name": n, "status": "failed", "count": 0, "error": "boom"}

class Safety(unittest.TestCase):
    def test_all_sources_failed(self): self.assertIsNotNone(S.safety([J("1")], [], [FAIL("a"), FAIL("b")])[0])
    def test_single_source_failed_is_not_critical(self):
        c, w = S.safety([J("1")], [J("2")], [OK("a"), FAIL("b")]); self.assertIsNone(c); self.assertTrue(w)
    def test_zero_jobs_with_previous_is_failure(self): self.assertIsNotNone(S.safety([J("1")], [], [OK("a")])[0])
    def test_valid_empty_result_first_run(self):
        c, w = S.safety([], [], [OK("a")]); self.assertIsNone(c); self.assertTrue(w)
    def test_big_drop_warns(self):
        old = [J(str(i)) for i in range(40)]; c, w = S.safety(old, [J("n")], [OK("a")]); self.assertIsNone(c); self.assertTrue(any("חריגה" in x for x in w))

class Merge(unittest.TestCase):
    NOW = "2026-12-21T00:00Z"
    def test_failed_source_keeps_jobs(self):
        out = S.merge([J("1", sk="a")], [], [FAIL("a")], self.NOW); self.assertEqual(out[0]["status"], "active")
    def test_miss_is_not_deleted_and_becomes_unknown(self):
        out = S.merge([J("1")], [J("2", sk="a")], [OK("a")], self.NOW, gone_check=lambda u: None)
        self.assertEqual({j["id"]: j["status"] for j in out}, {"1": "unknown", "2": "active"})
    def test_unavailable_after_limit_and_gone(self):
        o = J("1", misses=S.MISS_LIMIT - 1); out = S.merge([o], [], [OK("a")], self.NOW, gone_check=lambda u: True); self.assertEqual(out[0]["status"], "unavailable")
    def test_not_unavailable_when_check_inconclusive(self):
        o = J("1", misses=S.MISS_LIMIT - 1); out = S.merge([o], [], [OK("a")], self.NOW, gone_check=lambda u: None); self.assertEqual(out[0]["status"], "unknown")
    def test_missing_publish_date_not_replaced_by_first_seen(self):
        out = S.merge([], [S.mk("S", "C", "Dev", "Tel Aviv", "https://x/1", None)], [OK("a")], self.NOW); self.assertIsNone(out[0]["publishedAt"]); self.assertEqual(out[0]["firstSeen"], self.NOW)
    def test_known_date_kept_from_previous(self):
        o = J("1", publishedAt="2026-12-01"); n = J("1"); n["publishedAt"] = None
        self.assertEqual(S.merge([o], [n], [OK("a")], self.NOW)[0]["publishedAt"], "2026-12-01")

class Data(unittest.TestCase):
    def test_atomic_write_and_valid_json(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "j.json"; S.atomic_write(p, {"jobs": [1]}); self.assertEqual(json.loads(p.read_text("utf-8")), {"jobs": [1]}); self.assertFalse(pathlib.Path(str(p) + ".tmp").exists())
    def test_corrupt_json_handled(self):
        with tempfile.TemporaryDirectory() as d:
            S.OUT = pathlib.Path(d) / "jobs.json"; S.OUT.write_text("{bad", "utf-8")
            self.assertEqual(S.load_old(), []); self.assertTrue(pathlib.Path(str(S.OUT) + ".corrupt").exists())
    def test_all_sources_fail_keeps_previous_file(self):
        with tempfile.TemporaryDirectory() as d:
            S.OUT = pathlib.Path(d) / "jobs.json"; S.HIST = pathlib.Path(d) / "h"
            before = json.dumps({"schema": 2, "jobs": [J("1")]}); S.OUT.write_text(before, "utf-8")
            S.run_sources = lambda cfg: ([], [FAIL("a")])
            self.assertEqual(S.main(), 1); self.assertEqual(S.OUT.read_text("utf-8"), before)
    def test_dedupe_prefers_direct(self):
        a = S.mk("Remotive", "Wix", "Backend Engineer", "Tel Aviv", "https://a/1", None, direct=False); b = S.mk("Greenhouse", "Wix", "Backend Engineer", "Tel Aviv", "https://b/1", None)
        r = S.dedupe([a, b]); self.assertEqual(len(r), 1); self.assertEqual(r[0]["source"], "Greenhouse"); self.assertIn("Remotive", r[0]["alsoOn"])

class Classify(unittest.TestCase):
    def test_israel(self):
        for loc, e in [("Tel Aviv, Israel", True), ("Remote – Worldwide", True), ("Remote – US", False), ("Berlin", False), ("", False), ("חיפה", True)]: self.assertEqual(S.israel_ok(loc), e, loc)
    def test_job_links(self):
        b = "https://x.co.il/careers/"
        self.assertFalse(S.is_job_link("/", "דף הבית", b)); self.assertFalse(S.is_job_link("/careers/", "Careers", b))
        self.assertFalse(S.is_job_link("/blog/how-to-hire-a-developer", "How to hire a developer in 2026", b))
        self.assertFalse(S.is_job_link("/about/", "About our engineering team", b)); self.assertFalse(S.is_job_link("#", "Senior Backend Developer", b))
        self.assertTrue(S.is_job_link("/careers/job/123", "Senior Backend Developer", b))
    def test_years(self):
        self.assertEqual(S.extract_years("3+ years of experience in Python"), (3, "required"))
        self.assertEqual(S.extract_years("5 years of experience is a plus"), (5, "preferred"))
        self.assertEqual(S.extract_years("7 years experience required"), (7, "required"))
        self.assertEqual(S.extract_years("We were founded 5 years ago. Call 12 people"), (None, None))
    def test_categories(self):
        self.assertEqual(S.categorize("Backend Developer"), ["Backend"]); self.assertEqual(S.categorize("Software Engineer"), ["Software (כללי)"])
        self.assertEqual(S.categorize("Account Executive"), ["לא ידוע"]); self.assertNotIn("Full Stack", S.categorize("Java Developer"))
    def test_nice_vs_required_languages(self):
        a = S.analyze("Backend Engineer", "Must know Python. Kotlin is a plus."); self.assertEqual(a["languages"], ["Python"]); self.assertEqual(a["languagesNice"], ["Kotlin"])

if __name__ == "__main__":
    unittest.main()
