<div align="center">

# AutoETL

**A local ETL tool that turns documents and spreadsheets into databases**

Extract text and tables from PDF, Hancom (HWP/HWPX) and Office files, design and load databases from many Excel/CSV files, and search original text without a vector DB.<br>
Everything runs on your own PC by default. When reading documents, only regions that code cannot read, such as scans and charts, go to an AI model you choose.

[![CI](https://github.com/bullbearbull/AutomaticETL/actions/workflows/ci.yml/badge.svg)](https://github.com/bullbearbull/AutomaticETL/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-Apache--2.0-green)
![Version](https://img.shields.io/badge/version-0.4.0-orange)

[![Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Reliability Rating](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=reliability_rating)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Security Rating](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=security_rating)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Maintainability Rating](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=sqale_rating)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Bugs](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=bugs)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Vulnerabilities](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=vulnerabilities)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Code Smells](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=code_smells)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Duplicated Lines (%)](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=duplicated_lines_density)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Coverage](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=coverage)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)

[한국어](README.md) · [Quick Start](#quick-start) · [Usage](#usage) · [Parser Details](src/autoetl/parser/README.md) · [Changelog](CHANGELOG.md)

<img src="assets/usage.gif" alt="Five scenes from the web screen, in Korean: add three practice tables, check the columns that look like personal data and the links between tables, then save a DB file with the personal data masked." width="880">

<sub>Add your tables, check what was found, and save. No files at hand? The <b>예제로 해보기</b> (Try an example) button opens made-up data. The screen is in Korean.</sub>

</div>

## At a Glance

A document parser and ETL tool that runs locally on your own computer.  
Deterministic code extracts digital text and native tables from PDF, Microsoft Office, and Korean Hancom (HWP/HWPX) documents first, and only routes cropped visual regions (scanned pages, charts, diagrams, formulas) to optional AI models (ONNX layout detection + OCR/VLM).

| Feature | Input | Output |
| --- | --- | --- |
| **Extract text & tables**<br>`parse` | PDF · HWP/HWPX · Word · PowerPoint · Excel | Markdown body, per-table CSV files, one Excel workbook with a sheet per table, RAG chunks, routing report |
| **Build a DB from Excel/CSV**<br>`analyze` · `load` | Several CSV · TSV · XLSX files | Column roles and table links (PK/FK), PostgreSQL DDL, ERD, load plan, loading into SQLite · DuckDB · PostgreSQL |
| **Search documents**<br>`index` · `query` | Several documents or a folder | Full original sections with evidence, SQL over tables inside documents |
| **Tidy one folder**<br>`ui` · `folder` | One folder with tables and documents mixed together | Tables in a SQLite DB, documents in a search index. While the screen is running, new and changed files go in by themselves |
| **Connect an agent**<br>`agent` · `mcp` | The folder tidied above | Agents such as Claude Code, Codex, and Hermes ask the tables in SQL and, if you allow it, search and read the documents. Read-only, with personal data masked |

All four run without an AI model. Scan and chart reading (OCR/VLM) and search re-ranking (CPU reranker) are optional and turned on only when needed.

<details>
<summary><b>Current status and feature details</b> (<code>v0.4.0</code>)</summary>

> Current version: **`v0.4.0`**, installed from [npm](https://www.npmjs.com/package/automatics) or [PyPI](https://pypi.org/project/automaticetl/).
> - **Document parser (`parse`, `ui`, `doctor`)**: ready to use across 8 formats, with RAG chunking, folder batching, a local web UI, and optional ONNX layout / OCR-VLM backends.
> - **Deterministic Structured ETL (`analyze`, `ui`)**: zero-AI (0MB) multi-file CSV/TSV/XLSX analysis — missing values, 10-role column classification, structured string pattern decomposition, cross-table FKs (including hidden string-slot FKs), optimal PK selection, verified PostgreSQL DDL, Mermaid ERD, and topological Load Plan.
> - **Original-Text Document Index & Retrieval (`index`, `query`)**: VectorDB-free, LLM-free **SQLite FTS5 (Korean 2-gram) + outline tree + sandboxed DuckDB table SQL** (0MB default) plus optional **ultra-lightweight CPU ONNX Cross-Encoder reranker** (100M–280M) returning full unbroken original-text `EvidencePack`s and agent/MCP tool schemas.
> - **Web screen (`autoetl ui`)**: the first tab (My files) tidies the files you put into one folder. Three tabs (Extract text & tables · Build a DB from Excel/CSV · Search documents) follow the same **Add → Review & adjust → Export** steps, and Settings has its own tab.

</details>

## Screens

<table>
<tr>
<td width="50%" valign="top"><img src="assets/screenshot-folder.png" alt="The My files tab, showing where the folder is and a card asking whether to join two tables with the same columns."><br><sub><b>My files</b>. Tidies the files you put into one folder by itself, and asks only what it cannot decide.</sub></td>
<td width="50%" valign="top"><img src="assets/screenshot-extract.png" alt="The Extract text and tables tab, showing two tables read page by page from a PDF report."><br><sub><b>Extract text &amp; tables</b>. Each table in a PDF report is read page by page, ready to copy into Excel or save as a ZIP.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img src="assets/screenshot-database.png" alt="The Build a DB from Excel/CSV tab, showing the column structure of a customer table and columns that look like personal data."><br><sub><b>Build a DB from Excel/CSV</b>. Finds column roles and links between tables, and flags columns that look like personal data.</sub></td>
<td width="50%" valign="top"><img src="assets/screenshot-search.png" alt="The Search documents tab, showing two matches for a retention-period query with the original passage as evidence."><br><sub><b>Search documents</b>. Shows each match with its document name, page, and place in the outline.</sub></td>
</tr>
</table>

<sub>The screen is in Korean. All files and values shown are made-up practice examples.</sub>

## Quick Start

With [Node.js](https://nodejs.org/), one line opens the screen. You do not need Python.

```bash
npx automatics
```

The first run creates an `Automatics/자료` folder in your home folder. Press **폴더 열기** (Open folder) on the screen and put Excel files or documents in it: while the screen is running, tables go into a DB and documents into a search index by themselves. To read just one file right away, drop it on one of the other tabs.

If you use Python, install it like this.

```bash
# Install (Python 3.10+, Windows · macOS · Linux)
pip install automaticetl

# Open the web screen (http://127.0.0.1:8765/)
autoetl ui

# Or use the command line
autoetl parse report.pdf --out ./out                # extract text and tables
autoetl analyze ./sales_data --out ./etl_plan       # design a DB from Excel/CSV
autoetl load ./sales_data --db ./warehouse.sqlite   # load into a DB
autoetl index ./docs --out ./doc_index.sqlite       # index documents
autoetl query ./doc_index.sqlite "retention period" # search original text
autoetl folder sync                                 # tables to a DB, documents to an index
```

## Security & Personal Data

**While you use it**

- **It runs only on your computer.** The screen opens on this computer only (`127.0.0.1`) and needs an access token that is made anew each time it starts. Requests sent from other websites are refused.
- **By default, it does not send your files anywhere.** Sending images to an external AI is off, and turns on only when you give an address and an explicit option.
- **Agents see only what you let them.** When you connect an agent such as Claude Code, what it reads may be sent to the company behind its AI. Nothing is connected until you ask, and documents need a separate yes.
- **It can mask personal data as it saves.** It points out columns that look like personal data and asks before saving whether to mask them. Columns that link tables become codes made with a secret key kept on this computer (HMAC-SHA-256), so the links survive without the original values.

Saved DB files and the file history kept on this computer are not encrypted. If you work with unmasked data, also turn on disk encryption (FileVault, BitLocker). Only the columns it finds are masked, so please check them before you save.

**With every change and release**

- **Every change goes through security checks.** CodeQL, SonarCloud, tests on three operating systems, and a dependency license check must pass before anything reaches `main`.
- **Leaked keys are blocked and vulnerable libraries are flagged.** GitHub secret scanning with push protection and Dependabot security updates are on.
- **Releases use no stored password or token.** GitHub Actions builds the package, a person approves it, and it goes to PyPI and npm with a signature showing which code it was built from.

Found a vulnerability? Please report it privately as described in the [security policy](SECURITY.md).

---

## Architecture & Where AI Models Run

![AutoETL Architecture](assets/architecture.en.svg)

Instead of sending every page to an expensive VLM, AutoETL runs a format-native parser and structural router first. Digital text and native tables bypass AI completely; **only cropped scans, charts, diagrams, and formulas enter the AI stage**.

### AI Integration Points & Supported Models

| Stage | What it does | Supported models & backends | CLI flags |
| --- | --- | --- | --- |
| **Deterministic Structured ETL** *(0MB AI)* | Multi-file CSV/TSV/XLSX profiling, 10-role column typing, string pattern decomposition, internal/cross-table FKs, PK selection, PII sensitivity detection, DuckDB trial-load verification, verified PostgreSQL DDL (`IDENTITY`, `PARTITION BY`, `COMMENT ON COLUMN`) & topological Load Plan | **No AI model required** (sandboxed DuckDB trial load + `sqlglot` DDL verification + deterministic stats/regex/PII engine) | `autoetl analyze <dir\|files...> --out ./etl_plan` |
| **Original-Text Doc Index + Optional Reranker** *(0MB default)* | VectorDB-free SQLite FTS5 (Korean 2-gram + optional synonyms) + outline tree + DuckDB table SQL returning full original sections without generative synthesis, with optional CPU Cross-Encoder Top-20 reranking | **Default 0MB**: SQLite FTS5 BM25 + Outline + DuckDB SQL<br>**Optional CPU ONNX Reranker**: `jina-reranker-v2-base-multilingual` (INT8 ~280MB), `bge-reranker-v2-m3(-ko)` (INT8 ~280MB), `bge-reranker-base` (~110MB) | `autoetl index <dir> --out ./doc.sqlite [--replace]`<br>`autoetl query ./doc.sqlite "question" [--synonyms ...] [--reranker onnx ...]` |
| **AI 1 — Layout Object Detection** | Splits scanned PDFs or image slides into typed regions (tables, charts, formulas, text) before OCR/VLM | **ONNX** (`onnxruntime`): `PP-DocLayoutV2`, `PP-DocLayoutV3`, `PP-DocLayout_plus-L`, `DocLayNet`, `PubLayNet`<br>**HTTP**: local/internal layout detection service<br>*(Built-in `heuristic` pixel detector works with zero model files)* | `--layout-detector onnx\|http\|heuristic`<br>`--layout-label-preset` |
| **AI 2 — OCR & VLM Understanding** | Converts cropped scans, charts, diagrams, and equations into Markdown and tables | **Specialized OCR-VLMs** *(auto-detected from model name with built-in task prompts)*: `PaddleOCR-VL` (0.9B), `GLM-OCR` (0.9B), `DeepSeek-OCR` (3B)<br>**General VLMs**: any Vision model on Ollama / vLLM / llama-server / LM Studio (e.g. `Qwen2.5-VL`), or external OpenAI-compatible APIs (`gpt-4o`)<br>**Hybrid**: routes plain text scans to local `Tesseract` and only charts/figures to VLM | `--vision ollama\|openai-compat\|hybrid\|tesseract`<br>`--vision-model`<br>`--vision-prompt-preset auto` |

- Lightweight OCR-VLMs (`PaddleOCR-VL`, `GLM-OCR`, `DeepSeek-OCR`) are detected automatically from `--vision-model`, switching to their official short task triggers (`OCR:`, `Table Recognition:`, etc.) and output cleaners.
- Only loopback (`127.0.0.1`) and registered internal endpoints are allowed by default. Sending crops to an external API requires `--allow-external-vision` and an env var name (`--vision-api-key-env`). The same applies to Ollama cloud models (`name:cloud`): the address is local, but the model runs on an internet server.

---

## Install

Pick one of the two. The screen and the commands are the same, and both use the same file history and settings.

| | npm edition | PyPI edition |
| --- | --- | --- |
| You need | Node.js 18+ | Python 3.10+ |
| Runs on | Windows x64, macOS (Apple silicon, Intel), Linux x64 and arm64 (glibc) | Windows, macOS, Linux |
| Direct save to PostgreSQL, ONNX models | No | Yes, with extra packages |

### npm edition

```bash
npx automatics                 # open the screen without installing
npm install -g automatics      # install it
automatics                     # open the screen
automatics parse report.pdf    # every autoetl command below works the same way
```

The first run downloads 50-60 MB. Python and the libraries are included, so there is nothing else to install.

### PyPI edition

```bash
pip install automaticetl
```

If you installed `0.3.0-beta.1` or earlier, uninstall it first. The package is now named `automaticetl` instead of `autoetl`, and keeping both makes them share the same files. The `autoetl` command and `import autoetl` stay the same.

```bash
pip uninstall autoetl        # installed with uv: uv tool uninstall autoetl
```

With [uv](https://docs.astral.sh/uv/) you can also run it without installing:

```bash
uvx automaticetl ui
```

For local development with [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/bullbearbull/AutomaticETL.git
cd AutomaticETL
uv sync
```

---

## Usage

Click an item to expand its commands and outputs.

<details>
<summary><b>1. Multi-table deterministic ETL analysis & DB load planning (0MB AI)</b></summary>

Pass multiple CSV/TSV/XLSX files or a directory to inspect column roles, missingness, structured string decompositions (literal parts vs variable slots), cross-table FKs (including hidden FKs inside string slots), optimal PKs, verified PostgreSQL DDL, and a topological Load Plan:

```bash
autoetl analyze ./sales_data --purpose oltp --out ./etl_plan
autoetl analyze branches.csv customers.csv orders.xlsx --purpose analytics --out ./etl_plan
autoetl analyze ./sales_data --format ddl   # verified PostgreSQL DDL to stdout
autoetl analyze ./sales_data --format erd   # Mermaid ERD to stdout

# Load directly into SQLite / DuckDB / optional PostgreSQL with 4 default _etl_* lineage tables
autoetl load ./sales_data --db ./warehouse.sqlite --mask-pii
autoetl load ./sales_data --db ./analytics.duckdb --engine duckdb --purpose analytics
autoetl load ./filings --db ./filings.duckdb --engine duckdb  # a folder of original XBRL filing ZIPs (Korea DART, US SEC)
autoetl catalog ./warehouse.sqlite                       # inspect batches, dataset IDs, kinds & quarantine
autoetl catalog ./warehouse.sqlite --rollback <batch_id> # safely roll back a batch in reverse FK order
```

Writing to `--out ./etl_plan` produces 6 files:

```text
etl_plan/
├── ddl.sql              # sqlglot-verified PostgreSQL CREATE TABLE + INDEX statements
├── load_plan.json       # topological load order, UPSERT/WATERMARK/APPEND policies, column transforms & extraction expressions
├── relations.json       # internal FDs/correlations/derivations/hierarchies, cross-table FKs & PK scores
├── analysis_bundle.json # complete typed analysis contract JSON
├── erd.mmd              # Mermaid erDiagram
└── analysis_report.md   # Korean-language Markdown report on column classification, missing values, string-pattern decomposition and the load plan
```

None of these 6 files, nor the `--format json` / `report` output, contains individual values from personal-information columns (columns detected by S7 or confirmed for masking/hashing): top values, min/max, date ranges and string-pattern literals are omitted. Column names, classifications, counts and rates are kept. Exception: `mask` is not applied to primary- or foreign-key columns (a warning tells you to use `hash` instead), so such a key column keeps its values in these files unless S7 also detected it. Use `hash` to hide a key.

Loading via `autoetl load` or the Web UI **Save to DB** tab automatically creates 4 default management/lineage tables (`_etl_load_batches`, `_etl_datasets`, `_etl_column_registry`, `_etl_quarantine_rows`) and attaches per-row audit columns (`_etl_batch_id`, `_etl_dataset_id`, `_etl_loaded_at`) for full load-time tracking, dataset IDs, dataset kind classification, column dictionary, duplicate-file skipping, schema drift detection, quarantine isolation, and safe batch rollback. For programs that read the result, [the format document](docs/loaded-database-format.md) (in Korean) explains every table and column, with example queries.

In a CSV file, cells that contain a comma or a line break must be in double quotes. A row whose number of cells differs from the header row is not saved, because its values could land in the wrong columns; the result tells you which line of the file it is. Fix that line in a text editor. If you open the file in a spreadsheet and save it again, every line gets the same number of cells: the values stay in the wrong columns, and the bad line can no longer be found. If you have the original Excel file (`.xlsx`), you can load that instead of the CSV.

The first line of a CSV file or an Excel table is read as the column titles. If the first line is a document name, a date, or a heading over several columns, the title line is looked for below it. The result says so if two or more lines were read as titles, if the table seems to have no title line, or if at least half of the columns have no title: please check that the table was read correctly. Columns without a title are named by their position, such as `col_1` and `col_2`. Titles are also used to find the columns that hold personal information, so put a title line at the top and give every column a title if you can.

#### Save original filings (XBRL) as tables

Original filing ZIPs from Korea's DART and the US SEC are opened without an internet connection and saved as tables. Give `autoetl load` a ZIP or a folder of ZIPs. If the folder also has CSV or Excel files, those are loaded too. For now this works only on the command line.

- Each ZIP must be named by its receipt or accession number (`20260320000045.zip`, `0000320193-23-000106.zip`). ZIPs are not downloaded for you, so get them first. A ZIP that you download from DART by hand is named after the company and the report, so rename it to the receipt number: the 14 digits after `rcpNo=` in the address of that filing's page.
- From the SEC, download the file in the filing folder whose name ends in `-xbrl.zip` and use it as it is. For recent filings this ZIP has no file of extracted values, so the values marked in the document itself (HTML) are read.
- Filings go into `xbrl_filings` and the values in them into `xbrl_facts`. When a report was filed more than once because of amendments, the `xbrl_latest_filings` view picks the one to look at.
- A filing that is already saved is not opened again, and one that cannot be opened does not stop the rest.
- Numbers are saved as written, without changing their sign or unit.
- Document-information accounts, which hold the names and contact details of staff and executives, are not saved.

So far this has been checked with five real Korean filings and one real US filing. Please tell us if a filing does not open or a value is different. Section 11 of [the format document](docs/loaded-database-format.md) (in Korean) explains every column.

#### Mask personal information while saving

Add `--mask-pii` to `autoetl load`, or press **가리고 저장하기** (mask and save) on the new screen, and the columns that look like personal information are found and changed before they are saved:

| Column | What is saved |
| --- | --- |
| A column that looks like personal information | Only some of the letters are kept (for example `홍길동` → `홍*동`, `192.0.2.8` → `192.0.2.***`). |
| One of those that is a primary key or links to another table | A code that starts with `h_`. The same value always gets the same code, so the links between tables stay. |
| A text column that contains values of the columns above, such as a file name | The whole text becomes a code. |

The codes are made with the secret key on this computer. To get the same codes on another computer, back up the key as described in **Back up and move the ETL masking key** below.

The columns are found by their title and by the shape of their values. Even when the title is only `고객` (customer) or `배송지` (delivery place), a column is masked if its values look like Korean personal names or like addresses with a building number. If a column that was found should stay as it is, choose the columns to mask yourself: on the new screen, choose only those columns in the table structure and press **그대로 저장하기** (save as is); on the command line, use an `--overrides` file instead of `--mask-pii`.

Only the columns that were found are changed. A name or an IP address written in free text, such as a memo or a log message, can stay as it is, so choose how to protect such a column yourself in the web UI's table structure or in an `--overrides` file.

#### DB table and column naming rules

When loading into a DB, table and column names default to the original name (`original`). Korean names are preserved, and single-table loads and multi-table loads use the same rules.

- Tables are named after the file. For Excel, the sheet name is used when the workbook is loaded on its own, and the file name is added in front when it is loaded together with other files (for example, the `Products` sheet of `shop.xlsx` becomes `products` on its own and `shop_products` with other files). So the same workbook goes into different tables depending on whether it is loaded alone or with other files.
- Unicode letters (Korean, Latin, and others) and ASCII digits (`0`–`9`) are kept. Everything else, including spaces, symbols, and emoji, becomes `_`. Unicode digit characters (for example `Ⅷ`) are not kept.
- Consecutive `_` characters are collapsed into one, and leading/trailing `_` are removed. Latin text is split at case boundaries and lowercased to snake_case (for example `CustomerName` → `customer_name`). Korean text is left as is.
- If the result starts with a digit, tables get a `t_` prefix and columns get a `c_` prefix (for example `2023년 매출` → `t_2023년_매출`).
- Names longer than 63 bytes in UTF-8 are truncated at a character boundary.
- If a name collides with one already used after lowercasing ASCII uppercase letters only, `_2`, `_3`, … suffixes are appended. The comparison ignores case for ASCII characters only, so `Email` and `email` collide but `Å` and `å` remain distinct.
- If no letters or digits remain, a fallback name is used: `table_<6 hex>` for tables or `c<6 hex>` for columns.

To generate English identifiers, pass `--name-style english`.

| Interface | Option |
| --- | --- |
| CLI | `autoetl analyze ... --name-style english`, `autoetl load ... --name-style english` |
| Python | `analyze_tables([...], name_style="english")`, `load_tables([...], db_path=..., name_style="english")` |
| Server API | `options.name_style` in the request body (`"original"` or `"english"`) |

```bash
autoetl load ./sales_data --db ./warehouse.sqlite --name-style english
```

For example, `고객` becomes `customer`, `고객목록` becomes `customer_list`, and `주문일자` becomes `order_date`.

> **Note:** Do not keep loading into a database created by an older version (up to `0.2.0b4`); start a new one. Tables and columns are named differently now, so a file that was already loaded stops with a notice and a changed file ends up in a separate table. Changing the name style has the same effect. Continuing with an existing database by matching its table and column names is not supported yet (column names also change, and protection history may not carry over).

#### Back up and move the ETL masking key

Use the same key wherever you need key-based masked values to match. The default key file is `$XDG_CONFIG_HOME/autoetl/masking_key.json` on Linux (`~/.config/autoetl/masking_key.json` when the variable is not set), `~/Library/Application Support/autoetl/masking_key.json` on macOS, and `%APPDATA%\autoetl\masking_key.json` on Windows. Set `AUTOETL_MASKING_KEY_FILE` to use another location.

```bash
autoetl key status --db ./warehouse.sqlite
autoetl key export ./masking_key.backup.json
autoetl key import ./masking_key.backup.json
```

Keep the backup somewhere safe and separate. Export only writes a new file and sets its permissions to `0600` on POSIX. Importing the same key keeps the existing file. To switch to a different key, run `autoetl key import ./masking_key.backup.json --replace`; the previous key is kept in a backup file next to it. If a database still holds hashes from the old scheme, or existing key hashes have no normalization record, load the data again into a new database.

In the web UI, the new screen's **Build a DB from Excel/CSV** tab (on the result screen or under its detailed settings) has a **비밀 키 백업 파일 저장하기** (save secret key backup file) button that downloads the same backup file.

</details>

<details>
<summary><b>2. Parse a single document (default offline mode)</b></summary>

```bash
autoetl parse report.pdf --out ./out
```

This writes a self-contained bundle under `./out`:

```text
out/
├── document.md         # unified Markdown (body, tables, footnotes, formulas, VLM output)
├── chunks.jsonl        # RAG chunks preserving heading paths, pages, and table headers
├── parsed.json         # full structured IR (Pydantic schema)
├── routing_report.md   # per-page/sheet structural diagnosis and routing plan
├── routing_report.json
├── tables/             # extracted tables as .csv and .json
├── tables_20261201_170941.xlsx  # all extracted tables in one Excel file, one sheet per table (name holds creation time)
└── crops/              # cropped figures, charts, diagrams, and scan regions
```

CSV files under `tables/` are written as UTF-8 with a BOM so Excel shows Korean text correctly. A text cell that starts with `=`, `+`, `-` or `@` gets a leading `'` in the CSV and is stored as a text cell in the Excel workbook, so Excel never runs it as a formula. Plain numbers such as `-1,234` or `+5%` stay as they are, and the original values remain unchanged in `parsed.json` and the per-table `.json` files.

You can also stream directly to stdout without writing a directory:

```bash
autoetl parse report.pdf --plan-only       # structural routing plan only
autoetl parse report.pdf --format markdown # Markdown to stdout
autoetl parse report.pdf --format chunks   # JSONL chunks to stdout
```

</details>

<details>
<summary><b>3. Attach AI models for scanned pages & charts</b></summary>

```bash
# Recommended 2-stage local stack: PP-DocLayoutV2 (ONNX) → PaddleOCR-VL-1.6
autoetl parse scanned.pdf \
  --layout-detector onnx --layout-model-path ./models/PP-DocLayoutV2.onnx \
  --vision openai-compat --vision-model PaddleOCR-VL-1.6 \
  --vision-base-url http://127.0.0.1:8080/v1 --out ./out

# Local Ollama GLM-OCR, or hybrid routing (Tesseract for text + Qwen2.5-VL for charts/diagrams)
autoetl parse scanned.pdf --layout-detector heuristic --vision ollama --vision-model glm-ocr --out ./out
autoetl parse deck.pptx --vision hybrid --vision-model qwen2.5vl:7b \
  --vision-base-url http://127.0.0.1:11434/v1 --out ./out

# External OpenAI-compatible API (explicit opt-in required)
autoetl parse report.pdf --vision openai-compat --vision-model gpt-4o \
  --vision-base-url https://api.openai.com/v1 --vision-api-key-env OPENAI_API_KEY \
  --allow-external-vision --out ./out
```

</details>

<details>
<summary><b>4. Batch-parse a folder</b></summary>

Pass a directory to recursively discover and parse all supported files:

```bash
autoetl parse ./docs --out ./batch_out --workers 4 --resume
```

- Corrupt or encrypted files are isolated so the rest of the batch finishes cleanly.
- `--resume` skips files whose SHA-256 already succeeded in a prior run.
- Produces `batch_summary.md`, `batch_manifest.json`, and a merged `all_chunks.jsonl`.

</details>

<details>
<summary><b>5. Local web UI</b></summary>

```bash
autoetl ui
```

Starts a stdlib-only web UI on `http://127.0.0.1:8765` without any separate frontend build or external server. It listens on loopback only and rejects processing requests (POST) sent from other sites.

When you start the server, the browser opens an address containing the access token for this run (`/?token=…`). After you log in, the token is stored in a browser session cookie, so as long as you keep the browser open, you can also open the address without a token (`http://127.0.0.1:8765/`). If you restart the browser or restart the server with a new token, you will see an access instructions page instead of the web screen. Open the `?token=…` address printed in the terminal again.

When you use the frontend development server (`npm run dev`) to call the API, use the same token in both terminals. The access token must be at least 16 characters long and may contain only uppercase and lowercase English letters, digits, `-` and `_`.

```bash
# Terminal 1: start the server (keep this terminal open)
autoetl ui
```

```bash
# Terminal 2: copy the value after `?token=` in the address printed in Terminal 1, then start the development server
export AUTOETL_UI_TOKEN="<token-printed-in-the-terminal>"
cd frontend && npm run dev
```

If you want to choose the token in advance, run `export AUTOETL_UI_TOKEN=…` with the same value in both terminals before starting the respective servers.

The first tab looks after one folder (see 7 below). The three tabs you add files to follow the same **Add → Review & adjust → Export** steps. Each tab has its own address (`http://127.0.0.1:8765/#folder`, `#extract`, `#database`, `#search`, `#settings`), and the browser asks before a reload or close while files or results are on screen. The preview address `/next/` opens the same screen. The screen text is in Korean.

Files you add to those three tabs are kept on this PC in `autoetl/history/` under your user configuration folder: `~/.config/autoetl/history/` on Linux, `~/Library/Application Support/autoetl/history/` on macOS and `%APPDATA%\autoetl\history\` on Windows. Set `AUTOETL_HISTORY_DIR` to use another folder. Adding a file with the same name again keeps both, listed by the time you added them, and you can pin the version to use. Delete one or all of them in the settings tab.

| Tab | Input | What you can do |
| --- | --- | --- |
| **My files** (내 자료) | Tables and documents in your folder | New and changed files go into the DB and the index by themselves; answer what is asked and see why a file could not be loaded. More in 7 below |
| **Extract text & tables** (문서 글·표 추출) | PDF · Hangul (HWP, HWPX) · Word (DOC, DOCX) · PowerPoint (PPT, PPTX) · Excel (XLSX) | See body text, tables and figures and how each page was read, copy a table for pasting into Excel, save the result as a ZIP (including table CSVs and the Excel workbook) |
| **Build a DB from Excel/CSV** (엑셀·CSV로 DB 만들기) | Several CSV · TSV · Excel (XLSX) files | Pick a purpose (service, statistics/analysis, or archive), review column roles, table links and columns that look like personal data, then save a design ZIP or a SQLite (`.sqlite`) / DuckDB (`.duckdb`) file. Mask or hash personal columns, and save a backup of this PC's secret key here |
| **Search documents** (문서 내용 검색) | Several documents of the same formats as the extract tab | Show the matching original text and its page (slide, sheet) with evidence, list the articles of laws and rules with their periods of effectiveness (start and end dates), search with synonyms, and optionally use a local reranker model |
| **Settings** (설정) | – | See which features work on this PC and which programs are worth installing, and delete files kept on this PC |

</details>

<details>
<summary><b>6. VectorDB-free original-text document index & retrieval (0MB default + optional CPU ONNX reranker)</b></summary>

Index parsed bundles (`parsed.json`) or raw documents into a single SQLite file (FTS5 with Korean 2-gram + heading outline tree + extracted tables) and retrieve complete, unbroken original sections (`EvidencePack`):

```bash
# Default 0MB mode: SQLite FTS5 + outline tree + DuckDB table SQL
autoetl index ./docs --out ./doc_index.sqlite
autoetl query ./doc_index.sqlite "personal data encryption retention"

# Optional ultra-lightweight CPU ONNX Cross-Encoder reranker (~280MB INT8, returns full original text)
autoetl query ./doc_index.sqlite "personal data encryption retention" \
  --reranker onnx --reranker-model ./models/jina_v2_int8/onnx/model_int8.onnx --format json
```

</details>

<details>
<summary><b>7. Tidy one folder</b></summary>

Keep tables and documents in one folder. CSV, TSV, and Excel files go into a SQLite DB, and other documents go into a search index. Files in the folder are only read, never moved or changed.

While the screen (`autoetl ui` or `npx automatics`) is running, it looks at the folder every few seconds and loads new and changed files by itself. On the first tab, **내 자료** (My files), you can open the folder, choose another one, answer questions, and have files that could not be loaded read again. When you close the screen it stops looking, and the next time it loads what changed in between. With several screens open, only one works on the folder at a time.

It also works from the command line:

```bash
autoetl folder sync                       # load new and changed files, then show what was loaded and what to check
autoetl folder set ~/work-files           # choose another folder (default: Automatics/자료 in your home folder)
autoetl folder status                     # show the result without scanning the folder again
autoetl folder answer <id> <choice>       # answer a question (sync and status show the ids and choices)
autoetl folder retry                      # read files that could not be loaded again
autoetl folder rebuild                    # delete the DB and index, then make them again from the folder
autoetl folder fix <document|table> ...   # correct a document's type or date, or a table or column label (see below)
```

- **A table always holds what its file holds now.** When a file changes, its table is replaced as a whole, so rows deleted from the file disappear from the DB. If the changed file cannot be read, the earlier rows stay.
- **Table names come from the subfolder, file, and sheet names.** `sales/customers.csv` becomes `sales_customers`. If another file already uses the name, a number is added. A name stays the same after you rename or move the file.
- **Columns that look like personal data are masked.** Use `autoetl folder set --no-mask-pii` to store them as they are. Each file is loaded on its own, so the same personal column can become a code in one table and partly masked text in another, and the two tables then cannot be joined on it.
- **Files with the same content are loaded once.**
- Hidden files, links, and unfinished downloads are skipped. Files that could not be loaded are listed with the reason.

What cannot be decided automatically is asked, and the answer is remembered: whether to join tables that have the same columns (`together` or `apart`; joined rows keep their file name in the `원본_파일` column, and later files with the same columns follow the answer), what to do with Excel files that look like forms or reports (`table`, `document`, or `leave`), and whether to drop files that are gone from the folder (`remove` or `keep`).

**Labels and a local AI.** Documents get a type (contract, quote, invoice or receipt, minutes, report, resume, official letter, policy, manual, letter) and a date. What is plainly written, such as the title or a labelled date, is set by rules without any AI. For the rest, and for hard-to-read table and column names such as `CUST_NM`, you can ask an AI on this computer: a model in a running [Ollama](https://ollama.com) or llama-server, or one downloaded right here. No AI is used until you choose one, and everything else works without it. Names are written in Korean.

The **내 자료** (My files) tab asks whether to use an AI it finds running. If there is none, open **AI 고르기** (Choose an AI) to download one. Labels are then put on in the background while the screen is open. Suggestions are listed for you to confirm together, and any label can be corrected in place. The commands are:

```bash
autoetl folder ai                         # show running AI servers and the model that fits this computer's memory
autoetl folder ai --get e2b               # download and use (e4b, e2b, 0.8b; default: what fits the memory)
autoetl folder ai --use gemma4:e2b-it-qat # use a model of a running server (other port: --url)
autoetl folder ai --off                   # stop using an AI (also remove the downloaded files: --remove)
autoetl folder label                      # ask the AI about what rules could not decide
autoetl folder accept                     # use every type and date the AI suggested
autoetl folder fix contracts/acme.docx --type contract --date 2031-03-05
autoetl folder fix cust_mst --column CUST_NM --name "고객 이름" --mask
```

- **Gemma 4 (E2B from 8 GB of memory, E4B from 16 GB)** labels document types and dates, tables, and columns. Everything is asked twice, used only when both answers agree, and marked `AI가 붙임` (added by AI). When the two answers about a document's type differ, you are asked.
- **Other models, such as Qwen3.5 0.8B,** only suggest document types and dates. They are used after you confirm them on the screen or with `accept` or `answer`.
- **Downloaded AI**: models come from Hugging Face (E4B 5.2 GB, E2B 3.3 GB, Qwen3.5 0.8B 0.6 GB) and the program from the GitHub releases of [llama.cpp](https://github.com/ggml-org/llama.cpp) (16–28 MB). Nothing is downloaded until you press the button or use `--get`, and files are used only when they match the pinned hashes. An interrupted download goes on next time. The model runs only while there is something to ask. This works on Windows, macOS (Apple Silicon), and Linux (glibc 2.34 or later); on an Intel Mac, install Ollama instead. Files are kept in `autoetl/ai` inside your user data folder, and `AUTOETL_AI_DIR` changes the place.
- **Labels are for display only.** Table and column names in the DB stay as they are. Your own corrections always come first, and also apply to documents of the same series and to columns with the same title.
- **The AI can only add masked columns.** If the readable name it gives matches a personal-data rule, that column is masked too. It cannot unmask what the rules masked. Because the model sees unmasked text and values, only models running at this computer's own address (`127.0.0.1`) are asked, and Ollama cloud models are refused.
- The AI can be wrong. Dates are picked only from those written in the document, but may not be the date of the document itself.

The DB and index are kept in `autoetl/folders` inside your user configuration folder, not in the folder you tidy. `status` shows where they are, and `AUTOETL_FOLDERS_DIR` changes the place. Links between tables (FKs) are not detected yet; load the files together with `autoetl load` if you need them.

</details>

<details>
<summary><b>8. Connect an agent</b></summary>

Connect Claude Code, Codex, or Hermes, and the agent can answer questions such as "which product sold the most last month?" from the tables in your folder. Agents only read. They cannot change your files or the DB.

```bash
autoetl agent                             # show the agents on this computer and which are connected
autoetl agent connect codex               # connect (claude-code, codex, hermes); works from the next conversation
autoetl agent connect codex --documents   # connect and also let it read documents
autoetl agent documents codex off         # stop it from reading documents (allow again: on)
autoetl agent disconnect codex            # disconnect
```

With the npm edition, use `npx automatics` instead of `autoetl`. Connecting goes through the agent's own command (such as `claude mcp add`); its settings file is never edited directly. For any other agent that speaks MCP, register `npx -y automatics mcp --agent NAME` (PyPI edition: `autoetl mcp --agent NAME`) as a server.

- **What an agent reads may be sent to the company behind its AI.** Keep only files you may send in the folder, or connect an agent that uses a model on this computer.
- **If you tell an agent to open the original folder, it reads the originals unmasked.** Masking applies only to what it reads through this connection.
- **Personal columns in tables are shown masked.** Columns stored unmasked (`--no-mask-pii`) are masked for agents too. Only the columns that were found are masked; add a missed one with `autoetl folder fix TABLE --column COLUMN --mask`.
- **Only agents you allow read documents.** It is off by default and set for each agent. Even then, phone numbers, Korean resident registration numbers, and emails are masked, but other personal data in the text, such as names, may remain. Excel files are shown only as loaded tables, not as documents.
- **The screen can stay closed.** While an agent is running, it looks at the folder and loads new files. If the screen or another agent is already doing that, it only reads.
- **If the first question finds no tables, ask again in a moment.** An agent may answer before this connection has finished starting, which takes a few seconds on a slow computer.

</details>

<details>
<summary><b>9. Python API</b></summary>

```python
import autoetl

# Multi-table deterministic ETL analysis & DB load plan (0MB AI)
etl = autoetl.analyze_tables(["./sales_data"], purpose="oltp", out_dir="./etl_plan")
print(etl.load_plan.selected_candidate_id, etl.load_plan.ddl_sql)

# VectorDB-free original-text document index & 5 agent/MCP tools
autoetl.build_document_index("./docs", "./doc_index.sqlite")
with autoetl.DocumentToolkit("./doc_index.sqlite") as kit:
    evidence = kit.search_documents("personal data encryption retention", top_k=5)
    tools_schema = kit.tool_schemas()  # drop directly into OpenAI / MCP / custom agents

# Document parsing & chunking
doc = autoetl.parse("notice.hwp")
chunks = autoetl.chunk_document(doc, options=autoetl.ChunkOptions(max_chars=1500))
manifest = autoetl.export_bundle(doc, "./out_hwp")

batch = autoetl.parse_batch("./docs", "./batch_out", workers=4, resume=True)
```

</details>

<details>
<summary><b>10. Environment check</b></summary>

```bash
autoetl doctor
```

Shows all 8 built-in formats and which optional backends (LibreOffice, PDF renderer, ONNX, Tesseract) are available in your environment.

</details>

---

## Supported Formats

Aside from `pypdf` for PDFs and [`rhwp-python`](https://github.com/DanMeon/rhwp-python) (MIT, Rust [`rhwp`](https://github.com/edwardkim/rhwp) core) for Hangul (`.hwp` / `.hwpx`) parsing and native PNG page rendering, all other Office/OLE2 parsers use only the Python standard library. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full attribution.

| Format | Built-in engine | Notes |
| --- | --- | --- |
| `.pdf` | `pypdf` + geometry/table/image extractor | Multi-column reading order, ruled & borderless tables, scan crops |
| `.docx` | Pure-Python OOXML parser | Styles, multi-level lists, track changes, OMML math, tables, footnotes, comments |
| `.pptx` | Pure-Python OOXML parser | Layouts, grouped shapes, tables, charts, embedded Excel, speaker notes |
| `.xlsx` | Streaming OOXML parser | Sheets, merged cells, multi-row headers, date/number formats, comments, charts |
| `.hwpx` | **`rhwp` (`rhwp-python`, MIT)** + layout/VLM adapters | Rust IR, merged tables, Hancom equations, footnotes/endnotes, headers and footers, native PNG rendering |
| `.hwp` | **`rhwp` (`rhwp-python`, MIT)** + CFB security guards | HWP 5.0 text, merged tables, equations, footnotes, `BinData`, native PNG rendering (blocks encrypted, DRM-protected and distribution-restricted HWP files) |
| `.doc`, `.ppt` | Pure-Python OLE2 parser (+ LibreOffice upgrade) | Uses `soffice` automatically when installed; falls back to built-in parser otherwise |
| Filing ZIP (XBRL) | Built-in XBRL reader | `autoetl load` only. Original filings from Korea's DART and the US SEC |

Pass `--include-comments` to include review comments / hidden notes. Encrypted, DRM-protected or distribution-restricted files are rejected with a clear error rather than bypassed, and logs/errors never include raw document text or cell values.

---

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run python tools/license_check.py
```

CI runs tests, linting, strict `mypy`, and runtime dependency license checks across Windows, macOS, and Linux on Python 3.10–3.13. See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

## License

[Apache-2.0](LICENSE) · [Third-Party Notices (`THIRD_PARTY_NOTICES.md`)](THIRD_PARTY_NOTICES.md)

<sub>Hancom and Hangul (한/글) are trademarks or registered trademarks of Hancom Inc. Microsoft, Office, Word, PowerPoint and Excel are trademarks or registered trademarks of Microsoft Corporation. This project is not affiliated with either company; the names are used only to describe supported file formats.</sub>
