# Veritas AP

Invoice intelligence for accounts payable. AI reads the invoice, a fixed and versioned rulebook decides,
humans resolve exceptions, and every step is auditable.

Built for the Zamp AI Solutions Analyst case study, problem PS-1 (invoice processing, PDF to decision).

## What it does

An invoice arrives by email or upload and runs through nine visible stages:

1. Receive, 2. Read the document (text layer or vision, with the source location of every field),
3. Completeness and arithmetic, 4. Vendor, bank details and sender, 5. Duplicate detection,
6. Find the purchase order, 7. Line items and prices, 8. Goods receipt (three-way match), 9. Decision.

The result is **Approved**, **Held for review** or **Blocked**, with the rule that fired, the evidence, and the next action.

| Capability | How it works |
|---|---|
| Evidence-linked extraction | Values are located on the page (real bounding boxes). Unverifiable values force review. No model confidence scores are used. |
| Line-level matching | Each invoice line is matched to a PO line by SKU, then by description. Price variance is checked per line, so a swap that keeps the total unchanged is caught. |
| Three-way match | Invoice vs PO vs goods receipts, with cumulative billing across earlier invoices. |
| Payment-fraud controls | Bank details differing from the vendor master are blocked until verified through a trusted channel. Look-alike sender domains are held. |
| Duplicate detection | Exact file hash, exact vendor and number, normalised number identity (INV-0042 vs INV 0042), and near-duplicates by vendor, date and amount. |
| Human resolution | Pick the PO from ranked candidates, correct a value and re-run, verify a bank change, approve with a reason, or cancel. Hard blocks cannot be overridden with a reason alone. |
| Vendor emails | Drafted for each exception. Nothing is ever sent automatically. |
| Policy | Tolerances and limits are editable and versioned. Each decision stores the policy version that produced it. |
| Audit | Hash-chained log of every decision and reviewer action. |
| Concurrency | Allocations run inside one write transaction so two invoices cannot both claim the same PO balance. |

## Quick start

Requires Python 3.10 or newer.

```bash
cd veritas-ap
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then add a model key (see below), or leave blank for offline mock mode
cd backend
uvicorn app:app --port 8000
```

Open http://localhost:8000. The chip in the header shows which extraction is active.

### Model key (choose one)

| Provider | Cost | Where to get a key |
|---|---|---|
| Google Gemini | Free tier, no card | https://aistudio.google.com |
| OpenAI | Paid | https://platform.openai.com |
| Anthropic Claude | Paid | https://console.anthropic.com |

Put it in `.env` (for example `GEMINI_API_KEY=...`). With no key the app runs in **mock mode**: it reads the 20 bundled
demo invoices from ground-truth data rather than a model, and cannot read new PDFs. Use a real key for anything you present as AI extraction.

## Using it

- **Overview:** metrics, editable policy, PO balances, why invoices were held, measured accuracy.
- **Process:** drop in a PDF, click a demo invoice, or deliver a simulated vendor email, and watch the stages run.
- **Exceptions:** work the queue, resolve, cancel, view the email draft and audit trail.
- **Reset demo data** (top right) returns everything to the starting state. Do this before every demo, because approved invoices consume PO quantity.

The 20 demo invoices each have a known correct outcome, including the four main edge cases:
F04 (prices swapped, total unchanged), F05 (bank account changed), F06 (billed beyond goods received), F07 (scanned, no PO number, two POs fit).
See `DEMO_SCRIPT.md` for the run order and talking points.

## Tests and evaluation

```bash
cd backend
python -m pytest tests -q               # 27 tests: all 20 fixtures, concurrency, audit chain, email, cancel, auth
python evaluate.py --mode rules         # offline: decision logic on ground-truth extraction
python evaluate.py --mode extraction    # live: real PDFs through your model (needs a key); writes reports/
```

The rules-mode result is not independent evidence, because the fixtures and rules were written together. The extraction-mode
result (field accuracy and end-to-end decisions on real PDFs) is the meaningful measurement. Both appear on the Overview screen once run.

## Configuration

All settings go in `.env` (see `.env.example`). Real environment variables override the file.

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | Extraction model. Blank means mock mode. |
| `VERITAS_PROVIDER` | Force `gemini`, `openai` or `anthropic` if more than one key is set. |
| `VERITAS_GEMINI_MODEL`, `VERITAS_OPENAI_MODEL`, `VERITAS_MODEL` | Override model names. |
| `VERITAS_PASSWORD` | Shared password for the whole app (browser login prompt, any username). |
| `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_FOLDER` | Read invoices from a real mailbox. Without them the Inbox panel simulates vendor emails through the same ingestion code. |
| `VERITAS_DB` | Database file path. |

## Deploy (Render)

1. Push this folder to a GitHub repository (`.env` is ignored by git, so your key stays private).
2. On render.com choose New, Web Service, connect the repo, runtime Docker (`render.yaml` is included).
3. Add `GEMINI_API_KEY` (or another key) and optionally `VERITAS_PASSWORD` under Environment.
4. Open the URL. The free tier sleeps when idle and resets its database on restart; the app reseeds itself. Open it a few minutes before any demo.

## Project layout

```
backend/
  app.py                 API, live event stream, static UI
  evaluate.py            accuracy report over the 20 labelled invoices
  engine/
    pipeline.py          the nine stages and the decision rules
    matching.py          vendor, PO, line and invoice-number matching
    extraction.py        PDF to structured fields, with page evidence (Gemini, OpenAI, Claude)
    mailbox.py           email intake (IMAP or simulated)
    drafts.py            vendor email drafts
    db.py                schema, versioned policy, hash-chained audit log
  data/                  synthetic vendors, POs, receipts, and the invoice PDF generator
  tests/
frontend/                single-page UI (Preact, no build step)
datasets/                generated invoice PDFs and expected outcomes
reports/                 evaluation output
```

## Assumptions

- PS-1 supplies no data. Vendors, POs, goods receipts, the vendor bank master and prior approved invoices are synthetic.
- Goods receipts (the third leg of the three-way match) are an addition beyond the brief.
- Tax is 18% GST. Prices below contract are flagged by default (configurable).
- Only approved invoices consume PO quantity; cancelling an invoice releases it.
- SQLite is used for a zero-setup demo. `BEGIN IMMEDIATE` gives the same safety as `SELECT ... FOR UPDATE` on Postgres.

## Known limitations

- One shared password and no per-user roles; the reviewer name is typed, not authenticated.
- One currency per PO, no exchange-rate handling.
- Goods returns have an API (`POST /api/grn/return`) but no screen.
- Mock mode only knows the bundled invoices.
