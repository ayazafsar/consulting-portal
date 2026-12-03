# PRD — Learn Your Way Consultants Platform

## Original Problem Statement
Rebuild the consultant website "Learn Your Way Consultants" as a full-stack app (React + FastAPI + MongoDB).
Requirements source: user's previous site screenshot + "Updated Functional Requirements AA.docx" (14 functional
categories) + a detailed conversion-optimized landing page brief (11 sections, lead capture to CRM, CMS-driven
content, analytics). User decisions: (1) landing page + navigation + all category pages as "Coming Soon"
placeholders; (2) lead capture saves to DB + sends email confirmation now; (3) JWT email/password auth;
(4) keep forest green + gold brand, modernized SaaS look; (5) award-level craft (framer-motion, lenis,
kinetic masked hero, editorial marquee, parallax).

## User Personas
- Students seeking education guidance (admissions, scholarships, SOPs)
- Parents seeking clarity for their children
- Professionals considering career transitions
- People overwhelmed by too many education/career options
- Admin (site owner) managing content, leads, and future category hubs

## Architecture
- Frontend: React 19 + Tailwind + shadcn/ui, framer-motion reveals, Lenis smooth scroll, react-router v7
- Backend: FastAPI + Motor (MongoDB), JWT auth via httpOnly cookies (access 15m + refresh 7d), bcrypt,
  brute-force lockout (5 attempts → 15 min), admin auto-seed from env
- Email: Emergent managed Resend proxy (EMERGENT_EMAIL_KEY), lead confirmation emails, guardrail-gated sends
- DB collections: users, login_attempts, password_reset_tokens, leads, notify_list, services, testimonials,
  faqs, case_studies, categories, site_content, analytics_events
- Analytics: /api/analytics/events tracks page_view, cta_click, form_start, intake_step_complete,
  form_complete, booking_conversion, scroll_depth

## Core Requirements (static)
- 11-section conversion landing page with one primary CTA per section
- Multi-step lead intake (goal → role → timeline → contact), source-tagged, CRM record + email confirmation
- Navigation + routes for all 12 functional categories (placeholder hubs until filled)
- JWT auth with registration rules from the requirements doc (11-digit phone, 8–15 char password policy)
- CMS-ready content collections (services, testimonials, FAQs, case studies, site/footer content)

## Implemented (2026-09-12)
- Full landing page: kinetic masked-reveal hero w/ mouse-tilt 3D chevron emblem, editorial gold marquee,
  count-up metrics + CMS testimonials, problem section, CMS services grid, 4-step process, why-us bento,
  before/after case studies, inline multi-step lead capture, searchable FAQ accordion, final CTA, CMS footer
- Lead pipeline: POST /api/leads → MongoDB record (status "new", source tag) + branded confirmation email
  via Resend proxy (verified 202 Accepted, confirmation_email_sent=true)
- Auth: register/login/logout/me/refresh/forgot/reset, admin seed, lockout, split-screen auth pages
- 12 category "Coming Soon" hub pages with breadcrumb, notify-me capture (/api/notify), and booking CTA
- Sticky mobile CTA, mega-dropdown nav (Services/Resources), scroll-depth + CTA analytics
- Seed data for services (6), testimonials (3), case studies (3), FAQs (6), categories (12), site content
- Test credentials documented in /app/memory/test_credentials.md

## Implemented (2026-09-12, iteration 2)
- Admin Leads Inbox at /admin/leads: admin-only guard (sign-in prompt for guests, access-denied for non-admins),
  stats cards (total / new / calls scheduled / converted + conversion rate), search, status filters with counts,
  source filter, sortable leads table, slide-over detail panel with contact shortcuts, all intake fields,
  confirmation-email indicator, internal notes (saved to DB), and pipeline status updates
  (new → contacted → call_scheduled → converted → not_a_fit)
- Backend: PATCH /api/leads/{id} (admin-only; 401 anon / 403 non-admin / 400 invalid status / 404 missing)
- Navbar: "Leads Inbox" link in the admin avatar menu
- Fix: intake "current stage" field no longer clobbers the lead pipeline status (renamed to current_stage)

## Implemented (2026-09-12, iteration 3)
- Admin Content Editor at /admin/content: tabbed CMS for Services, Testimonials, FAQs, Case Studies
  (add / edit / delete with two-step confirm, slide-over forms, display-order control, icon picker for services)
  plus a Site & Footer tab (brand mission, contact details, social links, landing-page proof metrics)
- Backend: admin-only POST/PUT/DELETE /api/content/{name} with per-collection validation, PUT /api/content/site
- Shared AdminGuard (guests → sign-in prompt, non-admins → access denied) and AdminNav pills linking
  Leads Inbox ↔ Content Editor; both linked from the admin avatar menu
- Verified live: FAQ edit appeared on the public landing page instantly; add/delete testimonial round-trip OK

## Implemented (2026-09-12, iteration 4)
- Online Tutoring hub (/services/online-tutoring): 4 seeded tutors with subjects/rates/ratings, booking
  sheet with 14-day date strip + GMT slot picker (booked/past slots blocked, double-booking → 409),
  confirmation email, My Sessions (login-gated, keyed by account email) with cancel (two-step confirm)
  and post-session star rating + feedback
- Quranic Studies hub (/quranic-studies): 5 seeded courses with category + level filters, course detail
  pages (/quranic-studies/:id) with outcomes/curriculum/instructor/sticky enroll card, enrollment with
  confirmation email (duplicate enrollment → 409), My Learning list for logged-in users
- Backend: tutors, quranic_courses, tutoring_sessions, enrollments collections; availability engine;
  optional-auth booking (guests can book/enroll, accounts see their history); email notes that meeting
  links are sent before sessions (no fake links)
- Both hubs removed from Coming Soon rotation; nav/footer links now land on live pages
- Note: confirmation emails to fake domains (e.g. @example.com test accounts) are rejected by the email
  proxy with 422 — expected; real recipient addresses deliver fine (verified with resend.dev test address)

## Implemented (2026-09-12, iteration 5)
- Tutor & Course Manager: Tutors and Courses added to the admin Content Editor (add/edit/delete, list-type
  fields for tags/outcomes/curriculum, select fields for category/level, decimal rates) — edits go live on
  the tutoring and catalog pages instantly; backend write map extended (tutors, courses → quranic_courses)
  with validation (rating 0–5, non-negative prices)
- Session Reminders: background scheduler (checks every 30 min) emails learners the day before an upcoming
  session with tutor/time/topic details; reminder_sent flag prevents duplicates; verified live
  (reminder delivered for a tomorrow-dated test booking)
- Fix: admin list reads for tutors/courses 404'd (public GET map missing the two collections) — added

## Implemented (2026-09-12, iteration 6)
- Blog Hub (/blogs + /blogs/:slug): public article hub with debounced search, category pills, cover-image
  cards, read-time and like counts, article pages with editorial typography, like toggle (anonymous
  localStorage fingerprint, server-computed counts), PDF download (fpdf2), and related posts
- Blog Manager (/admin/blogs, third admin section): create/edit/delete posts, draft vs published states,
  auto slugs, live word counter, 150–500-word publish rule enforced server-side (short drafts blocked
  with a clear message), reader-accurate preview before publishing
- 4 published seed articles (Admissions, Careers, Language Tests, Quranic Studies) + 1 draft to demo
  the publish gate; verified: search/filter/like/download/related/preview/publish-block all working

## Implemented (2026-10-09, text changes)
- Branding: All "Learn Your Way Consultants" and "Learn Your Way" instances replaced with "LearnYourWay"
  throughout frontend (components, pages) and backend (server.py seeds, email templates, API messages)
- Navigation: "Statement of Purpose" removed from SERVICE_CATEGORIES (categories.js), SERVICES_SEED,
  CATEGORIES_SEED, and its route is no longer registered (falls to 404 page)
- Client Results section (TrustBar): Metrics/statistics grid (500+ clients, 98% success, etc.) removed;
  only testimonials (written client comments) remain
- Mansoor Azam testimonial role updated to "Master's student, University of Munich, Germany" in DB + seed
- Tutors: All 4 old tutors deleted; 7 new tutors added to DB and TUTORS_SEED:
  Dr Ayaz Afsar (Comparative Study of Bible & Quran), Dr Umaima Kamran (English Language & Linguistics),
  Dr Shaheen-uz-Zaman (IELTS & TOEFL), Dr Faseeha Ayaz (Interview Prep),
  Dr Awais Wassi (English Language & Literature), Fatima Khan (IT & AI Training),
  Adeeba Waqar (Communication Skills)
- Quranic courses: Deleted "Quran Memorization: Juz Amma" and "Advanced Recitation & Ijazah Preparation";
  added 4 new modules: Quranic Narrative Discourse, Quranic Stylistics,
  Comparative Study of the Bible and the Quran, Quran in its Historical Context
- Updated instructor names on existing 3 courses in DB to match new tutor names
- FAQ "Who is LearnYourWay for?" updated in DB

## Implemented (2026-10-19, new pages and content)
- About page at /about with exact founder content, added to navbar between Home and Services
- Blog: deleted "Starting Hifz as an Adult", added "How the Quran Tells a Story" by Dr Ayaz Afsar
- Blog tutor names updated: Sarah Chen→Dr Faseeha Ayaz, Bilal Ahmed→Dr Shaheen-uz-Zaman, "Learn Your Way Team"→"LearnYourWay Team"
- Language courses: 18 new modules (6 each for IELTS, TOEFL, English Language) at /ielts-courses, /toefl-courses, /english-language-courses
- New course categories: Language, Linguistics, Literature, AI and Digital Turn in Literature added to filter chips
- Removed Hifz filter from QuranicStudiesPage (no courses remain in that category)
- Price display removed from all course cards (QuranicStudiesPage) and course detail pages (CourseDetailPage)
- LanguageCoursePage and LanguageCourseDetailPage components created with full enrollment flow

## Backlog / Remaining
- P0: (none blocking — core admin CRM + CMS live; 2 of 12 category hubs fully built)
- P1: Fill real contact details + socials (owner must supply — editable now via Admin → Content Editor →
      Site & Footer); calendar booking stays manual per owner decision (revisit when they pick Calendly/Cal.com)
- P1: User dashboard (profile management); Google sign-in
- P2: Payments for paid sessions/courses, real video-link generation (Zoom/Teams),
      remaining category hubs (resource hub, research papers, training, interview prep, etc.)
- P2: Blog image uploads via object storage (currently URL field); new-post email notifications
      to notify_list subscribers
- P2: Analytics dashboard for admin (events are already being collected)

## Next Tasks
1. Owner supplies real contact details → enter via Content Editor → Site & Footer (no code needed)
2. Admin tutor/course manager in the admin area
3. Calendar link decision (Calendly/Cal.com URL vs. keep manual 24-hour callback)
4. Next category hub (blogs or training)

## Implemented (2026-06, Course Registration & Stripe Payments)
- Register button on every course card + detail page (Quranic Studies, IELTS, TOEFL, English Language) → modal
  (full name, email, phone, pre-filled read-only course, preferred start date ≥ today) → Stripe Checkout (USD)
- Backend: POST /api/registrations/checkout, GET /api/payments/status/{session_id} (polls Stripe, idempotent),
  POST /api/webhook/stripe, GET /api/admin/enrollments (admin only)
- Registrations stored in `enrollments` collection with type="registration" (existing free Quranic enrollments
  in same collection are filtered out of admin list; free-enroll duplicate check/my-enrollments ignore registrations)
- payment_transactions collection; confirmation email sent after paid (idempotent)
- Fee: course.price from DB (price <= 0 → 400); shown only on Stripe checkout
- Fix (2026-06): preview iframe blocked Stripe so page reloaded home; checkout now opens in new tab when framed (popup blocked → toast with link). Tested iteration_2.json
- Stripe key: STRIPE_SECRET_KEY (empty placeholder) → falls back to STRIPE_API_KEY (platform test key)
- /payment/success, /payment/cancel pages; /admin/enrollments page + AdminNav "Enrollments"
- Tested: iteration_1.json — backend 16/16, frontend 100%, real test-card payment end-to-end

## Backlog
- P1: Deploy latest batch + verify production DB/data
- P2: Per-course fee editing for language courses in admin; refund action from admin enrollments; CSV export

## Fix (2026-06): Course detail pages (Quranic + language) show DB price "$X /course" in Tutoring style inside enroll card (when price > 0). Tested iteration_3.json

## 2026-06: Listing cards show "$X /lesson" next to Register (price>0); detail label changed to /lesson. Tested iteration_4.json

## 2026-06: English Literature + AI and Digital Turn in Literature + Tutors page
- backend/literature_seed.py: 36 English Lit modules (12 submodules x 3 levels, tracks Forms&Genres / Periods, audience GCSE/A-Level/Undergraduate) + 24 AI modules (8 x 3, 2 tracks); prices $20/$25/$30 by level; stored in language_courses (programs english-literature, ai-digital-literature)
- Startup seeds a program only when it has 0 docs (safe for production: adds new data only); faculty collection seeded when empty
- Routes /english-literature-courses, /ai-digital-literature-courses (Services menu), /tutors (navbar); track filters; audience/track chips; "Tutor:" line on all course detail pages
- Admin Content Editor: "Faculty (Tutors page)" tab (editable); Online Tutoring tutors untouched
- Tested iteration_5.json (backend 13/13, frontend 100%)

## 2026-06: English Drama submodule (Tragedy, Comedy, Historical Plays) x 3 levels added to English Literature (39 modules); title-based idempotent seed for production. Tested iteration_6.json

## 2026-12: Homepage shortened (Hero, Services, Process, Why Us, Testimonials, Lead form, FAQ; removed Marquee/Problem/SuccessStories/FinalCTA and fake stats); new hero headline; meta slogan; navbar replaced with 8 main links + More dropdown (desktop >=1280, CTA >=1536). Tested iteration_7.json

## 2026-12: Static frontend build packaged at /app/learnyourway-frontend-static.zip (build dir /app/static-build), API base https://learnyourwayconsultants.com, includes _redirects + .htaccess SPA fallback
