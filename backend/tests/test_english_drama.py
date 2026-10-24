# Tests: English Drama submodule (3 levels) under English Literature
import os
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
PRICES = {"Beginner": 20, "Intermediate": 25, "Advanced": 30}
AUD = {"Beginner": "GCSE", "Intermediate": "A-Level", "Advanced": "Undergraduate / University"}


def _lit():
    r = requests.get(f"{BASE_URL}/api/language-courses", params={"program": "english-literature"})
    assert r.status_code == 200
    return r.json()


def test_drama_three_levels():
    drama = [d for d in _lit() if d["title"].startswith("English Drama")]
    assert sorted(d["title"] for d in drama) == ["English Drama (Advanced)", "English Drama (Beginner)", "English Drama (Intermediate)"]
    for d in drama:
        assert d["track"] == "Literary Forms and Genres"
        assert d["instructor"] == "Dr Awais Wasi"
        assert d["audience"] == AUD[d["level"]]
        assert d["price"] == PRICES[d["level"]]
        assert d["lessons"] == 6 and len(d["curriculum"]) == 6
        assert len(d["outcomes"]) == 3
        assert "english drama" in " ".join(d["outcomes"]).lower()
        cur = " ".join(d["curriculum"]).lower()
        assert "traged" in cur and ("comed" in cur or "comic" in cur) and "histor" in cur
        assert "_id" not in d and isinstance(d["id"], str)
        desc = d["description"].lower()
        assert "tragedy" in desc and "comedy" in desc and "historical" in desc


def test_drama_ordering():
    titles = [d["title"] for d in _lit()]
    i_ss = titles.index("Short Story (Advanced)")
    assert titles[i_ss + 1:i_ss + 4] == ["English Drama (Beginner)", "English Drama (Intermediate)", "English Drama (Advanced)"]
    assert titles[i_ss + 4].startswith("Literary Criticism")


def test_drama_detail():
    d = [x for x in _lit() if x["title"] == "English Drama (Intermediate)"][0]
    r = requests.get(f"{BASE_URL}/api/language-courses/{d['id']}")
    assert r.status_code == 200
    assert r.json()["title"] == "English Drama (Intermediate)" and r.json()["price"] == 25


def test_forms_track_count():
    forms = [d for d in _lit() if d["track"] == "Literary Forms and Genres"]
    assert len(forms) == 15
