# PEP Brands PO Tool (FDE assignment)

**Admission number:** <AdmissionNumber>
**Full name:** <Full Name>
**Live URL:** <not deployed yet. Fill in after deploying>

## Test logins

Passwords are set with `SEED_PASSWORD` when you run `seed.py`. Write the shared password here before you submit.

| Login | Password | Role | Use it to test |
|---|---|---|---|
| creator1 | <SEED_PASSWORD> | Creator | Own POs; sees PO-2026-001 (submitted) and a scanned draft |
| creator2 | <SEED_PASSWORD> | Creator | Cannot see creator1's POs; has a total-mismatch draft |
| approver1 | <SEED_PASSWORD> | Approver | Approves or rejects any SUBMITTED PO |
| lead1 | <SEED_PASSWORD> | Creator + Approver | Can create and submit, but cannot decide on own POs |

## What works

- **Login, roles, approvals (Core A):** bcrypt password hashes, server-side role and ownership checks, status flow DRAFT → SUBMITTED → APPROVED / REJECTED → SUBMITTED, append-only action history.
- **Deployment (Core B):** `/health`, PostgreSQL via `DATABASE_URL`, PDFs in S3-compatible storage (private bucket), secrets from environment variables, friendly error pages with logged errors.
- **Part 1, Level 1 (digital PDF):** upload → text-layer read → PO number, date, vendor, total, extraction method shown → editable form with all five checks.
- **Part 1, Level 2 (line items):** SKU, description, quantity, unit price and line total for each row, in an editable table. Wrapped descriptions are joined.
- **Scanned or garbled PDFs:** the tool says it cannot read the file and lets the user type the details. The original PDF is still stored.
- **OCR challenge:** not attempted. Scanned and garbled files show the "cannot be read automatically" message instead.

## Sample data

`seed.py` loads three of the four sample PDFs: sample 1 (submitted by creator1), sample 4 (unreadable, manual draft by creator1), and sample 2 (total-mismatch draft by creator2). Sample 3 is the duplicate of sample 1, so it is refused on upload.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill in values, or export them
export APP_ENV=development    # local only: allows a default SECRET_KEY
SEED_PASSWORD='choose-10-plus-chars' python seed.py
gunicorn wsgi:app             # or: python -m flask --app wsgi run
pytest -q
```

## Deploy (Render, Neon, Supabase Storage or R2)

1. Create a Neon Postgres database. Put its URL in `DATABASE_URL`.
2. Create a private bucket (Supabase Storage, Cloudflare R2 or S3). Set `S3_BUCKET`, the `AWS_*` variables and `AWS_ENDPOINT_URL` for non-AWS storage.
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
| Another creator's PO by ID | **404** | `services.load_visible` |
| Approve or reject only when SUBMITTED | 409 | `services.decide`, plus a conditional `UPDATE` in `_transition` |
| Rejection needs a reason | 400 | `services.decide` |
| Duplicate PO number | 409 (no owner shown) | `services.check_values` and the DB unique constraint |
| Form post without CSRF token | 400 | `views.csrf_guard` |

**Why 404 for other creators' POs:** a 404 does not confirm that a PO number exists, so creators cannot discover other people's PO numbers by trying IDs. The brief allows either 403 or 404.

**Why approve and reject check the role before looking up the PO:** non-approvers get 403 whether or not the PO exists, so they cannot probe for PO numbers that way.

## Key decisions

- **Money as integer paise** (`BigInteger`). No floats anywhere. Parsing accepts `₹1,24,500.00`, `Rs. 124500`, `INR 1,24,500` and `124,500`.
- **Checks run twice:** on save (shown as highlights, draft still saved) and on submit (blocks the status change). Submit reads the stored values, not the browser's values.
- **Atomic status change:** `UPDATE pos SET status = … WHERE id = ? AND status = ?`. If the row count is not 1, the request gets 409.
- **Append-only history:** the app only inserts into `history`. A database trigger that blocks updates and deletes would enforce this even against direct database access. That is not added yet.
- **Sessions:** signed, HttpOnly, SameSite=Lax cookies. Forms carry a CSRF token once logged in.
- **Libraries:** Flask, Flask-SQLAlchemy, bcrypt, pypdf (text layer, layout mode), boto3 (S3-compatible storage), gunicorn, psycopg 3.
- **Templates and starter code:** none. Everything here was written for this assignment.

## Known limitations and next steps

- **Scans:** not read. Adding OCR: render each page to an image (pdf2image or PyMuPDF), run Tesseract or a cloud OCR service, pass the text into `extract_po`, and keep every check. OCR errors such as 5 read as S, or a dropped decimal point, are exactly what the maths and duplicate checks are for.
- **Login:** no rate limiting or lockout. Next: limit login attempts per IP and username.
- **Schema changes:** `db.create_all()` only creates missing tables. A real change needs Alembic migrations.
- **Downloads:** PDFs are streamed through the app. Signed short-lived URLs from a private bucket would be better for large files.
- **Tests:** 22 tests cover the parser, checks, and the permission and workflow rules, using the four sample PDFs.
- **Hosting:** free tiers sleep when idle, so the first request can be slow. Neon and Supabase may pause after inactivity.
- **AI use:** see the separate AI transcript file.
