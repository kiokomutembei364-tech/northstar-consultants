# NorthStar — final deployment summary

Live site: https://northstar-consultants.onrender.com
GitHub: https://github.com/kiokomutembei364-tech/northstar-consultants
Render service: `srv-dc9k2rfavr4c73d2ijug`

## Final commits

| Commit | Change |
|---|---|
| `0508c55` | Restore Pydantic request models for register/login |
| `bf3502c` | Fix `payload.get()` registration 500; block source/DB/config exposure; security headers; session secret persistence; origin checks; rate-limiter pruning |
| `b27464b` | Add `/admin` portal; friendly `/contact`, `/about`, `/services`, `/privacy`, `/terms` routes; guard dashboard HTML URLs |
| `3f06308` | Add required consent checkbox to consultation form |
| `a3cd843` | Load `contact.js` so the form POSTs instead of doing a native GET |
| `6ccfb56` | Fix consultation success/error message element ID |
| `f083834` | Rate limit by real client IP from `X-Forwarded-For` (not the shared Render proxy IP) |
| `cb5ff46` | Fix blank sign-in/register pages by loading `main.js` (reveal cards were stuck at `opacity: 0`) |
| `509a2ee` | Split customer and employee portals into separate pages and endpoints |
| `d9bcce9` | Add two-step login codes (email/SMS OTP), role-locked portals, code resend/expiry/attempt limits |
| `1186b43` | Make Terms and Conditions and Privacy Policy links explicit on all auth pages |
| `d0d134a` | Add username sign-in, customer portal isolation, clickable consent, update contact email |
| `312c2dc` | Fix employee register username lookup; customer login copy is username-first; nav auth links synced |
| `96f37ed` | Remove optional email/phone fields from customer and employee registration |
| `00199f3` | Email new consultation requests to the website inbox |
| `5f029c3` | Send consultation emails through Resend HTTPS API (Render blocks SMTP) |
| `eac5264` | Send identifying headers to Resend so Cloudflare accepts API requests |
| `1a716c6` | Require account email + username, sign in by username or email, add password changes, show portal names, suggest free usernames, and link booking CTAs to `/contact#book` |
| `4046c40` | Add unique enquiry reference codes and employee/admin search; split the administrator portal from the employee portal with its own sign-in and full account-management powers |
| `bf732f4` | Wrap the signed-in portal header actions on narrow screens so the account buttons are not clipped |
| `54fdd37` | Replace invented homepage statistics with honest claims drawn from NorthStar's actual services, approach, location and independence |
| `c928e4e` | Conservative polish: shared styles, simpler customer portal, repeated markup cleaned without changing verified claims |
| `00734cd` | Correct contact-form sharing note to match privacy policy; no marketing lists; see policy for necessary sharing |
| `b1e3741` | Require separate unique admin-managed employee/admin invitation codes; let admins rotate codes and delete every account type; add customer one-time email password reset; restore customer 3D; harden sessions, origins, navigation, and secret comparison |
| `c2f440e` | Require session version; revoke previously issued sessions on password reset; sync production smoke test |
| `94fca55` | Require invitation codes in production smoke test |
| `b2117ce` | Stop printing generated credentials to logs |

### Invitation-code and password-reset configuration

- `EMPLOYEE_INVITE_CODE`: employee registration + employee sign-in code.
- `ADMIN_INVITE_CODE`: administrator sign-in code; must be unique and not similar to `EMPLOYEE_INVITE_CODE`.
- Both codes are stored in the private database after first seeding; administrator-rotated values take precedence over environment values on restart.
- An administrator can change either code at `/admin`; currently set codes are not displayed in admin pages or returned by APIs.
- `PUBLIC_BASE_URL` (optional): trusted public origin for emailed reset links. Render's `RENDER_EXTERNAL_URL` or the production NorthStar URL is used when not set.
- `PASSWORD_RESET_TTL_SECONDS` (optional): reset-link expiry, 300-86400 seconds; default 3600.
- Customer reset links are one-time, expire, are stored as keyed hashes, and invalidate previously issued sessions. Reset responses do not reveal whether an email has an account.

### Account creation, names, and passwords

Customer and employee registration requires a **unique username**, a **unique
email address**, and a password (minimum 6 characters); email and username are no
longer optional. Sign-in accepts **either username or email**, plus password.
Email address verification by a confirmation link is not part of this flow.

Both portals greet the signed-in person by username (falling back to a legacy
email/phone identifier) rather than an empty value. Customer and employee
account holders can change their password at **`/account/password`** by entering
the current and new password; the page is session-guarded. Links are available
from customer, employee, and admin portals. Customer sign-in also has
**Change password** and **Forgot password** options at `/reset-password`, which
use a one-time emailed reset link rather than requiring entry to the portal;
`/forgot-password` redirects there.

When a username collides, registration explains that it is taken and offers
available one-click alternatives. When an email collides, registration explains
that it is already registered and offers sign-in or a different address. Form
buttons return to their normal label (for example **Sign in** / **Create
account**), not a stuck “Working…” state; the button is disabled only while the
request is in progress.

### Consultation booking shortcut

Consultation CTAs (“Book a consultation” / “Book a discovery call”) go directly
to **`/contact#book`**, scrolling to the booking form. The customer portal’s
“New enquiry” and empty-state actions use the same destination. The form itself
has `id="book"`.

## Separate portals

| Portal | Sign in | Register |
|---|---|---|
| Customer | `/login` | `/register` |
| Employee | `/employee/login` | `/employee/register` (invite code required) |
| Administrator | `/admin/login` | none; provisioned from `ADMIN_USER` / `ADMIN_PASSWORD` |

Each portal rejects the other roles with a clear 403 message rather than
silently signing the person into the wrong dashboard. Anonymous visits to
`/dashboard/customer`, `/dashboard/employee` and `/admin` redirect to their own
sign-in page.

The administrator portal is a separate role, not an employee view. It can
monitor both customer and employee portals (registrations, sign-ins, last
activity, enquiries and chat events), promote or demote accounts between
customer, employee and administrator, activate or deactivate accounts, delete
accounts, permanently delete enquiries, export CSV, and open the employee
workspace. An administrator cannot demote, deactivate or delete their own
account, and the last active administrator cannot be removed. There is no
public administrator registration.

## Enquiry reference codes and search

Every enquiry receives a unique, human-readable reference code in the form
`NS-XXXXXX` (for example `NS-7K4Q2M`), using an alphabet without 0/O or 1/I/L
look-alikes. The code appears in the customer portal, the employee portal, the
administrator portal, the CSV export, and the internal notification email. The
code is also returned to the client immediately after the contact form submits,
so they can quote it when contacting NorthStar. Existing databases are migrated
and any old enquiries are backfilled on startup.

Employees and administrators can search the enquiry register by reference code,
client name, email address, organisation, service, message text and status.
Search is case-insensitive, combines with the status filters, and exposes no
records across customer accounts. Customers can search their own enquiries but
never another customer's.

## Two-step login (OTP)

When a delivery provider is configured and `OTP_ENABLED=true`, sign-in is:

1. Email/phone + password.
2. A 6-digit code sent to the registered email address, falling back to SMS.
3. Code verification creates the session cookie.

Controls: 10-minute expiry, single use, 5 attempts per code, 60-second resend
cooldown, per-IP rate limits, HMAC-hashed codes (plaintext codes are never
stored), and destination masking in responses. Registration while OTP is
active does not create a session; the person signs in normally.

If `OTP_ENABLED` is on but no provider is configured, the app logs a warning
and keeps password-only login so users are not locked out.

### Provider environment variables

Email (SMTP):

| Key | Example |
|---|---|
| `OTP_ENABLED` | `true` |
| `SMTP_HOST` | `smtp.gmail.com` / `smtp-relay.brevo.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USER` | mailbox login |
| `SMTP_PASSWORD` | app password / SMTP key |
| `SMTP_FROM` | `NorthStar <hello@yourdomain>` |

SMS (Africa's Talking preferred for Kenya, or Twilio):

| Key | Notes |
|---|---|
| `AFRICASTALKING_USERNAME` | `sandbox` or live app username |
| `AFRICASTALKING_API_KEY` | API key |
| `AFRICASTALKING_FROM` | optional sender ID / shortcode |
| `TWILIO_ACCOUNT_SID` | alternative to Africa's Talking |
| `TWILIO_AUTH_TOKEN` | |
| `TWILIO_FROM_NUMBER` | E.164 sender number |

Customer accounts with an email address use email first; phone-only accounts
use SMS. If email delivery fails, the app falls back to SMS when configured.

## What works (verified live)

- Customer registration, sign-in, sign-out
- Customer portal: enquiry table, counts, status badges, live 3D engagement orbit
- Consultation booking form: validation, consent, success message, enquiry stored
- Employee registration (invite-gated), sign-in through the employee portal
- Employee portal: all enquiries, status updates reflected immediately to customers
- Employee and admin enquiry search by code, client, email, organisation, service, message and status
- Unique `NS-XXXXXX` reference code on every enquiry, visible to customers and staff
- Admin portal at `/admin` with its own `/admin/login`: full register, account
  management, filters, status updates, enquiry deletion, CSV export
- Public pages: `/`, `/about`, `/services`, `/contact`, `/privacy`, `/terms`
- Separate customer and employee portal pages, each rejecting the wrong role
- Username-based sign-in with unique usernames; legacy email/phone fallback remains
- Public contact email updated to `northstarconsultantske@gmail.com`
- Customer-facing pages no longer surface employee portal links
- Consent checkbox rows are clickable and submit stays disabled until accepted
- Two-step sign-in flow (password → 6-digit code) with resend and lockout
- Security: `/app.py`, `/data/northstar.db`, dotfiles, configs, docs all return 404;
  HSTS, CSP, nosniff, frame-deny; HttpOnly+Secure+SameSite cookies;
  cross-origin auth attempts return 403; per-client rate limiting

## Verification results

- Offline FastAPI suite: **86/86 passed** (includes portal separation, username
  sign-in, OTP challenge/verify/resend/expiry/attempt-limit, delivery fallback,
  Terms/Privacy links, username fields, and consent wiring)
- Administrator portal suite: **38/38 passed** (seeded admin, separate sign-in,
  role guards, account promotion/activation/deletion, self-protection and
  last-administrator protection, enquiry update/delete, employee workspace)
- Enquiry reference-code and search suite: **30/30 passed** (code format and
  uniqueness, customer isolation, search by code/name/message/service,
  case-insensitive search, status combination, literal wildcards, and legacy
  database backfill)
- Live API/security suite: **31/31 passed**
- Live security hardening suite: **24/24 passed**
- Browser E2E: customer register/login, 3D orbit, consultation POST,
  employee login/status update, admin filters + CSV download, customer sees update
- Browser OTP E2E (local server with fake sender): password step → code panel →
  wrong-code error → correct code → customer dashboard; employee portal +
  resend → employee dashboard → admin portal
- Verified on `1a716c6`: offline FastAPI suite **86/86**, focused
  account-feature suite **22/22**, full live production smoke checks, and Resend
  payload checks passed. Live checks covered registration with required email +
  username, username/email login, wrong-role guards, consultation submission,
  password fields, password change (old rejected / new accepted), booking shortcuts,
  duplicate username suggestions, duplicate email sign-in guidance, and email
  notification payload construction.
- Verified live on `1a716c6`: Render auto-deploy **Deploy succeeded**; public
  home, registration, login, contact, and booking routes return 200.

- Live deployment `d9bcce9` verified: both portal pages load the code panel,
  customer registration/sign-in work with OTP dormant, OTP endpoint rejects
  requests while disabled, employee registration shows the invite field

## Consultation email notifications

Every consultation/enquiry submission sends an email to
`northstarconsultantske@gmail.com` (override with `NOTIFY_EMAIL`). The client's
address is set as `Reply-To`, so replying goes straight to them. Delivery
failures are logged and never lose the enquiry.

Render blocks outbound SMTP ports (25/465/587), so production uses Resend over
HTTPS:

1. Create a free account at https://resend.com using the business email.
2. Create an API key with sending access.
3. Add it to Render as `RESEND_API_KEY` (secret), then redeploy.

Optional env vars: `EMAIL_FROM` (default
`NorthStar Website <onboarding@resend.dev>`) and `NOTIFY_EMAIL`. With the
`onboarding@resend.dev` sender, Resend only delivers to the Resend account
owner's address; verify a domain to email other recipients. SMTP remains as a
fallback for environments that allow it.

Verified live on `eac5264`: submitting an enquiry logs
`Enquiry notification sent to northstarconsultantske@gmail.com.` and Resend
accepts the message. Check the spam folder the first time and mark it "not
spam".

## Important limitation: data persistence

The Render service is on the **free plan**, which has an ephemeral filesystem.
The SQLite database (`data/northstar.db`) is wiped on every deploy or restart.
Accounts and enquiries survive while the instance is running, but not redeploys.

To make data permanent, either:

1. Upgrade the Render service to a paid instance and attach a persistent disk,
   then set `DATA_DIR` to the disk mount path (e.g. `/var/data`), or
2. Move storage to an external managed Postgres/Supabase/Neon database.

## Notes

- OTP is **disabled by decision**: employee/admin sign-in uses password +
  invitation code; customer sign-in uses password unless OTP is explicitly
  enabled. Do not set `OTP_ENABLED=true` unless that decision is explicitly
  reversed. While disabled, `/api/auth/otp/verify` returns 400 and login issues
  the session directly after the applicable checks, so no OTP code is requested.
- Employee registration and employee sign-in require `EMPLOYEE_INVITE_CODE`.
  Administrator sign-in separately requires `ADMIN_INVITE_CODE`. Both are
  generated in Render if not supplied; rotate them in `/admin`, or in Render
  environment variables before first seeding, if they have been shared.
- Test accounts created during acceptance testing remain until the next restart
  (they are wiped with the ephemeral database).
