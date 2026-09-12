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

## Backlog / Remaining
- P0: (none blocking — core admin CRM + CMS live)
- P1: Fill real content per category hub; real contact details, social links, owner notification email
      (needs owner's real email address), calendar booking integration (e.g. Cal.com/Calendly)
- P1: User dashboard (profile management per category #5), Google sign-in (category #3)
- P2: Full builds of category features (tutoring booking + payments, cart, blogs CMS, resource hub,
      research papers, training certificates, AI mock interviews, SOP library)
- P2: Analytics dashboard for admin (events are already being collected)

## Next Tasks
1. Admin panel (leads inbox + content editor)
2. Calendar booking link inside confirmation email + success screen
3. Replace placeholder contact info/socials with real ones (owner input needed)
4. Begin priority category hub (user choice: likely Online Tutoring or Quranic Studies)
