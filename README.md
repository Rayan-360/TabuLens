# TabuLens

Reads the financial tables in a document and **checks that the numbers make sense**,
so errors that extraction makes silently are caught before anyone relies on them.

Everything runs on your own computer. No API key is needed.

## What it does

1. **Reads** PDFs and images. Digital PDFs are read from their own text; scans and
   images use Table Transformer (rows and columns) and TrOCR (text).
2. **Checks the arithmetic** of invoices, balance sheets, P&L statements and other
   tables: totals, subtotals, and Assets = Liabilities + Equity. A pattern is trusted
   only if it holds in at least half of a table's columns.
3. **Points out unusual values** (for example, a huge jump between years). These are
   "worth a look", not errors.
4. **Shows insights** such as growth and margins, computed by fixed formulas.
5. **Lets a person review**: correct a number, see it re-checked, and sign it off.
6. **Saves everything**: documents, checks, corrections and sign-offs.
7. **Answers questions** such as "What were net sales in 2025?". A small AI model on
   your computer chooses the row but never sees or writes a number. TabuLens copies the
   saved value, with its source and a trust label.

## The website

| Page | What it is for |
|---|---|
| **Add document** | Add a file or try a sample, and see what needs attention |
| **Documents** | Every saved table. Filter by sign-off and failed checks |
| **A document** | The source page beside its table. Select a total to see the numbers behind it (Proof view), correct a number, or sign off |
| **Ask** | The answer beside its row in the table and its source page |

**Colours:** Mono (black and white, the default) or Slate, each in light, dark, or following
your system. Your choice is remembered. Animations are off if your system asks for reduced
motion. Red means a failed check or a delete, and amber means it needs a look. Nothing is
green, because neither a passing check nor a sign-off proves that a number is right.

**"31 of 34 extracted numbers are in passing checks"** counts only numbers recorded in a
passing check. Shaded numbers are not. A few checks don't record every row they use, so the
count can be too low but never too high. It can't show rows that were never read.

## Run it

You need Python 3.11+, Node.js and, ideally, an NVIDIA GPU. The first run downloads
about 1.6 GB of pretrained models.

**Backend**

```bash
cd backend
# first install torch and torchvision for your CUDA version: https://pytorch.org
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

**Website**, in a second terminal

```bash
cd frontend
npm install
npm run dev              # http://localhost:3000
```

**Questions (optional).** Install [Ollama](https://ollama.com/download), then run
`ollama pull granite4:3b` (2.1 GB). To be sure nothing can use Ollama's cloud, put
`{"disable_ollama_cloud": true}` in `.ollama/server.json` in your home folder and restart
Ollama. Everything else works without it. `TABULENS_MODEL` selects another local model.

To use the Groq vision model instead (images only), copy `backend/.env.example` to
`backend/.env`, set `EXTRACTOR=groq` and add your `GROQ_API_KEY`. Images are then sent to Groq.

## Saved documents and privacy

Documents are saved in `backend/data/tabulens.db` (SQLite), which git ignores. Set
`TABULENS_DB` to keep it somewhere else. To back it up, stop the backend and copy the file.

**The database is not encrypted and the app has no logins**, so do not use it for
confidential documents. The backend refuses requests from other websites. Keep it on
localhost and do not expose it to a network.

All database code is in `app/core/store.py`, so a move to Postgres only replaces that file.

## Check that it works

```bash
cd backend
python -m app.core.structurer        # also: table_reasoner, reasoner, review,
                                     #       analytics, corrections, store, search, ask
pip install httpx
python scripts/check_api.py          # the whole API, with the real models and a temporary database

cd ../frontend
node --test lib/status.test.mjs      # how results are counted and worded (needs Node 22.18+)
```

## Evaluation (FinTabNet.c)

The structure model was trained on FinTabNet.c's training tables, so only its test
tables are used. They are split once into **dev** (1,000) and **held-out** (8,289).
All fixes and settings use dev. The held-out set is run **once**, for the paper.

```bash
python scripts/eval_fintabnet.py --n 0 --gt-only   # checks only, on the correct text (no GPU)
python scripts/eval_fintabnet.py --n 300           # with OCR
python scripts/eval_anomalies.py                   # unusual-value detection
python scripts/eval_ask.py --set tune --real 100   # questions (needs Ollama)
```

`eval_ask.py --set final` is a separate set of questions. Do not use its results to
improve the prompt or the search.

Known limits:

- Only numbers that belong to a checkable total are protected by the arithmetic checks.
- Published numbers are rounded, so each check allows a small difference. An error
  smaller than that allowance passes.
- Checks are worked out from the numbers. A wrong correction can make a failed check
  disappear instead of pass. The website warns you when that happens, but the warning is
  not saved.
- In text read from images, `336.472` is treated as `336,472`, because OCR often reads a
  comma as a dot. A genuine amount with exactly three decimals would be changed too. That is
  rare in financial tables. Percentages and a PDF's own text are never changed.
- A table that passes its checks can still contain wrong numbers, because the checks don't
  cover every number.
- Unusual-value detection notices some added or missing digits, but very few
  misreads that keep the same number of digits.
- The AI cannot change a number but can choose the wrong row. "Answer" means a second
  check agreed twice; "Possible match" means it did not. Open the table to make sure.
- The row it chooses can occasionally differ when the same question is asked again.
- It finds numbers and does not calculate. Company names are matched only if they are
  in the file name or the table.

## Layout

```
backend/app/main.py                  API
backend/app/core/document.py         PDF or image -> pages
backend/app/core/tatr_extractor.py   table structure and OCR
backend/app/core/local_extractor.py  every table in a document
backend/app/core/extractor.py        optional Groq extractor
backend/app/core/structurer.py       cells -> invoice fields, number parsing
backend/app/core/reasoner.py         invoice checks
backend/app/core/table_reasoner.py   checks for any other financial table
backend/app/core/analytics.py        unusual values and insights
backend/app/core/review.py           does a person need to look?
backend/app/core/corrections.py      apply one correction
backend/app/core/store.py            saved documents (SQLite)
backend/app/core/search.py           finds rows for a question, with a trust label per number
backend/app/core/ask.py              answers a question with a local AI model
backend/scripts/                     samples, evaluation and API check
frontend/app/page.tsx                website: pages, loading and saving
frontend/app/bench.tsx               a document: source, table, Proof view, corrections, sign-off
frontend/app/ask.tsx                 questions, with the answer's row and source page
frontend/app/components.tsx          shared parts: icons, themes, upload, samples, document list
frontend/app/globals.css             all styles: both sets of colours, light and dark, and animation
frontend/lib/status.ts               the only place that counts and words a table's status
imgs/                                sample documents
```
