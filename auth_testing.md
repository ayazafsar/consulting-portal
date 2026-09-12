# Auth Testing Playbook — Learn Your Way Consultants

## Credentials (see /app/memory/test_credentials.md)
- Admin: admin@learnyourwayconsultants.com / LYW-Admin-2026! (role: admin)

## Endpoints
- POST /api/auth/register {first_name, last_name, email, phone (11 digits), password (8-15, letters+numbers+special)}
- POST /api/auth/login {email, password} — sets httpOnly access_token + refresh_token cookies; 5 failed attempts = 15 min lockout
- POST /api/auth/logout
- GET /api/auth/me
- POST /api/auth/refresh
- POST /api/auth/forgot-password {email} — reset link logged to backend console
- POST /api/auth/reset-password {token, password}

## Verify
```
curl -c /tmp/c.txt -X POST $API/api/auth/login -H "Content-Type: application/json" \
  -d '{"email":"admin@learnyourwayconsultants.com","password":"LYW-Admin-2026!"}'
curl -b /tmp/c.txt $API/api/auth/me
```
Expect user object with role "admin" on both calls. Mongo: db.users bcrypt hash starts with $2b$, unique index on users.email.
