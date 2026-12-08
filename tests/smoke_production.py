"""Production smoke test against the live Render deployment.

Covers the customer portal, the employee portal, the role guards between
them, and the public pages. Uses the portal-specific endpoints:

    POST /api/auth/register              (customers)
    POST /api/auth/login                 (customers)
    POST /api/auth/employee/register     (employees, invite code required)
    POST /api/auth/employee/login        (employees)

Usernames/emails include a timestamp so the script can be re-run against a
long-lived instance without hitting "already registered" responses. The
auth rate limiter allows 10 attempts per 5 minutes per IP.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://northstar-consultants.onrender.com"
# From the Render service environment variable EMPLOYEE_INVITE_CODE, or an
# administrator-rotated value supplied separately as EMPLOYEE_LOGIN_CODE.
INVITE = os.environ.get("EMPLOYEE_INVITE_CODE", "")
EMPLOYEE_LOGIN_CODE = os.environ.get("EMPLOYEE_LOGIN_CODE", INVITE)
# Optional: set these locally to exercise the administrator portal too.
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
ADMIN_INVITE_CODE = os.environ.get("ADMIN_INVITE_CODE", "")

STAMP = str(int(time.time()))
CUSTOMER_USER = f"qa.customer.{STAMP}"
CUSTOMER_EMAIL = f"qa.customer.{STAMP}@example.com"
CUSTOMER_PASS = "QaTest123!"
EMPLOYEE_USER = f"qa.employee.{STAMP}"
EMPLOYEE_EMAIL = f"qa.employee.{STAMP}@example.com"
EMPLOYEE_PASS = "QaWorker123!"

failures: list[str] = []


def call(path, payload=None, cookie=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read().decode()
            return r.status, raw, r.getheader("Set-Cookie") or ""
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), ""


def login(path, identifier, password, invitation_code=None):
    payload = {"identifier": identifier, "password": password}
    if invitation_code is not None:
        payload["invitation_code"] = invitation_code
    st, body, cookie = call(path, payload)
    return st, body, cookie.split(";")[0] if cookie else ""


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    if not condition:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not condition else ""))


# --- Customer portal -------------------------------------------------------
st, body, cookie = call("/api/auth/register", {
    "username": CUSTOMER_USER,
    "email": CUSTOMER_EMAIL,
    "password": CUSTOMER_PASS,
    "role": "customer",
    "terms": True,
})
check("customer register", st == 201, f"{st} {body[:160]}")
check("customer register role", '"role":"customer"' in body.replace(" ", ""))

st, body, cookie = login("/api/auth/login", CUSTOMER_USER, CUSTOMER_PASS)
check("customer login with username", st == 200 and bool(cookie), f"{st} {body[:160]}")

st, body, email_cookie = login("/api/auth/login", CUSTOMER_EMAIL, CUSTOMER_PASS)
check("customer login with email", st == 200 and bool(email_cookie), f"{st} {body[:160]}")

st, body, _ = call("/api/auth/me", cookie=cookie)
check("customer me", st == 200 and CUSTOMER_USER in body, f"{st} {body[:160]}")

st, body, _ = call("/api/enquiries", {
    "name": "QA Customer",
    "email": CUSTOMER_EMAIL,
    "service": "Procurement advisory",
    "consent": True,
    "message": "Production smoke test submitted automatically after deployment. Please delete.",
}, cookie)
check("customer enquiry", st == 201, f"{st} {body[:160]}")
try:
    created = json.loads(body)
    enquiry_id = created["id"]
    enquiry_code = created.get("code") or ""
except Exception:
    enquiry_id = None
    enquiry_code = ""
check(
    "customer enquiry has reference code",
    bool(__import__("re").match(r"^NS-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{6}$", enquiry_code)),
    enquiry_code or body[:160],
)

if enquiry_code:
    st, body, _ = call("/api/enquiries", cookie=cookie)
    check(
        "customer list includes reference code",
        st == 200 and enquiry_code in body,
        f"{st} {body[:160]}",
    )

# Customers may not change enquiry status.
if enquiry_id:
    st, body, _ = call(f"/api/enquiries/{enquiry_id}", {"status": "contacted"}, cookie,
                       method="PATCH")
    check("customer cannot update status", st == 403, f"{st} {body[:160]}")

# Customers may not sign in through the employee portal.
st, body, _ = login("/api/auth/employee/login", CUSTOMER_USER, CUSTOMER_PASS, EMPLOYEE_LOGIN_CODE)
check("customer blocked on employee login", st == 403, f"{st} {body[:160]}")

# --- Employee portal -------------------------------------------------------
# Wrong invite code is rejected without creating an account.
st, body, _ = call("/api/auth/employee/register", {
    "username": f"qa.badcode.{STAMP}",
    "email": f"qa.badcode.{STAMP}@example.com",
    "password": "Nope12345!",
    "employee_code": "definitely-wrong",
    "terms": True,
})
check("employee register rejects bad code", st == 403, f"{st} {body[:160]}")

st, body, cookie = call("/api/auth/employee/register", {
    "username": EMPLOYEE_USER,
    "email": EMPLOYEE_EMAIL,
    "password": EMPLOYEE_PASS,
    "employee_code": INVITE,
    "terms": True,
})
check("employee register with invite", st == 201, f"{st} {body[:160]}")
check("employee register role", '"role":"employee"' in body.replace(" ", ""))

st, body, emp = login("/api/auth/employee/login", EMPLOYEE_USER, EMPLOYEE_PASS, EMPLOYEE_LOGIN_CODE)
check("employee login", st == 200 and bool(emp), f"{st} {body[:160]}")

st, body, _ = call("/api/enquiries", cookie=emp)
check("employee lists enquiries", st == 200 and '"items"' in body, f"{st} {body[:160]}")

if enquiry_code:
    st, body, _ = call("/api/enquiries?q=" + urllib.parse.quote(enquiry_code), cookie=emp)
    check(
        "employee searches by reference code",
        st == 200 and enquiry_code in body and '"total":1' in body.replace(" ", ""),
        f"{st} {body[:160]}",
    )
    st, body, _ = call("/api/enquiries?q=QA%20Customer", cookie=emp)
    check(
        "employee searches by client name",
        st == 200 and enquiry_code in body,
        f"{st} {body[:160]}",
    )
    st, body, _ = call("/api/enquiries?q=zzz-no-such-enquiry", cookie=emp)
    check(
        "employee search returns empty for no match",
        st == 200 and '"items":[]' in body.replace(" ", ""),
        f"{st} {body[:160]}",
    )

st, body, _ = call("/api/summary", cookie=emp)
check("employee summary", st == 200 and '"total"' in body, f"{st} {body[:160]}")

if enquiry_id:
    st, body, _ = call(f"/api/enquiries/{enquiry_id}", {"status": "contacted"}, emp,
                       method="PATCH")
    check("employee updates status", st == 200, f"{st} {body[:160]}")

# Employees may not sign in through the customer portal.
st, body, _ = login("/api/auth/login", EMPLOYEE_USER, EMPLOYEE_PASS)
check("employee blocked on customer login", st == 403, f"{st} {body[:160]}")

# Employees cannot be created through the customer endpoint.
st, body, _ = call("/api/auth/register", {
    "username": f"qa.sneaky.{STAMP}",
    "email": f"qa.sneaky.{STAMP}@example.com",
    "password": "Nope12345!",
    "role": "employee",
    "terms": True,
})
check("customer endpoint refuses employee role", st in (400, 422), f"{st} {body[:160]}")

# --- Administrator portal --------------------------------------------------
st, body, _ = call("/admin/login")
check("admin login page", st == 200 and "Administrator sign in" in body, st)

st, body, _ = call("/api/admin/overview", cookie=emp)
check("employee blocked from admin overview", st == 403, f"{st} {body[:160]}")

st, body, _ = call("/api/admin/users", cookie=emp)
check("employee blocked from user list", st == 403, f"{st} {body[:160]}")

if enquiry_id:
    st, body, _ = call(f"/api/enquiries/{enquiry_id}", cookie=emp, method="DELETE")
    check("employee cannot delete enquiry", st == 403, f"{st} {body[:160]}")

if ADMIN_PASSWORD and ADMIN_INVITE_CODE:
    st, body, admin_cookie = login(
        "/api/auth/admin/login", ADMIN_USER, ADMIN_PASSWORD, ADMIN_INVITE_CODE
    )
    check("admin login", st == 200 and bool(admin_cookie), f"{st} {body[:160]}")
    st, body, _ = call("/api/admin/overview", cookie=admin_cookie)
    check("admin overview", st == 200 and '"admins"' in body, f"{st} {body[:160]}")
    st, body, _ = call("/api/admin/users", cookie=admin_cookie)
    check("admin user list", st == 200 and '"items"' in body, f"{st} {body[:160]}")
    st, body, _ = call("/admin", cookie=admin_cookie)
    check("admin portal page", st == 200 and "admin.js" in body, st)
    st, body, _ = login(
        "/api/auth/employee/login", ADMIN_USER, ADMIN_PASSWORD, EMPLOYEE_LOGIN_CODE
    )
    check("admin blocked on employee login", st == 403, f"{st} {body[:160]}")
else:
    print("[SKIP] admin checks (set ADMIN_PASSWORD and ADMIN_INVITE_CODE; ADMIN_USER defaults to admin)")

# --- Public pages ----------------------------------------------------------
for path in ["/", "/styles.css", "/main.js", "/register.html", "/login.html",
             "/employee/login", "/employee/register", "/admin/login",
             "/contact.html", "/about.html", "/services.html",
             "/privacy.html", "/terms.html"]:
    st, body, _ = call(path)
    check(f"page {path}", st == 200 and len(body) > 500, f"{st} ({len(body)} bytes)")

st, body, _ = call("/register.html")
check("register page asks for email", st == 200 and 'id="register-email"' in body, st)
st, body, _ = call("/employee/register")
check("employee register asks for email", st == 200 and 'id="register-email"' in body, st)
st, body, _ = call("/login.html")
check("login accepts username or email", st == 200 and "Username or email" in body, st)
st, body, _ = call("/contact.html")
check("consultation form is directly linkable", st == 200 and 'id="book"' in body, st)

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("All production smoke checks passed.")
