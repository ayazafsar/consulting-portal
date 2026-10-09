#!/usr/bin/env python3
"""
Production DB migration script.
Syncs tutors, Quranic courses, testimonials, FAQ and site settings
from the current seed data to the production database via the admin API.

Usage:
    python3 migrate_production_db.py <PRODUCTION_URL> <ADMIN_EMAIL> <ADMIN_PASSWORD>

Example:
    python3 migrate_production_db.py https://myapp.emergentagent.com admin@example.com MyPass123!
"""

import sys
import json
import urllib.request
import urllib.error
import http.cookiejar

def api_call(base_url, path, method="GET", data=None, cookie_jar=None):
    url = f"{base_url}{path}"
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Content-Type", "application/json")

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
    try:
        with opener.open(req, timeout=20) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        raise RuntimeError(f"HTTP {e.code} on {method} {path}: {body}")


# ── Tutor data ──────────────────────────────────────────────────────────────
NEW_TUTORS = [
    {"name": "Dr Ayaz Afsar", "subject": "Comparative Study of the Bible and the Qur'an",
     "bio": "Specialist in comparative religious texts with extensive research experience in Biblical and Quranic scholarship.",
     "tags": ["Comparative Religion", "Biblical Studies", "Quranic Studies"], "rate": 30, "rating": 4.9, "sessions_held": 180, "order": 1},
    {"name": "Dr Umaima Kamran", "subject": "English Language and Linguistics",
     "bio": "PhD in Linguistics with a focus on applied language teaching and academic writing for international students.",
     "tags": ["Linguistics", "Academic Writing", "Language Teaching"], "rate": 25, "rating": 4.8, "sessions_held": 240, "order": 2},
    {"name": "Dr Shaheen-uz-Zaman", "subject": "IELTS and TOEFL",
     "bio": "Certified IELTS and TOEFL trainer with a proven track record of helping students achieve their target band scores.",
     "tags": ["IELTS", "TOEFL", "Test Preparation"], "rate": 22, "rating": 4.9, "sessions_held": 350, "order": 3},
    {"name": "Dr Faseeha Ayaz", "subject": "Interview Prep",
     "bio": "Expert in academic and professional interview coaching, helping students succeed in competitive university and scholarship interviews.",
     "tags": ["Interview Coaching", "Scholarship Prep", "Communication"], "rate": 28, "rating": 5.0, "sessions_held": 195, "order": 4},
    {"name": "Dr Awais Wassi", "subject": "English Language and Literature",
     "bio": "PhD in English Literature with expertise in literary analysis, critical writing, and language development at university level.",
     "tags": ["Literature", "Critical Writing", "English Language"], "rate": 25, "rating": 4.8, "sessions_held": 210, "order": 5},
    {"name": "Fatima Khan", "subject": "IT and AI Training",
     "bio": "Technology educator specializing in foundational IT skills and practical AI literacy for students and professionals.",
     "tags": ["IT", "Artificial Intelligence", "Digital Skills"], "rate": 30, "rating": 4.9, "sessions_held": 160, "order": 6},
    {"name": "Adeeba Waqar", "subject": "Communication Skills",
     "bio": "Communication skills trainer focused on professional presentation, public speaking, and interpersonal effectiveness.",
     "tags": ["Public Speaking", "Presentation Skills", "Interpersonal Skills"], "rate": 20, "rating": 4.8, "sessions_held": 190, "order": 7},
]

# ── Courses to DELETE (by title match) ──────────────────────────────────────
DELETE_COURSE_TITLES = {"Quran Memorization: Juz Amma", "Advanced Recitation & Ijazah Preparation"}

# ── Instructor updates for existing courses ──────────────────────────────────
COURSE_INSTRUCTOR_MAP = {
    "Foundations of Tajweed": "Dr Shaheen-uz-Zaman",
    "Tafsir of the Last Ten Surahs": "Dr Ayaz Afsar",
    "Quranic Arabic for Beginners": "Dr Umaima Kamran",
}

# ── New courses to ADD ────────────────────────────────────────────────────────
NEW_COURSES = [
    {"title": "Quranic Narrative Discourse", "level": "Intermediate", "category": "Tafsir",
     "instructor": "Dr Ayaz Afsar", "duration": "8 weeks", "lessons": 16, "price": 49, "order": 4,
     "description": "Examine how the Quran constructs its narratives — the stories of the prophets, repetition as emphasis, and the structural logic of Quranic storytelling.",
     "outcomes": ["Identify narrative patterns and rhetorical structures across Quranic stories",
                  "Analyse how repetition serves thematic and moral purposes",
                  "Read Quranic narratives with greater depth and appreciation"],
     "curriculum": ["What is Quranic narrative?", "The stories of the prophets", "Repetition and variation",
                    "Dialogue and character in Quranic narratives", "Structural analysis of key passages", "Seminar: close reading"]},
    {"title": "Quranic Stylistics", "level": "Advanced", "category": "Tafsir",
     "instructor": "Dr Umaima Kamran", "duration": "10 weeks", "lessons": 20, "price": 79, "order": 5,
     "description": "A literary and linguistic exploration of the Quran's rhetorical features — its imagery, rhythm, sound patterns, and devices of persuasion.",
     "outcomes": ["Identify and explain key rhetorical devices in Quranic Arabic",
                  "Analyse the Quran's use of imagery, metaphor, and sound",
                  "Situate Quranic style within the broader literary tradition of Arabic"],
     "curriculum": ["Introduction to stylistics and the Quran", "Sound and rhythm in Quranic Arabic",
                    "Imagery and metaphor", "Rhetorical devices: iltifat, repetition, parallelism",
                    "Case studies from selected surahs", "Final analysis project"]},
    {"title": "Comparative Study of the Bible and the Quran", "level": "Intermediate", "category": "Tafsir",
     "instructor": "Dr Ayaz Afsar", "duration": "12 weeks", "lessons": 24, "price": 89, "order": 6,
     "description": "A scholarly comparison of shared narratives, theological themes, and literary traditions in the Bible and the Quran.",
     "outcomes": ["Compare key narratives common to both texts with textual evidence",
                  "Understand theological similarities and differences across traditions",
                  "Apply comparative methodology to religious texts responsibly"],
     "curriculum": ["Foundations of comparative religious textual study", "Creation narratives",
                    "Prophetic figures: Ibrahim, Musa, Isa", "Ethical teachings and law",
                    "Eschatology and the afterlife", "Contemporary relevance and interfaith dialogue"]},
    {"title": "Quran in its Historical Context", "level": "Intermediate", "category": "Tafsir",
     "instructor": "Dr Ayaz Afsar", "duration": "8 weeks", "lessons": 16, "price": 59, "order": 7,
     "description": "Understand the Quran through the lens of 7th-century Arabia — its social, political, and religious environment.",
     "outcomes": ["Explain the historical and social context of key revelations",
                  "Apply knowledge of asbab al-nuzul to Quranic passages",
                  "Situate the Quran within the religious landscape of late antiquity"],
     "curriculum": ["Pre-Islamic Arabia: religion and society", "The life of the Prophet and the revelation",
                    "Meccan and Medinan surahs: themes and context", "Asbab al-nuzul: occasions of revelation",
                    "The Quran and contemporaneous religious traditions", "Historical interpretation seminar"]},
]


def migrate(base_url, admin_email, admin_password):
    jar = http.cookiejar.CookieJar()
    print(f"\n{'='*60}")
    print(f"Target: {base_url}")
    print(f"{'='*60}\n")

    # 1. Login
    print("[ 1/7 ] Logging in as admin...")
    api_call(base_url, "/api/auth/login", "POST",
             {"email": admin_email, "password": admin_password}, jar)
    print("        OK\n")

    # 2. Update Mansoor Azam testimonial
    print("[ 2/7 ] Updating Mansoor Azam testimonial...")
    testimonials = api_call(base_url, "/api/content/testimonials", cookie_jar=jar)
    mansoor = next((t for t in testimonials if t["name"] == "Mansoor Azam"), None)
    if mansoor:
        api_call(base_url, f"/api/content/testimonials/{mansoor['id']}", "PUT", {
            "name": "Mansoor Azam",
            "role": "Master's student, University of Munich, Germany",
            "quote": "I had three rejection letters and no idea why. LearnYourWay rebuilt my application strategy from scratch — this year I opened an acceptance email instead.",
            "order": mansoor.get("order", 1),
        }, jar)
        print(f"        Updated: {mansoor['id']}")
    else:
        print("        Not found — skipping")
    print()

    # 3. Replace all tutors
    print("[ 3/7 ] Replacing tutors...")
    existing_tutors = api_call(base_url, "/api/tutors", cookie_jar=jar)
    for t in existing_tutors:
        api_call(base_url, f"/api/content/tutors/{t['id']}", "DELETE", cookie_jar=jar)
        print(f"        Deleted: {t['name']}")
    for t in NEW_TUTORS:
        created = api_call(base_url, "/api/content/tutors", "POST", t, jar)
        print(f"        Created: {created['name']} | {created['subject']}")
    print()

    # 4. Handle Quranic courses
    print("[ 4/7 ] Updating Quranic courses...")
    existing_courses = api_call(base_url, "/api/quranic-courses", cookie_jar=jar)
    for c in existing_courses:
        title = c["title"]
        if title in DELETE_COURSE_TITLES:
            api_call(base_url, f"/api/content/courses/{c['id']}", "DELETE", cookie_jar=jar)
            print(f"        Deleted: {title}")
        elif title in COURSE_INSTRUCTOR_MAP:
            new_instructor = COURSE_INSTRUCTOR_MAP[title]
            api_call(base_url, f"/api/content/courses/{c['id']}", "PUT",
                     {"instructor": new_instructor}, jar)
            print(f"        Updated instructor: {title} → {new_instructor}")
    for course in NEW_COURSES:
        created = api_call(base_url, "/api/content/courses", "POST", course, jar)
        print(f"        Created: {created['title']}")
    print()

    # 5. Update site settings (mission text + keep real contact from prod)
    print("[ 5/7 ] Updating site settings (mission)...")
    site = api_call(base_url, "/api/content/site", cookie_jar=jar)
    site["mission"] = "LearnYourWay provides personalized coaching and training to help learners boost confidence, unlock potential, and achieve academic and career success."
    # Remove read-only fields before PUT
    for k in ["id", "updated_at", "updated_by"]:
        site.pop(k, None)
    api_call(base_url, "/api/content/site", "PUT", site, jar)
    print("        Mission updated\n")

    # 6. Update FAQ
    print("[ 6/7 ] Updating FAQ question text...")
    faqs = api_call(base_url, "/api/content/faqs", cookie_jar=jar)
    for faq in faqs:
        if "Learn Your Way" in faq.get("question", ""):
            api_call(base_url, f"/api/content/faqs/{faq['id']}", "PUT", {
                "question": "Who is LearnYourWay for?",
                "answer": faq["answer"],
                "order": faq.get("order", 1),
            }, jar)
            print(f"        Updated FAQ: {faq['id']}")
    print()

    # 7. Verify
    print("[ 7/7 ] Verification...")
    tutors = api_call(base_url, "/api/tutors", cookie_jar=jar)
    courses = api_call(base_url, "/api/quranic-courses", cookie_jar=jar)
    testimonials = api_call(base_url, "/api/content/testimonials", cookie_jar=jar)
    mansoor_check = next((t for t in testimonials if t["name"] == "Mansoor Azam"), {})
    print(f"        Tutors:   {len(tutors)} (expected 7)")
    print(f"        Courses:  {len(courses)} (expected 7)")
    print(f"        Mansoor:  {mansoor_check.get('role', 'NOT FOUND')}")
    for t in tutors:
        print(f"          - {t['name']}")
    for c in courses:
        print(f"          - {c['title']}")

    print("\n" + "="*60)
    print("Migration complete.")
    print("="*60 + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__)
        sys.exit(1)
    migrate(sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3])
