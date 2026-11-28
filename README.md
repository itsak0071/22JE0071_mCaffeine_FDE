# PO Approval Tool

**Admission number:** 22JE0071 · **Name:** Ajay Kumar

**Live app:** https://po-approval-22je0071.onrender.com · **Health:** `/health`

The free server sleeps when idle. Open the app a few minutes before a demo (one first request once took about 4 minutes).

## Demo logins
Demo-only accounts, with passwords used nowhere else.

| Username | Role | Password |
|---|---|---|
| creator1 | Creator | `Ajay12345@` |
| creator2 | Creator | `Ajay12345@` |
| approver1 | Approver | `Ajay12345@` |
| lead1 | Creator and Approver | `Ajay12345@` |

## Scope
Done: Core A, Core B, and **Part 1 L1 and L2** for digital PDFs (header, total, line items, checks, review form).

**Not done:** OCR (optional). Unreadable PDFs are typed by hand. A PO can also be typed without uploading, and a PDF is not required for submission.

## Reading a PDF
`app/services/extract.py` uses `pdfplumber` on the text layer. No AI model is used, and no document goes to an AI service.
- **Readable or not:** at least 40 non-space characters, at least 85% of them ASCII or the rupee sign, and a known word such as "purchase order", "vendor" or "total". It must then yield line items, or at least two header values. Otherwise, or for a broken or locked file, or over 10 pages, the user sees "can't be read automatically" and gets an empty form. This catches `sample_4_garbled.pdf`.
- **Header:** labelled patterns, e.g. "PO Number", "Order No.", "P.O. #". Dates are day first.
- **Line items:** rows after the SKU/Qty heading, built from word positions. An indented row without a rupee, Rs. or INR mark is joined to the description above. A row that does not fit is listed as a note, never guessed.
- **Checks:** the same server checks run on the review form and again on submit. Failed fields are highlighted. What was read is also stored in `original_extraction`.
- **Adding OCR:** render each unreadable page to an image, run Tesseract, and send the words and positions through the same parser and checks, saved with method `ocr`. OCR can confuse digits (0/8, 1/7) or drop decimal points. The sum checks catch many such errors, but not errors in a PO number, vendor or date, so a person must compare with the original.
- **Samples:** 1 and 3 read with five lines each (3 is then refused as a duplicate once 1 exists), 2 is flagged because the lines do not add up, 4 goes to manual entry. Tested locally and on the live app on 28-11-2026.

## How a request flows
```mermaid
flowchart LR
  B[Browser or curl] -->|HTTPS, signed cookie, CSRF token| A[FastAPI app on Render]
  A -->|SQL| D[(Neon Postgres)]
  A -->|upload and sign, secret key| S[(Private bucket on Supabase)]
  B -->|signed link, 60 seconds| S
```
**Upload journey** (`POST /pos/upload`):
1. The browser sends the file with the cookie and CSRF token.
2. The server checks the size header, login, CSRF token and creator role, then the 5 MB limit and the PDF header.
3. The text layer is read in memory.
4. The original goes to the private bucket under a random name.
5. One transaction saves a `DRAFT` and its lines. The database's unique constraint refuses a duplicate PO number without showing the other PO.
6. A `303` redirect opens the review form.

Example, `POST /pos/{id}/approve` (`routes/pos.py` → `services/workflow.py`):
1. The signed cookie is verified. The user and roles are reloaded from the database (else **401**).
2. The CSRF token is checked (**403**).
3. The user must be an approver (**403**), able to see the PO (**404**), and not its creator (**403**).
4. The PO must be `SUBMITTED` at the version the user saw (**409**).
5. One conditional `UPDATE` (id, status, version) must change exactly one row, so of two competing decisions only one wins. The history row is committed in the same transaction.

Status flow: `DRAFT → SUBMITTED → APPROVED`, or `REJECTED` (reason required) `→` edit `→ SUBMITTED`.

## Access control
All permission rules are in **`app/access.py`**. Routes and workflow call it. Hiding a button is only cosmetic.

| Code | Meaning |
|---|---|
| 401 | Not logged in (also a wrong password) |
| 403 | You may not do this: wrong role, not the owner, your own PO, or a bad CSRF token |
| 404 | The PO does not exist **or you may not see it**, so guessing IDs reveals nothing about a PO |
| 409 | Wrong status, stale page, or duplicate PO number |

- Creators see only their own POs. Approvers see every PO except drafts (so a second approver gets 409, not 404), and cannot edit contents.
- Nobody can decide their own PO, including lead1.
- Only the owner can edit, submit or attach a PDF, and only in `DRAFT` or `REJECTED`.
- Opening a PDF runs the visibility check **before** a signed link is created.

## Decisions
- **FastAPI, Jinja2, SQLAlchemy 2, psycopg 3:** one small server-rendered app, no front-end build. No UI template was used.
- **pdfplumber** reads words and their positions, which keeps table columns apart.
- **Argon2id** (`argon2-cffi`) for password hashes. Each check uses about 64 MiB, so only two run at once.
- **Signed session cookie** (`itsdangerous`): readable but not editable without the secret. It holds only the user ID and CSRF token. HttpOnly, Secure, SameSite=Lax, 8 hours.
- **Money in integer paise.** Submit checks allow ₹1 difference on quantity × price and on the sum of lines.
- **PO number** is unique in the database. **History** has no edit or delete route, and the database sets its time.
- **Neon** (data), **Supabase Storage** (private bucket, 5 MB, PDF only), **Render** (hosting). `httpx` calls storage.
- **Secrets** are environment variables only. `.env.example` lists the names.

## Run locally
Needs Python 3.12 and a Postgres database. The app does not read a `.env` file; set the variables in your shell.
```bash
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```
Set `DATABASE_URL`, `SESSION_SECRET` (32+ random characters) and `COOKIE_SECURE=false` (only for http://localhost). For PDFs also set `SUPABASE_URL` and `SUPABASE_SECRET_KEY`; `SUPABASE_BUCKET` defaults to `po-files`.
```bash
python -m scripts.setup_db
uvicorn app.main:app --reload
```
`setup_db` creates the tables and four users, asking for passwords at hidden prompts.

## Testing with curl
Log in and save the cookie, then send **the cookie and the CSRF token** with every state-changing request. Login needs a token too, and logging in issues a new one.
```bash
BASE=https://po-approval-22je0071.onrender.com
token() { sed -n 's/.*name="csrf_token" value="\([^"]*\)".*/\1/p' | head -n 1; }
TOKEN=$(curl -s -c jar.txt "$BASE/login" | token)
printf 'Password: '; read -rs PW; echo
curl -s -o /dev/null -w '%{http_code}\n' -b jar.txt -c jar.txt \
  --data-urlencode "csrf_token=$TOKEN" -d username=lead1 \
  --data-urlencode "password=$PW" "$BASE/login"
unset PW
TOKEN=$(curl -s -b jar.txt -c jar.txt "$BASE/pos" | token)
```
A successful login prints `303`. Then try to approve a PO that **lead1 created** (on the live app, the permission check created PO 2 as lead1's; for another database, change the ID):
```bash
PO_ID=2
curl -s -w '  %{http_code}\n' -b jar.txt -H "X-CSRF-Token: $TOKEN" \
  -d version=1 -X POST "$BASE/pos/$PO_ID/approve"
```
Expected: `403`, "You cannot approve or reject your own PO." Without the token it is also 403, for the CSRF reason. `jar.txt` holds a live session: delete it afterwards and never commit it.

Scripts that check a running app (they prompt for passwords and leave test POs behind):
- `python -m scripts.live_check BASE_URL`: login, permissions and workflow.
- `python -m scripts.live_pdf_check BASE_URL`: PDF storage and access. All 12 checks passed on the live app on 28-11-2026.

## If Approve fails
1. Open `/health`. A 503 means the database is unreachable: check Neon and `DATABASE_URL`.
2. In Render logs, find the timestamped line for `POST /pos/<id>/approve`. **401:** log in again. **403:** role, own PO or stale CSRF token. **404:** not visible. **409:** already decided or page out of date, so reload. **500:** read the logged error type.
3. In Render events, check for a recent deploy or environment change, and roll back or correct it.

## Limitations
- No login rate limiting. The two-at-a-time hash limit does not stop password guessing.
- Logging out does not revoke a copied cookie; it works until it expires. A leaked `SESSION_SECRET` allows forged sessions. Only its length is checked.
- Anyone holding a signed PDF link can use it for 60 seconds.
- The PDF check reads only the file's first bytes. There is no malware scan.
- The reader was built for the sample layouts. It needs a SKU/Qty table heading and SKUs containing a digit; other layouts may be partly read or go to manual entry.
- If no row can be read but the header can, the PO shows "Line items not checked" and can be submitted, so compare it with the PDF.
- Reading has a page limit but no time or memory limit; a crafted PDF could slow or crash the small server.
- A refused duplicate upload leaves its file in storage.
- A replaced or half-saved upload leaves an unused file in storage. History does not record which PDF an approver saw, or earlier versions of a PO.
- History is append-only through the app, not tamper-proof: database access bypasses every app rule.
- One person with two accounts, or a stolen session, cannot be detected.
- A duplicate-number error reveals that a PO number is taken, though not whose it is.
- Only the two upload routes limit request size.
- No schema migrations: `setup_db` creates missing tables only.
- Free tiers: Render and Neon sleep when idle. Supabase may pause an inactive project; restore it from its dashboard.

## AI assistance
Built with help from Claude (Anthropic): planning, code, tests and debugging. `/ai-session/` holds only a PARTIAL transcript, copied by hand from the page because I did not get a usable data export in time. It starts at the sample 2 live test.
Inline autocomplete: Not used.
