#!/usr/bin/env python3
"""ADIN CSV Doctor — profile and safely clean a messy CSV file.

Standard library only. No network. Your file never leaves your computer.

    python3 csv_doctor.py check  data.csv
    python3 csv_doctor.py check  data.csv --json
    python3 csv_doctor.py check  data.csv --html report.html
    python3 csv_doctor.py check  data.csv --fail-under 80   # CI quality gate
    python3 csv_doctor.py clean  data.csv -o data-clean.csv

Exit codes: 0 = ok, 1 = quality gate failed, 2 = file/usage error.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import json
import math
import re
import statistics
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

MISSING_TOKENS = {"", "na", "n/a", "null", "none", "nil", "-", "--", "?", "missing"}
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y",
                "%m/%d/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
INT_RE = re.compile(r"^[+-]?\d+$")
FLOAT_RE = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")


# ---------------------------------------------------------------- reading

def sniff_delimiter(sample: str) -> str:
    """Pick the delimiter that splits the header into the most fields."""
    first = next((ln for ln in sample.splitlines() if ln.strip()), "")
    best, best_count = ",", 1
    for cand in (",", ";", "\t", "|"):
        count = first.count(cand) + 1
        if count > best_count:
            best, best_count = cand, count
    return best


def read_csv(path: Path) -> tuple[list[str], list[list[str]], str]:
    """Return (header, rows, delimiter). Rows are padded/truncated to the
    header width; raggedness is reported separately by the profiler."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if not text.strip():
        raise ValueError("file is empty")
    delimiter = sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    raw = [row for row in reader]
    header = [h.strip() or f"column_{i+1}" for i, h in enumerate(raw[0])]
    # De-duplicate repeated header names: name, name_2, name_3 ...
    seen: Counter = Counter()
    unique_header = []
    for h in header:
        seen[h] += 1
        unique_header.append(h if seen[h] == 1 else f"{h}_{seen[h]}")
    width = len(unique_header)
    rows = [(row + [""] * width)[:width] for row in raw[1:]]
    return unique_header, rows, delimiter


# ------------------------------------------------------------- type logic

def is_missing(value: str) -> bool:
    return value.strip().lower() in MISSING_TOKENS


def parse_date(value: str):
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


def classify(value: str) -> str:
    """One cell -> integer | number | date | boolean | email | text."""
    v = value.strip()
    if INT_RE.match(v):
        return "integer"
    if FLOAT_RE.match(v):
        return "number"
    if v.lower() in ("true", "false", "yes", "no"):
        return "boolean"
    if EMAIL_RE.match(v):
        return "email"
    if parse_date(v) is not None:
        return "date"
    return "text"


def infer_type(kinds: Counter) -> str:
    """Column type from its cell kinds. Integers+numbers merge to number."""
    if not kinds:
        return "empty"
    merged = Counter()
    for kind, n in kinds.items():
        merged["number" if kind in ("integer", "number") else kind] += n
    top, top_n = merged.most_common(1)[0]
    if top_n / sum(merged.values()) >= 0.9:
        # Integers with no true decimals keep the sharper name.
        if top == "number" and "number" not in kinds:
            return "integer"
        return top
    return "mixed"


def quantile(sorted_vals: list[float], q: float) -> float:
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return sorted_vals[int(pos)]
    return sorted_vals[lo] * (hi - pos) + sorted_vals[hi] * (pos - lo)


def numeric_stats(values: list[float]) -> dict:
    s = sorted(values)
    q1, med, q3 = quantile(s, 0.25), quantile(s, 0.5), quantile(s, 0.75)
    iqr = q3 - q1
    outliers = [v for v in s if v < q1 - 1.5 * iqr or v > q3 + 1.5 * iqr] if iqr else []
    return {
        "count": len(s), "min": s[0], "max": s[-1],
        "mean": round(statistics.fmean(s), 6), "median": med,
        "stdev": round(statistics.pstdev(s), 6) if len(s) > 1 else 0.0,
        "q1": q1, "q3": q3, "outliers": len(outliers),
        "outlier_examples": outliers[:5],
    }


# -------------------------------------------------------------- profiling

def profile_column(name: str, cells: list[str]) -> dict:
    total = len(cells)
    missing = sum(1 for c in cells if is_missing(c))
    present = [c for c in cells if not is_missing(c)]
    kinds = Counter(classify(c) for c in present)
    col_type = infer_type(kinds)
    stripped = [c.strip() for c in present]
    counts = Counter(stripped)
    col = {
        "name": name,
        "type": col_type,
        "rows": total,
        "missing": missing,
        "missing_pct": round(100 * missing / total, 2) if total else 0.0,
        "unique": len(counts),
        "duplicate_values": sum(n - 1 for n in counts.values() if n > 1),
        "whitespace_cells": sum(1 for c in present if c != c.strip()),
        "top_values": [{"value": v, "count": n} for v, n in counts.most_common(5)],
        "kinds": dict(kinds),
    }
    if col_type in ("integer", "number"):
        nums = [float(c) for c in stripped if classify(c) in ("integer", "number")]
        if nums:
            col["numeric"] = numeric_stats(nums)
        col["non_numeric"] = len(stripped) - len(nums)
    if col_type == "date":
        dates = [d for d in (parse_date(c) for c in stripped) if d]
        if dates:
            col["date_range"] = {"earliest": min(dates).date().isoformat(),
                                 "latest": max(dates).date().isoformat()}
    # Same word written with different capital letters, e.g. Kabul / kabul.
    by_lower: dict[str, set] = {}
    for v in counts:
        by_lower.setdefault(v.lower(), set()).add(v)
    col["case_variants"] = sorted(
        sorted(variants) for variants in by_lower.values() if len(variants) > 1)[:5]
    return col


def quality_score(report: dict) -> tuple[int, list[str]]:
    """0-100 with plain-words reasons for every point lost."""
    score, reasons = 100.0, []
    rows = max(report["rows"], 1)
    cells = max(rows * max(report["columns"], 1), 1)

    missing_pct = 100 * report["missing_cells"] / cells
    if missing_pct:
        loss = min(30.0, missing_pct * 0.6)
        score -= loss
        reasons.append(f"-{loss:.0f}  {missing_pct:.1f}% of cells are missing/empty")
    if report["duplicate_rows"]:
        loss = min(20.0, 100 * report["duplicate_rows"] / rows * 0.8)
        score -= loss
        reasons.append(f"-{loss:.0f}  {report['duplicate_rows']} exact duplicate row(s)")
    if report["empty_rows"]:
        loss = min(10.0, 100 * report["empty_rows"] / rows)
        score -= loss
        reasons.append(f"-{loss:.0f}  {report['empty_rows']} completely empty row(s)")
    mixed = [c["name"] for c in report["column_profiles"] if c["type"] == "mixed"]
    if mixed:
        loss = min(15.0, 5.0 * len(mixed))
        score -= loss
        reasons.append(f"-{loss:.0f}  mixed-type column(s): {', '.join(mixed)}")
    ws = sum(c["whitespace_cells"] for c in report["column_profiles"])
    if ws:
        loss = min(5.0, 100 * ws / cells)
        score -= loss
        reasons.append(f"-{loss:.0f}  {ws} cell(s) have stray leading/trailing spaces")
    case_cols = [c["name"] for c in report["column_profiles"] if c["case_variants"]]
    if case_cols:
        loss = min(5.0, 2.0 * len(case_cols))
        score -= loss
        reasons.append(f"-{loss:.0f}  same word, different capitals in: {', '.join(case_cols)}")
    if report["ragged_rows"]:
        loss = min(10.0, 100 * report["ragged_rows"] / rows)
        score -= loss
        reasons.append(f"-{loss:.0f}  {report['ragged_rows']} row(s) have the wrong number of fields")
    return max(0, round(score)), reasons


def profile(path: Path) -> dict:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    header, rows, delimiter = read_csv(path)
    # Ragged = original field count != header width (before padding).
    raw = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    width = len(header)
    ragged = sum(1 for r in raw[1:] if len(r) != width)
    empty_rows = sum(1 for r in rows if all(is_missing(c) for c in r))
    seen, dup_rows = set(), 0
    for r in rows:
        key = tuple(c.strip() for c in r)
        if key in seen:
            dup_rows += 1
        seen.add(key)
    columns = [profile_column(header[i], [r[i] for r in rows])
               for i in range(width)]
    report = {
        "file": path.name, "delimiter": delimiter,
        "rows": len(rows), "columns": width, "header": header,
        "duplicate_rows": dup_rows, "empty_rows": empty_rows,
        "ragged_rows": ragged,
        "missing_cells": sum(c["missing"] for c in columns),
        "column_profiles": columns,
    }
    score, reasons = quality_score(report)
    report["quality_score"] = score
    report["score_reasons"] = reasons
    report["verdict"] = ("Clean and ready to use." if score >= 90 else
                         "Usable, but fix the notes below first." if score >= 70 else
                         "Messy. Clean it before you trust any number from it.")
    return report


# --------------------------------------------------------------- cleaning

def clean(path: Path, out: Path, drop_duplicates: bool = True,
          normalize_missing: bool = True) -> dict:
    if path.resolve() == out.resolve():
        raise ValueError("output must be a different file — the original is never overwritten")
    header, rows, delimiter = read_csv(path)
    stats = {"rows_in": len(rows), "trimmed_cells": 0, "missing_normalized": 0,
             "empty_rows_dropped": 0, "duplicate_rows_dropped": 0}
    cleaned, seen = [], set()
    for row in rows:
        new = []
        for cell in row:
            trimmed = cell.strip()
            if trimmed != cell:
                stats["trimmed_cells"] += 1
            if normalize_missing and is_missing(trimmed) and trimmed != "":
                stats["missing_normalized"] += 1
                trimmed = ""
            new.append(trimmed)
        if all(c == "" for c in new):
            stats["empty_rows_dropped"] += 1
            continue
        key = tuple(new)
        if drop_duplicates and key in seen:
            stats["duplicate_rows_dropped"] += 1
            continue
        seen.add(key)
        cleaned.append(new)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, delimiter=delimiter)
        writer.writerow(header)
        writer.writerows(cleaned)
    stats["rows_out"] = len(cleaned)
    stats["output"] = str(out)
    return stats


# -------------------------------------------------------------- reporting

def fmt_num(x) -> str:
    return f"{x:g}" if isinstance(x, (int, float)) else str(x)


def render_text(r: dict) -> str:
    lines = [
        f"ADIN CSV Doctor — {r['file']}",
        f"Rows: {r['rows']}   Columns: {r['columns']}   "
        f"Delimiter: {r['delimiter']!r}",
        f"Quality score: {r['quality_score']}/100 — {r['verdict']}",
    ]
    lines += [f"  {reason}" for reason in r["score_reasons"]] or ["  No problems found."]
    lines.append("")
    for c in r["column_profiles"]:
        lines.append(f"[{c['name']}]  type={c['type']}  missing={c['missing']} "
                     f"({c['missing_pct']}%)  unique={c['unique']}")
        if "numeric" in c:
            n = c["numeric"]
            lines.append(f"    min {fmt_num(n['min'])}  max {fmt_num(n['max'])}  "
                         f"mean {fmt_num(n['mean'])}  median {fmt_num(n['median'])}  "
                         f"outliers {n['outliers']}")
        if "date_range" in c:
            d = c["date_range"]
            lines.append(f"    dates {d['earliest']} .. {d['latest']}")
        if c["top_values"]:
            top = ", ".join(f"{t['value']}×{t['count']}" for t in c["top_values"][:3])
            lines.append(f"    top: {top}")
        for variants in c["case_variants"]:
            lines.append(f"    capitals differ: {' / '.join(variants)}")
    return "\n".join(lines)


def render_html(r: dict) -> str:
    esc = html.escape
    score = r["quality_score"]
    color = "#2ecc71" if score >= 90 else "#f5b041" if score >= 70 else "#e74c3c"
    reasons = "".join(f"<li>{esc(x)}</li>" for x in r["score_reasons"]) or "<li>No problems found.</li>"
    cards = []
    for c in r["column_profiles"]:
        extra = ""
        if "numeric" in c:
            n = c["numeric"]
            extra = (f"<p>min <b>{fmt_num(n['min'])}</b> · max <b>{fmt_num(n['max'])}</b> · "
                     f"mean <b>{fmt_num(n['mean'])}</b> · median <b>{fmt_num(n['median'])}</b> · "
                     f"outliers <b>{n['outliers']}</b></p>")
        if "date_range" in c:
            extra += f"<p>dates {c['date_range']['earliest']} .. {c['date_range']['latest']}</p>"
        top = "".join(
            f'<div class="bar-row"><span>{esc(t["value"])}</span>'
            f'<div class="bar"><i style="width:{max(4, 100*t["count"]/max(c["top_values"][0]["count"],1)):.0f}%"></i></div>'
            f'<b>{t["count"]}</b></div>' for t in c["top_values"])
        cards.append(
            f'<section class="card"><h3>{esc(c["name"])} <em>{esc(c["type"])}</em></h3>'
            f'<p>missing <b>{c["missing"]}</b> ({c["missing_pct"]}%) · unique <b>{c["unique"]}</b></p>'
            f"{extra}{top}</section>")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>CSV Doctor — {esc(r['file'])}</title><style>
body{{font-family:system-ui,sans-serif;background:#10141c;color:#e8ecf3;margin:0;padding:32px}}
.wrap{{max-width:980px;margin:auto}} h1{{margin:0 0 4px}} .sub{{color:#9aa7bd}}
.score{{display:flex;gap:24px;align-items:center;background:#171d29;border-radius:16px;padding:24px;margin:24px 0}}
.ring{{width:120px;height:120px;border-radius:50%;flex:none;display:grid;place-items:center;
background:conic-gradient({color} {score*3.6:.0f}deg,#262f42 0)}}
.ring b{{background:#171d29;width:92px;height:92px;border-radius:50%;display:grid;place-items:center;font-size:30px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px}}
.card{{background:#171d29;border-radius:14px;padding:18px}} .card h3{{margin:0 0 8px}}
.card em{{color:{color};font-style:normal;font-size:13px;text-transform:uppercase}}
.card p{{color:#c3cbdb;margin:6px 0}} .bar-row{{display:grid;grid-template-columns:1fr 90px 28px;gap:8px;align-items:center;margin:5px 0;font-size:13px}}
.bar{{background:#262f42;height:9px;border-radius:99px}} .bar i{{display:block;height:100%;background:{color};border-radius:99px}}
footer{{color:#9aa7bd;margin-top:28px;font-size:13px}}</style></head><body><div class="wrap">
<h1>ADIN CSV Doctor</h1><p class="sub">{esc(r['file'])} · {r['rows']} rows · {r['columns']} columns ·
{r['duplicate_rows']} duplicate rows · {r['missing_cells']} missing cells</p>
<div class="score"><div class="ring"><b>{score}</b></div><div>
<h2>{esc(r['verdict'])}</h2><ul>{reasons}</ul></div></div>
<div class="grid">{''.join(cards)}</div>
<footer>Built by ADIN — adin-company.netlify.app · Generated locally, no data left this computer.</footer>
</div></body></html>"""


# -------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="csv-doctor", description=__doc__)
    parser.add_argument("--version", action="version", version=f"csv-doctor {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="profile a CSV and score its quality")
    p_check.add_argument("file")
    p_check.add_argument("--json", action="store_true", help="print JSON instead of text")
    p_check.add_argument("--html", metavar="OUT", help="also write an HTML report")
    p_check.add_argument("--fail-under", type=int, metavar="SCORE",
                         help="exit 1 if quality score is below SCORE (CI gate)")

    p_clean = sub.add_parser("clean", help="write a cleaned copy (original untouched)")
    p_clean.add_argument("file")
    p_clean.add_argument("-o", "--output", required=True)
    p_clean.add_argument("--keep-duplicates", action="store_true")
    p_clean.add_argument("--keep-missing-tokens", action="store_true",
                         help="keep NA/null/- as-is instead of blanking them")

    args = parser.parse_args(argv)
    path = Path(args.file)
    if not path.is_file():
        print(f"error: no such file: {path}", file=sys.stderr)
        return 2
    try:
        if args.command == "check":
            report = profile(path)
            if args.html:
                Path(args.html).write_text(render_html(report), encoding="utf-8")
            print(json.dumps(report, indent=2) if args.json else render_text(report))
            if args.fail_under is not None and report["quality_score"] < args.fail_under:
                print(f"quality gate failed: {report['quality_score']} < {args.fail_under}",
                      file=sys.stderr)
                return 1
            return 0
        stats = clean(path, Path(args.output),
                      drop_duplicates=not args.keep_duplicates,
                      normalize_missing=not args.keep_missing_tokens)
        print(f"Cleaned {stats['rows_in']} -> {stats['rows_out']} rows "
              f"({stats['duplicate_rows_dropped']} duplicates dropped, "
              f"{stats['empty_rows_dropped']} empty dropped, "
              f"{stats['trimmed_cells']} cells trimmed, "
              f"{stats['missing_normalized']} missing tokens blanked)")
        print(f"Wrote {stats['output']} — original untouched.")
        return 0
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
