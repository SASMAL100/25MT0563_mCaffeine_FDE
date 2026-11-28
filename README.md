# PEP Brands PO Tool (FDE assignment)

**Admission number:** 25MT0563
**Full name:** Sumit Sasmal
**Live URL:** https://two5mt0563-mcaffeine-fde.onrender.com

## Test logins

Passwords are set with `SEED_PASSWORD` when you run `seed.py`. The shared password is sent separately and is not stored in this file.

| Login | Password | Role | Use it to test |
|---|---|---|---|
| creator1 | (shared separately) | Creator | Own POs: PO-2026-001 is submitted; the garbled sample is a manual draft with no number yet |
| creator2 | (shared separately) | Creator | Cannot open creator1's POs (404); PO-2026-003 is a draft with a total mismatch, so it cannot be submitted |
| approver1 | (shared separately) | Approver | Approves or rejects PO-2026-001. Drafts are hidden (404) |
| lead1 | (shared separately) | Creator + Approver | Can create and submit, but cannot decide on own POs |

Nothing is approved by the seed. Approve a PO yourself to test the APPROVED state.

## What works

- **Login, roles, approvals (Core A):** bcrypt password hashes, server-side role and ownership checks, status flow DRAFT → SUBMITTED → APPROVED / REJECTED → SUBMITTED, append-only action history.
- **Deployment (Core B):** `/health`, PostgreSQL via `DATABASE_URL`, PDFs in S3-compatible storage (private bucket), secrets from environment variables, friendly error pages with logged errors.
- **Part 1, Level 1 (digital PDF):** upload → text-layer read → PO number, date, vendor, total, extraction method shown → editable form with all five checks.
- **Part 1, Level 2 (line items):** SKU, description, quantity, unit price and line total for each row, in an editable table. Wrapped descriptions are joined.
- **Scanned or garbled PDFs:** the tool says it cannot read the file and lets the user type the details. The original PDF is still stored.
- **OCR challenge:** not attempted. Scanned and garbled files show the "cannot be read automatically" message instead.

## Sample data

`seed.py` loads three of the four sample PDFs. It only creates records; it does not approve anything.
- sample 1: PO-2026-001, submitted by creator1, waiting for an approver
- sample 4: unreadable scan, saved as a manual draft by creator1. It has no readable PO number, so creator1 types one in.
- sample 2: PO-2026-003, a draft by creator2 with a total that does not match its lines, so it cannot be submitted until fixed

Sample 3 is a re-sent copy of sample 1 with the same PO number. Uploading it is refused with "This PO number already exists.", and no new PO is created.

## How the readable-PDF check works

`parser.looks_readable()` decides whether a PDF's text layer can be trusted. Both tests must pass:
1. The text contains PO wording, such as "Purchase Order", "PO Number", "P.O. #" or "Order No".
2. At least 95% of the non-space characters are plausible: letters, digits, common punctuation, or ₹. Garbled text from a scan has many stray symbols, so it fails.

If either test fails, the PDF is still stored, the method is set to manual, the user sees "no readable text layer", and no values are taken from the text. The user types them in. If both pass, `extract_po` reads the PO number, date, vendor, total and line rows, and the usual checks apply.

## Run locally

macOS / Linux:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill in values, or export them
export APP_ENV=development    # local only: allows a default SECRET_KEY
SEED_PASSWORD='choose-10-plus-chars' python seed.py
gunicorn wsgi:app             # or: python -m flask --app wsgi run
pytest -q
```

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\activate
py -m pip install -r requirements.txt
$env:APP_ENV="development"
$env:SEED_PASSWORD="choose-10-plus-chars"
py seed.py
py -m pytest -q
```

## Deploy (Render, Neon, Supabase Storage)

1. Create a Neon Postgres database. Put its URL in `DATABASE_URL`.
2. Create a private bucket in Supabase Storage (S3 protocol). Set `S3_BUCKET`, the `AWS_*` variables and `AWS_ENDPOINT_URL` for non-AWS storage. The app uses path-style addressing, which Supabase requires.
3. On Render, create a Web Service from the repo. Build command: `pip install -r requirements.txt`. Start command: `gunicorn wsgi:app`. Health check path: `/health`.
4. Set `SECRET_KEY`, `DATABASE_URL`, `S3_BUCKET` and the storage keys in Render's environment settings. Do not set `APP_ENV=development`.
5. Run `seed.py` once against the production database with `SEED_PASSWORD` set.

## Architecture and request journey

```
Browser ──HTTPS──▶ Gunicorn (Flask: views.py)
                      │  login_required, role checks, CSRF token
                      ▼
                   services.py  ── checks.py (maths, duplicates)
                      │      └── parser.py (PDF text → values)
           ┌──────────┴──────────┐
           ▼                     ▼
   Postgres (Neon)        Object storage (private bucket)
   pos, po_lines,          original PDFs, keyed by a
   history, users          random name
```

**Upload to response:** the browser posts a PDF to `/pos/new` → Flask checks the login and the creator role → `services.create_from_pdf` checks size and the `%PDF` header → `pypdf` reads the text layer → `parser.extract_po` checks the text is readable and pulls out the header and lines → the PDF is written to object storage → a DRAFT row and its lines are written to Postgres (PO number has a unique constraint) → the response redirects to the edit page, where `checks.py` highlights any failures.

## Permission checks and where they live

All checks are in `services.py` and `views.py`. Templates only hide buttons.

| Rule | Response | Where |
|---|---|---|
| No valid login | 401 | `views.login_required` |
| Only approvers approve or reject | 403 | `views.require_role` on the approve and reject routes |
| Nobody decides on a PO they created | 403 | `services.decide` |
| Creator edits or submits only own POs, only in DRAFT or REJECTED | 403 / 409 | `services._require_editable`, `services.submit` |
| Another creator's PO by ID, or a DRAFT the viewer cannot see | **404** | `services.load_visible` (also used by approve and reject) |
| Approve or reject only when SUBMITTED | 409 | `services.decide`, plus a conditional `UPDATE` in `_transition` |
| Rejection needs a reason | 400 | `services.decide` |
| Submit blocked by failed checks | 422 | `services.submit` |
| Duplicate PO number | 409 (no owner shown) | `services.check_values` and the DB unique constraint |
| Form post without CSRF token | 400 | `views.csrf_guard` |

**Why 404 for other creators' POs:** a 404 does not confirm that a PO number exists, so creators cannot discover other people's PO numbers by trying IDs. The brief allows either 403 or 404.

**Why approve and reject check the role before looking up the PO:** non-approvers get 403 whether or not the PO exists, so they cannot probe for PO numbers that way. Approvers then get the same 404 as everyone else for POs they cannot see, including drafts.

## Key decisions

- **Money as integer paise** (`BigInteger`). No floats anywhere. Parsing accepts `₹1,24,500.00`, `Rs. 124500`, `INR 1,24,500` and `124,500`.
- **Checks run twice:** on save (shown as highlights, draft still saved) and on submit (blocks the status change). Submit reads the stored values, not the browser's values.
- **Atomic status change:** `UPDATE pos SET status = … WHERE id = ? AND status = ?`. If the row count is not 1, the request gets 409.
- **Append-only history:** the app only inserts into `history`. A database trigger that blocks updates and deletes would enforce this even against direct database access. That is not added yet.
- **Sessions:** signed, HttpOnly, SameSite=Lax cookies. Forms carry a CSRF token once logged in.
- **Libraries:** Flask, Flask-SQLAlchemy, bcrypt, pypdf (text layer, layout mode), boto3 (S3-compatible storage), gunicorn, psycopg 3.
- **Failed saves clean up:** if the database write fails after the PDF is stored, the PDF is deleted from storage, so no orphaned files are left behind.
- **Templates and starter code:** none. Everything here was written for this assignment.

## Known limitations and next steps

- **Scans:** not read. Adding OCR: render each page to an image (pdf2image or PyMuPDF), run Tesseract or a cloud OCR service, pass the text into `extract_po`, and keep every check. OCR errors such as 5 read as S, or a dropped decimal point, are exactly what the maths and duplicate checks are for.
- **Login:** no rate limiting or lockout. Next: limit login attempts per IP and username.
- **Schema changes:** `db.create_all()` only creates missing tables. A real change needs Alembic migrations.
- **Downloads:** PDFs are streamed through the app. Signed short-lived URLs from a private bucket would be better for large files.
- **Tests:** 24 tests cover the parser, checks, and the permission and workflow rules, using the sample PDFs. Run with `pytest -q`.
- **Hosting:** free tiers sleep when idle, so the first request can be slow. Neon and Supabase may pause after inactivity.
- **AI use:** share link to the conversation: https://claude.ai/share/06054016-87b3-4fe0-97ef-f356b0a9078d. The unedited export is in `ai-session/`. File name: [FILL IN after export]
