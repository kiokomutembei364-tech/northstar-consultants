# Deploy Instructions for NorthStar Portal Fix

## Summary
The portal 422 error has been fixed locally. Two changes need to be deployed to Render production:

### Fix 1: forms.js - Already Deployed ✅
- **File**: `public/assets/js/forms.js`
- **Change**: Both login and register forms now include `Content-Type: application/json` header
- **Status**: Already deployed via GitHub commit 790cf35
- **No action needed**

### Fix 2: app.py - Needs Deployment 🔧
- **File**: `app.py`
- **Change**: Reverted auth endpoints to use Pydantic model-based JSON parsing
  - Register: `(payload: RegisterIn, request: Request, response: Response)` 
  - Login: `(payload: LoginIn, request: Request)`
  - Removed `body_text` parsing lines that caused 400 errors
- **Action**: Deploy to Render

## How to Deploy app.py to Render

### Option 1: Render Dashboard (Recommended)
1. Open Render: https://dashboard.render.com/
2. Navigate to your service: `srv-dc9k2rfavr4c73d2ijug`
3. Click on **Deploys** tab
4. Click **New Manual Deploy**
5. Add a message: "Revert auth endpoints to Pydantic models - fix 422 errors"
6. Click **Create Deploy**
7. Wait 2-5 minutes for deployment to propagate
8. Test: `curl -X POST -H "Content-Type: application/json" -d '{"email":"test@test.com","password":"Test123!","role":"customer","terms":true}' https://northstar-consultants.onrender.com/api/auth/register`

### Option 2: Git Push
If git is available in your environment:
```bash
git add app.py
git commit -m "Revert auth endpoints to Pydantic models - remove body_text parsing"
git push
```
Render will auto-deploy on push.

### Option 3: Render API
```bash
curl -X POST \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_RENDER_API_KEY" \
  -d '{"source": "git"}' \
  https://api.render.com/v1/services/srv-dc9k2rfavr4c73d2ijug/deploys
```

## Test After Deployment
Once deployed, test all portal functionality:

### Registration
```bash
curl -X POST https://northstar-consultants.onrender.com/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"verify@test.com","password":"Verify123!","role":"customer","terms":true}'
```
✅ Expected: 201 Created

### Login
```bash
curl -X POST https://northstar-consultants.onrender.com/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"identifier":"verify@test.com","password":"Verify123!","remember":false}'
```
✅ Expected: 200 OK

### Book Consultation
- Click "Book a consultation" on the dashboard → should open contact form
- Submit the form → enquiry should be created

### 3D Engagement Orbit
- Visit customer dashboard
- Verify the fibonacci sphere orbit feature loads with drag-rotate, coloured status points, and tooltips

## Rollback (if needed)
If something goes wrong, Render keeps previous deploys. Go to Deploys tab → click on previous deploy to restore.

## Verification Checklist
- [ ] Registration returns 201 with explicit Content-Type header
- [ ] Login returns 200 with explicit Content-Type header
- [ ] Customer dashboard loads with 3D orbit feature
- [ ] Employee dashboard works with the current employee invitation code
- [ ] Book consultation / contact form submits successfully
- [ ] Employee status update refreshes stats correctly