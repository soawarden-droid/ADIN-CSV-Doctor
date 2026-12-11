"""Tests for ADIN CSV Doctor. Run: python3 -m unittest discover -s tests -v"""
import csv
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import csv_doctor as cd


def write(tmp, name, text):
    p = Path(tmp) / name
    p.write_text(text, encoding="utf-8")
    return p


class TestClassify(unittest.TestCase):
    def test_integer(self): self.assertEqual(cd.classify("42"), "integer")
    def test_negative_integer(self): self.assertEqual(cd.classify("-7"), "integer")
    def test_float(self): self.assertEqual(cd.classify("3.14"), "number")
    def test_scientific(self): self.assertEqual(cd.classify("1e6"), "number")
    def test_date_iso(self): self.assertEqual(cd.classify("2026-12-11"), "date")
    def test_email(self): self.assertEqual(cd.classify("a@b.co"), "email")
    def test_boolean(self): self.assertEqual(cd.classify("yes"), "boolean")
    def test_text(self): self.assertEqual(cd.classify("Kabul"), "text")
    def test_phone_like_is_text(self): self.assertEqual(cd.classify("0797-614"), "text")

    def test_missing_tokens(self):
        for tok in ("", "NA", "n/a", "null", "-", " ? ", "None"):
            self.assertTrue(cd.is_missing(tok), tok)
        self.assertFalse(cd.is_missing("0"))
        self.assertFalse(cd.is_missing("Kabul"))


class TestInferType(unittest.TestCase):
    def test_pure_integer(self):
        self.assertEqual(cd.infer_type(Counter({"integer": 5})), "integer")
    def test_int_and_float_merge(self):
        self.assertEqual(cd.infer_type(Counter({"integer": 3, "number": 2})), "number")
    def test_mostly_one_type_wins(self):
        self.assertEqual(cd.infer_type(Counter({"integer": 19, "text": 1})), "integer")
    def test_mixed(self):
        self.assertEqual(cd.infer_type(Counter({"integer": 5, "text": 5})), "mixed")
    def test_empty(self):
        self.assertEqual(cd.infer_type(Counter()), "empty")


class TestStats(unittest.TestCase):
    def test_quantile_median(self):
        self.assertEqual(cd.quantile([1, 2, 3, 4], 0.5), 2.5)
    def test_quantile_single(self):
        self.assertEqual(cd.quantile([9], 0.25), 9)
    def test_numeric_stats(self):
        s = cd.numeric_stats([10, 20, 30, 40])
        self.assertEqual((s["min"], s["max"], s["mean"], s["median"]), (10, 40, 25.0, 25.0))
    def test_outlier_detected(self):
        s = cd.numeric_stats([10, 11, 12, 11, 10, 12, 11, 9999])
        self.assertEqual(s["outliers"], 1)
        self.assertEqual(s["outlier_examples"], [9999])
    def test_no_outliers_when_flat(self):
        self.assertEqual(cd.numeric_stats([5, 5, 5])["outliers"], 0)


class TestReading(unittest.TestCase):
    def test_sniff_semicolon(self):
        self.assertEqual(cd.sniff_delimiter("a;b;c\n1;2;3"), ";")
    def test_sniff_tab(self):
        self.assertEqual(cd.sniff_delimiter("a\tb\n1\t2"), "\t")
    def test_sniff_comma_default(self):
        self.assertEqual(cd.sniff_delimiter("onlyone\nvalue"), ",")
    def test_duplicate_headers_renamed(self):
        with tempfile.TemporaryDirectory() as tmp:
            header, rows, _ = cd.read_csv(write(tmp, "x.csv", "a,a\n1,2\n"))
            self.assertEqual(header, ["a", "a_2"])
    def test_blank_header_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            header, _, _ = cd.read_csv(write(tmp, "x.csv", "a,\n1,2\n"))
            self.assertEqual(header, ["a", "column_2"])
    def test_ragged_rows_padded(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, rows, _ = cd.read_csv(write(tmp, "x.csv", "a,b,c\n1,2\n"))
            self.assertEqual(rows, [["1", "2", ""]])
    def test_bom_stripped(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.csv"
            p.write_bytes(b"\xef\xbb\xbfname\nKabul\n")
            header, _, _ = cd.read_csv(p)
            self.assertEqual(header, ["name"])
    def test_empty_file_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                cd.read_csv(write(tmp, "x.csv", "  \n"))


class TestProfile(unittest.TestCase):
    def test_clean_file_scores_100(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = cd.profile(write(tmp, "x.csv", "name,age\nAhmad,30\nSara,25\n"))
            self.assertEqual(r["quality_score"], 100)
            self.assertEqual(r["score_reasons"], [])
    def test_messy_file_loses_points_with_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = cd.profile(write(tmp, "x.csv",
                                 "name,age\nAhmad,30\nAhmad,30\n,NA\n Sara ,x\n"))
            self.assertLess(r["quality_score"], 100)
            self.assertTrue(r["score_reasons"])
            self.assertEqual(r["duplicate_rows"], 1)
    def test_column_types_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = cd.profile(write(tmp, "x.csv",
                                 "when,price,mail\n2026-01-01,10,a@b.co\n2026-01-03,,c@d.co\n"))
            cols = {c["name"]: c for c in r["column_profiles"]}
            self.assertEqual(cols["when"]["type"], "date")
            self.assertEqual(cols["when"]["date_range"]["latest"], "2026-01-03")
            self.assertEqual(cols["price"]["missing"], 1)
            self.assertEqual(cols["mail"]["type"], "email")
    def test_case_variants_found(self):
        col = cd.profile_column("city", ["Kabul", "kabul", "Herat"])
        self.assertEqual(col["case_variants"], [["Kabul", "kabul"]])
    def test_top_values(self):
        col = cd.profile_column("item", ["tea", "tea", "rice"])
        self.assertEqual(col["top_values"][0], {"value": "tea", "count": 2})
    def test_example_file(self):
        example = Path(__file__).resolve().parent.parent / "examples" / "messy-shop.csv"
        r = cd.profile(example)
        self.assertEqual(r["rows"], 14)
        self.assertEqual(r["duplicate_rows"], 1)
        self.assertEqual(r["empty_rows"], 1)
        price = next(c for c in r["column_profiles"] if c["name"] == "price_afn")
        self.assertEqual(price["numeric"]["outliers"], 1)  # the 99999 typo
        self.assertLess(r["quality_score"], 100)


class TestClean(unittest.TestCase):
    def test_clean_trims_dedupes_blanks_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write(tmp, "x.csv", "name,age\n Ahmad ,30\nAhmad,30\nSara,NA\n,\n")
            out = Path(tmp) / "clean.csv"
            stats = cd.clean(src, out)
            rows = list(csv.reader(out.open()))
            self.assertEqual(rows, [["name", "age"], ["Ahmad", "30"], ["Sara", ""]])
            self.assertEqual(stats["duplicate_rows_dropped"], 1)
            self.assertEqual(stats["empty_rows_dropped"], 1)
            self.assertEqual(stats["missing_normalized"], 1)
    def test_original_untouched_and_same_path_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write(tmp, "x.csv", "a\n1\n")
            with self.assertRaises(ValueError):
                cd.clean(src, src)
            self.assertEqual(src.read_text(), "a\n1\n")
    def test_keep_duplicates_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write(tmp, "x.csv", "a\n1\n1\n")
            stats = cd.clean(src, Path(tmp) / "o.csv", drop_duplicates=False)
            self.assertEqual(stats["rows_out"], 2)


class TestReportsAndCli(unittest.TestCase):
    def test_html_report_escapes_and_contains_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = cd.profile(write(tmp, "x.csv", "name\n<script>alert(1)</script>\n"))
            page = cd.render_html(r)
            self.assertIn("ADIN CSV Doctor", page)
            self.assertNotIn("<script>alert", page)
            self.assertIn("&lt;script&gt;", page)
    def test_text_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = cd.profile(write(tmp, "x.csv", "a,b\n1,2\n"))
            self.assertIn("Quality score: 100/100", cd.render_text(r))
    def test_cli_check_json_and_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write(tmp, "x.csv", "a\n1\n1\n, \n")
            self.assertEqual(cd.main(["check", str(src), "--json"]), 0)
            self.assertEqual(cd.main(["check", str(src), "--fail-under", "99"]), 1)
            self.assertEqual(cd.main(["check", str(src), "--fail-under", "10"]), 0)
    def test_cli_missing_file_exit_2(self):
        self.assertEqual(cd.main(["check", "/nonexistent/nope.csv"]), 2)
    def test_cli_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write(tmp, "x.csv", "a\n 1 \n")
            out = Path(tmp) / "o.csv"
            self.assertEqual(cd.main(["clean", str(src), "-o", str(out)]), 0)
            self.assertEqual(out.read_text().strip().splitlines()[-1], "1")
    def test_report_is_json_serializable(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = cd.profile(write(tmp, "x.csv", "a,b\n1,x\n2,y\n"))
            json.loads(json.dumps(r))  # must not raise


if __name__ == "__main__":
    unittest.main()
