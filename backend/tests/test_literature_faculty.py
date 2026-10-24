# Tests: English Literature + AI Digital Literature programs, existing programs regression, Faculty CMS
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
ADMIN = {"email": "admin@learnyourwayconsultants.com", "password": "LYW-Admin-2026!"}
PRICES = {"Beginner": 20, "Intermediate": 25, "Advanced": 30}


@pytest.fixture(scope="module")
def admin_session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json=ADMIN)
    if r.status_code != 200:
        pytest.skip(f"admin login failed {r.status_code}")
    return s


# --- English Literature program ---
class TestEnglishLiterature:
    def test_39_modules(self):
        r = requests.get(f"{BASE_URL}/api/language-courses", params={"program": "english-literature"})
        assert r.status_code == 200
        data = r.json()
        assert len(data) == 39
        titles = {d["title"].rsplit(" (", 1)[0] for d in data}
        assert len(titles) == 13
        for d in data:
            assert "_id" not in d
            assert d["program"] == "english-literature"
            assert d["title"] and d["description"] and d["instructor"] and d["track"]
            assert len(d["curriculum"]) == 6 and d["lessons"] == 6
            assert len(d["outcomes"]) > 0
            assert d["price"] == PRICES[d["level"]]
            assert d["audience"], d["title"]
        levels = [d["level"] for d in data]
        assert levels.count("Beginner") == levels.count("Intermediate") == levels.count("Advanced") == 13

    def test_audience_mapping(self):
        data = requests.get(f"{BASE_URL}/api/language-courses", params={"program": "english-literature"}).json()
        aud = {d["level"]: d["audience"] for d in data}
        assert "GCSE" in aud["Beginner"]
        assert "A-Level" in aud["Intermediate"]
        assert "Undergraduate" in aud["Advanced"] or "University" in aud["Advanced"]
        print("audience:", aud)

    def test_expected_submodules(self):
        data = requests.get(f"{BASE_URL}/api/language-courses", params={"program": "english-literature"}).json()
        joined = " | ".join(d["title"] for d in data)
        for kw in ["Poetry", "Novel", "Short Story", "Literary Criticism", "Anglo-Saxon", "Medieval",
                   "Renaissance", "English Drama", "Romantic", "Victorian", "Modern", "Postmodern", "Postcolonial"]:
            assert kw in joined, kw
        print("tracks:", sorted({d["track"] for d in data}))

    def test_detail_by_id(self):
        data = requests.get(f"{BASE_URL}/api/language-courses", params={"program": "english-literature"}).json()
        cid = data[0]["id"]
        r = requests.get(f"{BASE_URL}/api/language-courses/{cid}")
        assert r.status_code == 200
        assert r.json()["id"] == cid and r.json()["title"] == data[0]["title"]


# --- AI and Digital Turn in Literature ---
class TestAILiterature:
    def test_24_modules_2_tracks(self):
        r = requests.get(f"{BASE_URL}/api/language-courses", params={"program": "ai-digital-literature"})
        assert r.status_code == 200
        data = r.json()
        assert len(data) == 24
        tracks = {d["track"] for d in data}
        assert tracks == {"AI Tools in Literature Teaching and Research", "AI Changing Literature"}
        for d in data:
            assert d["price"] == PRICES[d["level"]]
            assert len(d["curriculum"]) == 6
            assert d["instructor"] == "Dr Ayaz Afsar"


# --- Regression existing programs ---
class TestExistingPrograms:
    @pytest.mark.parametrize("program", ["ielts", "toefl", "english-language"])
    def test_six_modules(self, program):
        data = requests.get(f"{BASE_URL}/api/language-courses", params={"program": program}).json()
        assert len(data) == 6
        print(program, [(d["title"], d["price"], d.get("track")) for d in data])

    def test_no_duplicate_literature_seed(self):
        data = requests.get(f"{BASE_URL}/api/language-courses").json()
        assert len(data) == 18 + 39 + 24


# --- Faculty CMS ---
class TestFaculty:
    def test_public_get(self):
        r = requests.get(f"{BASE_URL}/api/content/faculty")
        assert r.status_code == 200
        data = r.json()
        assert [f["name"] for f in data] == ["Dr Ayaz Afsar", "Dr Umaima Kamran", "Dr Shaheen uz Zaman", "Dr Awais Wasi"]
        assert data[0]["institution"] == "University of Manchester"
        assert "AI and Digital Turn in Literature" in data[0]["courses"]
        assert all("_id" not in f for f in data)

    def test_anon_write_401(self):
        fid = requests.get(f"{BASE_URL}/api/content/faculty").json()[0]["id"]
        assert requests.post(f"{BASE_URL}/api/content/faculty", json={"name": "TEST_x"}).status_code == 401
        assert requests.put(f"{BASE_URL}/api/content/faculty/{fid}", json={"bio": "x"}).status_code == 401
        assert requests.delete(f"{BASE_URL}/api/content/faculty/{fid}").status_code in (401, 405)

    def test_admin_update_and_revert(self, admin_session):
        f = requests.get(f"{BASE_URL}/api/content/faculty").json()[3]
        orig_bio = f.get("bio", "")
        r = admin_session.put(f"{BASE_URL}/api/content/faculty/{f['id']}", json={"bio": "TEST_bio"})
        assert r.status_code == 200 and r.json()["bio"] == "TEST_bio"
        got = [x for x in requests.get(f"{BASE_URL}/api/content/faculty").json() if x["id"] == f["id"]][0]
        assert got["bio"] == "TEST_bio" and got["name"] == f["name"]
        r = admin_session.put(f"{BASE_URL}/api/content/faculty/{f['id']}", json={"bio": orig_bio})
        assert r.status_code == 200

    def test_admin_create_validation_and_delete(self, admin_session):
        r = admin_session.post(f"{BASE_URL}/api/content/faculty", json={"name": ""})
        assert r.status_code == 422
        r = admin_session.post(f"{BASE_URL}/api/content/faculty",
                               json={"name": "TEST_Tutor", "courses": ["IELTS"], "order": 99})
        assert r.status_code == 201
        fid = r.json()["id"]
        d = admin_session.delete(f"{BASE_URL}/api/content/faculty/{fid}")
        assert d.status_code in (200, 204)
        names = [x["name"] for x in requests.get(f"{BASE_URL}/api/content/faculty").json()]
        assert "TEST_Tutor" not in names
