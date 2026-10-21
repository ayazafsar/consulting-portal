# Course Registration + Stripe Checkout + Admin enrollments API tests
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"
ADMIN = {"email": "admin@learnyourwayconsultants.com", "password": "LYW-Admin-2026!"}


@pytest.fixture(scope="module")
def s():
    return requests.Session()


@pytest.fixture(scope="module")
def admin(s):
    a = requests.Session()
    r = a.post(f"{API}/auth/login", json=ADMIN)
    if r.status_code != 200:
        pytest.skip(f"admin login failed {r.status_code}")
    return a


@pytest.fixture(scope="module")
def qcourse(s):
    r = s.get(f"{API}/quranic-courses")
    assert r.status_code == 200
    data = r.json()
    data = data if isinstance(data, list) else data.get("courses", [])
    assert data
    return data[0]


@pytest.fixture(scope="module")
def lcourse(s):
    r = s.get(f"{API}/language-courses")
    assert r.status_code == 200
    data = r.json()
    data = data if isinstance(data, list) else data.get("courses", [])
    assert data
    return data[0]


def payload(cid, ctype, **kw):
    p = {"course_id": cid, "course_type": ctype, "name": "TEST_Student", "email": "delivered@resend.dev",
         "phone": "+92 300 1234567", "start_date": "2027-01-15", "origin_url": BASE_URL}
    p.update(kw)
    return p


class TestCheckoutValidation:
    @pytest.mark.parametrize("field,val", [("phone", "abc"), ("start_date", "01-03-2026"),
                                           ("course_type", "foo"), ("email", "bad"), ("name", "a")])
    def test_422(self, s, qcourse, field, val):
        r = s.post(f"{API}/registrations/checkout", json=payload(qcourse["id"], "quranic", **{field: val}))
        assert r.status_code == 422

    def test_unknown_course_404(self, s):
        r = s.post(f"{API}/registrations/checkout", json=payload("nope-xyz", "quranic"))
        assert r.status_code == 404

    def test_wrong_type_404(self, s, qcourse):
        r = s.post(f"{API}/registrations/checkout", json=payload(qcourse["id"], "language"))
        assert r.status_code == 404

    def test_bad_origin_400(self, s, qcourse):
        r = s.post(f"{API}/registrations/checkout", json=payload(qcourse["id"], "quranic", origin_url="javascript:x"))
        assert r.status_code in (400, 422)


class TestCheckoutFlow:
    def test_quranic_checkout_and_status_pending(self, s, admin, qcourse):
        r = s.post(f"{API}/registrations/checkout", json=payload(qcourse["id"], "quranic"))
        assert r.status_code == 201, r.text
        d = r.json()
        assert "checkout.stripe.com" in d["checkout_url"]
        sid = d["session_id"]
        st = s.get(f"{API}/payments/status/{sid}")
        assert st.status_code == 200
        sj = st.json()
        assert sj["payment_status"] in ("pending", "unpaid")
        assert sj["course_title"] == qcourse["title"]
        assert sj["start_date"] == "2027-01-15"
        rows = admin.get(f"{API}/admin/enrollments").json()
        row = next((x for x in rows if x.get("session_id") == sid), None)
        assert row and row["payment_status"] == "pending" and row["type"] == "registration"
        assert row["name"] == "TEST_Student" and row["phone"] == "+92 300 1234567"

    def test_language_checkout(self, s, lcourse):
        r = s.post(f"{API}/registrations/checkout", json=payload(lcourse["id"], "language"))
        assert r.status_code == 201, r.text
        assert "checkout.stripe.com" in r.json()["checkout_url"]

    def test_status_unknown_404(self, s):
        assert s.get(f"{API}/payments/status/cs_test_doesnotexist").status_code == 404


class TestAdminEnrollments:
    def test_anon_401(self):
        assert requests.get(f"{API}/admin/enrollments").status_code == 401

    def test_admin_list(self, admin):
        r = admin.get(f"{API}/admin/enrollments")
        assert r.status_code == 200
        rows = r.json()
        assert isinstance(rows, list)
        assert all(x["type"] == "registration" for x in rows)
        assert all("_id" not in x for x in rows)

    def test_non_admin_403(self):
        u = requests.Session()
        import uuid
        em = f"test_{uuid.uuid4().hex[:8]}@example.com"
        r = u.post(f"{API}/auth/register", json={"first_name": "TEST", "last_name": "User", "email": em,
                                                   "phone": "03001234567", "password": "TestPass123!"})
        if r.status_code not in (200, 201):
            pytest.skip(f"register failed {r.status_code} {r.text}")
        assert u.get(f"{API}/admin/enrollments").status_code == 403


class TestWebhook:
    def test_webhook_invalid_sig_400(self):
        r = requests.post(f"{API}/webhook/stripe", data=b"{}", headers={"Stripe-Signature": "bad"})
        assert r.status_code == 400


class TestRegressionFreeEnroll:
    # Free enroll still works & my-enrollments excludes paid registrations
    def test_free_enroll_and_my_enrollments_clean(self, qcourse):
        import uuid
        u = requests.Session()
        em = f"test_{uuid.uuid4().hex[:8]}@example.com"
        r = u.post(f"{API}/auth/register", json={"first_name": "TEST", "last_name": "U", "email": em,
                                                   "phone": "03001234567", "password": "TestPass123!"})
        assert r.status_code in (200, 201)
        r = u.post(f"{API}/quranic-courses/{qcourse['id']}/enroll", json={"name": "TEST U", "email": em})
        assert r.status_code == 201, r.text
        r = u.post(f"{API}/registrations/checkout", json=payload(qcourse["id"], "quranic", email=em))
        assert r.status_code == 201
        # second free enroll still allowed check -> 409 duplicate (registration must not block/count)
        r2 = u.post(f"{API}/quranic-courses/{qcourse['id']}/enroll", json={"name": "TEST U", "email": em})
        assert r2.status_code == 409
        mine = u.get(f"{API}/quranic-courses/my/enrollments").json()
        assert len(mine) == 1 and mine[0].get("type") != "registration"


def _stripe_amount(sid):
    # Retrieve Stripe session amount_total (cents) using backend secret key
    import stripe
    from dotenv import dotenv_values
    env = dotenv_values("/app/backend/.env")
    stripe.api_key = env.get("STRIPE_SECRET_KEY") or env.get("STRIPE_API_KEY")
    return stripe.checkout.Session.retrieve(sid).amount_total


class TestDbPrice:
    # Checkout amount must equal DB course price (no $49 default)
    def test_quranic_amount_equals_db_price(self, s, qcourse):
        r = s.post(f"{API}/registrations/checkout", json=payload(qcourse["id"], "quranic"))
        assert r.status_code == 201, r.text
        assert _stripe_amount(r.json()["session_id"]) == int(round(float(qcourse["price"]) * 100))

    @pytest.mark.parametrize("idx", [0, 8, 14])
    def test_language_amount_equals_db_price(self, s, idx):
        courses = s.get(f"{API}/language-courses").json()
        c = courses[idx]
        r = s.post(f"{API}/registrations/checkout", json=payload(c["id"], "language"))
        assert r.status_code == 201, r.text
        assert _stripe_amount(r.json()["session_id"]) == int(round(float(c["price"]) * 100))

    def test_price_zero_returns_400(self, s, qcourse):
        from pymongo import MongoClient
        from dotenv import dotenv_values
        env = dotenv_values("/app/backend/.env")
        coll = MongoClient(env["MONGO_URL"])[env["DB_NAME"]].quranic_courses
        orig = coll.find_one({"id": qcourse["id"]})["price"]
        try:
            coll.update_one({"id": qcourse["id"]}, {"$set": {"price": 0}})
            r = s.post(f"{API}/registrations/checkout", json=payload(qcourse["id"], "quranic"))
            assert r.status_code == 400, r.text
            assert "price" in r.json().get("detail", "").lower()
        finally:
            coll.update_one({"id": qcourse["id"]}, {"$set": {"price": orig}})
        assert coll.find_one({"id": qcourse["id"]})["price"] == orig
