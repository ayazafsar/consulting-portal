LEARN YOUR WAY CONSULTANTS — DEPLOYMENT PACKAGE
================================================

WHAT'S IN THIS ZIP
------------------
backend/            FastAPI + MongoDB API (Python). Entry point: server.py
frontend/           React app (source in src/, production build in frontend/build/)
frontend/build/     Static production build of the website (this folder alone is
                    ONLY the visual site — lead forms, login, booking, and admin
                    need the backend + database running)
memory/             Project documentation and test credentials
design_guidelines.json / auth_testing.md — developer references

REQUIREMENTS TO RUN
-------------------
- Python 3.11+ and Node 18+ (only needed to rebuild the frontend)
- MongoDB (local install or a free MongoDB Atlas cluster)
- Environment variables: copy backend/.env and frontend/.env and adjust:
    backend/.env   -> MONGO_URL, DB_NAME, JWT_SECRET, ADMIN_EMAIL, ADMIN_PASSWORD,
                      EMERGENT_EMAIL_KEY, EMAIL_FROM_NAME, FRONTEND_URL (your domain)
    frontend/.env  -> REACT_APP_BACKEND_URL (where the API is reachable)

RUN LOCALLY
-----------
  cd backend && pip install -r requirements.txt && uvicorn server:app --host 0.0.0.0 --port 8001
  cd frontend && yarn install && yarn start        # dev mode
  (or serve frontend/build/ with any static server for production)

HOSTING NOTES
-------------
- This is a full-stack app. Static-only hosting (cPanel upload, plain web space)
  will show the design but forms/login/booking will NOT work without the API.
- Easy targets: Render / Railway / a VPS (backend + MongoDB), with frontend/build
  served by the backend or any static host pointed at the API URL.
- The admin account is created automatically on first start from ADMIN_EMAIL /
  ADMIN_PASSWORD. All page content (services, FAQs, tutors, courses, blogs)
  self-seeds into MongoDB on first run.
- IMPORTANT: this zip contains your private keys (.env files). Do not upload it
  to a public repository or share it.
- Database records (leads, users, bookings) are NOT in this zip — they live in
  MongoDB on the current server. Ask for a data export if you need them.
