"""Upload a PDF to a running app and check who can open it.

    python -m scripts.live_pdf_check https://your-app.onrender.com [file.pdf]

It asks for three passwords at hidden prompts. It creates one test PO
(vendor "Permission check"), which stays in the database. Without a file name
it uploads a tiny blank PDF. Signed links are never printed.
"""

import re
import sys
import time
from getpass import getpass
from pathlib import Path

import httpx

from scripts import live_check
from scripts.live_check import check, log_in, make_po

BLANK_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 300]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


def version(client: httpx.Client, po: str) -> str:
    match = re.search(r'name="version" value="(\d+)"', client.get(po).text)
    if not match:
        sys.exit("Could not read the PO version. Stopping.")
    return match.group(1)


def main() -> None:
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    base = sys.argv[1].rstrip("/")
    data = Path(sys.argv[2]).expanduser().read_bytes() if len(sys.argv) == 3 else BLANK_PDF

    clients = {}
    for name in ("creator1", "creator2", "approver1"):
        clients[name] = log_in(base, name, getpass(f"Password for {name}: "))
    owner, owner_csrf = clients["creator1"]
    other = clients["creator2"][0]
    approver = clients["approver1"][0]
    anonymous = httpx.Client(base_url=base, timeout=120)

    po = make_po(owner, owner_csrf, f"PDF-CHECK-{int(time.time())}")

    def upload() -> httpx.Response:
        return owner.post(
            f"{po}/file",
            data={"csrf_token": owner_csrf, "version": version(owner, po)},
            files={"file": ("check.pdf", data, "application/pdf")},
        )

    old_version = version(owner, po)
    first = upload()
    check("owner uploads a PDF", first, 303)
    if first.status_code != 303:
        sys.exit(f"Upload failed: {first.text[:200]}")

    response = owner.get(f"{po}/file")
    check("owner asks to open it", response, 303)
    if response.status_code != 303:
        sys.exit(f"Open failed: {response.text[:200]}")
    link = response.headers["location"]

    check("signed link works", httpx.get(link, timeout=60), 200)
    same = httpx.get(link, timeout=60).content == data
    live_check.failures += not same
    print(f"{'PASS' if same else 'FAIL'}  the file that comes back is identical")

    public = link.split("?")[0].replace("/object/sign/", "/object/public/")
    private = httpx.get(public, timeout=60).status_code != 200
    live_check.failures += not private
    print(f"{'PASS' if private else 'FAIL'}  no public address: the bucket is private")

    check("not logged in", anonymous.get(f"{po}/file"), 401)
    check("creator2 opens it", other.get(f"{po}/file"), 404)
    check("approver opens a draft", approver.get(f"{po}/file"), 404)

    submit = owner.post(
        f"{po}/submit", data={"csrf_token": owner_csrf, "version": version(owner, po)}
    )
    check("owner submits", submit, 303)
    check("approver opens it after submit", approver.get(f"{po}/file"), 303)
    check("creator2 still cannot", other.get(f"{po}/file"), 404)
    replaced = owner.post(
        f"{po}/file",
        data={"csrf_token": owner_csrf, "version": old_version},
        files={"file": ("check.pdf", data, "application/pdf")},
    )
    check("no replacing after submit", replaced, 409)

    print(f"Test PO page: {base}{po}")
    if live_check.failures:
        sys.exit(f"{live_check.failures} check(s) FAILED.")
    print("All PDF checks passed.")


if __name__ == "__main__":
    main()
