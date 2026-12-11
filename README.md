# ADIN CSV Doctor

**Is this CSV file safe to trust? Find out in one command — then clean it safely.**

![CSV Doctor report preview](screenshot.png)
*Preview rendered from the real report data for `examples/messy-shop.csv`. The tool also writes a shareable HTML report (`--html`).*

## The problem

Almost every real dataset arrives messy: duplicate rows, missing values written five different ways (`NA`, `null`, `-`, blank), stray spaces, `Kabul` vs `kabul` vs `KABUL`, and one price typed as `99999` instead of `120`. Surveys of data workers consistently find that cleaning and preparing data takes a large share of the job — around 45% in Anaconda's 2020 survey of 2,360 respondents, and higher in earlier CrowdFlower surveys. Worse, if you skip the check, every average and total you compute is quietly wrong.

## What it does

`check` profiles your file and gives a **quality score (0–100)** with a plain-words reason for every point lost:

- Detects the delimiter automatically (comma, semicolon, tab, pipe) and handles BOM, duplicate/blank headers, and ragged rows
- Infers each column's type: integer, number, date, boolean, email, text, or mixed
- Counts missing cells (including `NA`/`null`/`-` style tokens), exact duplicate rows, and empty rows
- Numeric columns: min, max, mean, median, standard deviation, quartiles, and **outliers** (IQR rule) — the `99999` typo gets flagged
- Date columns: earliest/latest; text columns: top values and same-word-different-capitals warnings
- Output as readable text, `--json` for scripts, or a self-contained dark `--html` report you can share
- `--fail-under 80` turns it into a CI quality gate (exit code 1 when the score is too low)

`clean` writes a **cleaned copy** — trims stray spaces, blanks missing tokens, drops empty and exact-duplicate rows, and reports exactly what changed. It refuses to overwrite your original file.

Everything is Python standard library only. No installs, no network — your data never leaves your computer.

## How to use

```bash
# Check a file (try the included messy example)
python3 csv_doctor.py check examples/messy-shop.csv

# Machine-readable output / shareable report / CI gate
python3 csv_doctor.py check data.csv --json
python3 csv_doctor.py check data.csv --html report.html
python3 csv_doctor.py check data.csv --fail-under 80

# Write a cleaned copy (original untouched)
python3 csv_doctor.py clean data.csv -o data-clean.csv
python3 csv_doctor.py clean data.csv -o data-clean.csv --keep-duplicates
```

Example result on the included file: score **77/100** ("Usable, but fix the notes below first"), 1 duplicate row, 1 empty row, 10 missing cells, capital-letter variants in `city`, and the `99999` price flagged as an outlier. After `clean`, the same file scores **95/100**.

Exit codes: `0` ok · `1` quality gate failed · `2` file/usage error.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

**43/43 tests pass** — type classification, type inference, statistics/outliers, delimiter sniffing, BOM and ragged rows, profiling and scoring, cleaning safety (original never overwritten), HTML escaping, and CLI exit codes.

## Honest status

Working v1.0.0, built and tested 2026-12-11. Known limits: it reads the whole file into memory (fine for everyday CSVs, not multi-GB files), date detection covers common formats, and `clean` deliberately does **not** guess-fix values like `kabul` → `Kabul` or delete outliers — it reports them so a human decides.

## License

MIT — see [LICENSE](LICENSE).

Built by ADIN — adin-company.netlify.app
