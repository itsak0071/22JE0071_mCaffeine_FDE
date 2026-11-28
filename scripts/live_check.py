"""Check that forbidden actions are refused, using real HTTP requests.

    python -m scripts.live_check https://your-app.onrender.com

It asks for the four passwords at hidden prompts. It creates two test POs
(vendor "Permission check"), which stay in the database.
"""

import re
import sys
import time
from getpass import getpass

import httpx

failures = 0


def check(label: str, response: httpx.Response, expected: int) -> None:
    global failures
    passed = response.status_code == expected
    failures += not passed
    result = "PASS" if passed else "FAIL"
    print(f"{result}  {label}: expected {expected}, got {response.status_code}")


def token(client: httpx.Client, path: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).text)
    if not match:
        sys.exit(f"No CSRF token on {path}. Stopping.")
    return match.group(1)


def log_in(base: str, username: str, password: str) -> tuple[httpx.Client, str]:
    client = httpx.Client(base_url=base, timeout=120)
    data = {
        "csrf_token": token(client, "/login"),
        "username": username,
        "password": password,
    }
    if client.post("/login", data=data).status_code != 303:
        sys.exit(f"Login failed for {username}. Stopping.")
    return client, token(client, "/pos")


def make_po(client: httpx.Client, csrf: str, number: str) -> str:
    data = {
        "csrf_token": csrf,
        "po_number": number,
        "po_date": "15-11-2026",
        "vendor_name": "Permission check",
        "document_total": "₹1,000.00",
        "sku": "TEST-1",
        "description": "Test line",
        "quantity": "2",
        "unit_price": "500",
        "line_total": "1,000",
    }
    response = client.post("/pos", data=data)
    if response.status_code != 303:
        sys.exit(f"Could not create a test PO ({response.status_code}).")
    return response.headers["location"]


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.live_check BASE_URL")
    base = sys.argv[1].rstrip("/")
    passwords = {
        name: getpass(f"Password for {name} (hidden): ")
        for name in ("creator1", "creator2", "approver1", "lead1")
    }
    anonymous = httpx.Client(base_url=base, timeout=120)
    check("not logged in, list", anonymous.get("/pos"), 401)
    check("not logged in, approve", anonymous.post("/pos/1/approve"), 401)

    one, one_csrf = log_in(base, "creator1", passwords["creator1"])
    two, two_csrf = log_in(base, "creator2", passwords["creator2"])
    boss, boss_csrf = log_in(base, "approver1", passwords["approver1"])
    lead, lead_csrf = log_in(base, "lead1", passwords["lead1"])
    stamp = int(time.time())

    path = make_po(one, one_csrf, f"CHECK-{stamp}-A")
    v1 = {"version": "1"}
    check("creator2 opens creator1's PO", two.get(path), 404)
    check("creator2 submits it",
          two.post(f"{path}/submit", data={**v1, "csrf_token": two_csrf}), 404)
    check("submit without CSRF token", one.post(f"{path}/submit", data=v1), 403)
    check("creator1 submits",
          one.post(f"{path}/submit", data={**v1, "csrf_token": one_csrf}), 303)

    v2 = {"version": "2"}
    check("non-approver approves",
          two.post(f"{path}/approve", data={**v2, "csrf_token": two_csrf}), 403)
    check("owner without approver role approves",
          one.post(f"{path}/approve", data={**v2, "csrf_token": one_csrf}), 403)
    check("edit while submitted",
          one.post(path, data={**v2, "csrf_token": one_csrf}), 409)
    check("approver edits contents",
          boss.post(path, data={**v2, "csrf_token": boss_csrf}), 403)
    check("reject with blank reason", boss.post(
        f"{path}/reject",
        data={**v2, "csrf_token": boss_csrf, "remark": "   "}), 400)
    check("reject with reason", boss.post(
        f"{path}/reject",
        data={**v2, "csrf_token": boss_csrf, "remark": "Test rejection"}), 303)
    check("creator1 resubmits", one.post(
        f"{path}/submit", data={"version": "3", "csrf_token": one_csrf}), 303)
    v4 = {"version": "4"}
    check("approver1 approves",
          boss.post(f"{path}/approve", data={**v4, "csrf_token": boss_csrf}), 303)
    check("second approve, same approver",
          boss.post(f"{path}/approve", data={**v4, "csrf_token": boss_csrf}), 409)
    check("second approve, other approver",
          lead.post(f"{path}/approve", data={**v4, "csrf_token": lead_csrf}), 409)

    own = make_po(lead, lead_csrf, f"CHECK-{stamp}-B")
    lead.post(f"{own}/submit", data={**v1, "csrf_token": lead_csrf})
    check("lead1 approves own PO",
          lead.post(f"{own}/approve", data={**v2, "csrf_token": lead_csrf}), 403)
    check("lead1 rejects own PO", lead.post(
        f"{own}/reject",
        data={**v2, "csrf_token": lead_csrf, "remark": "x"}), 403)
    check("creator2 opens lead1's PO", two.get(own), 404)

    print("All checks passed." if not failures else f"{failures} check(s) FAILED.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
