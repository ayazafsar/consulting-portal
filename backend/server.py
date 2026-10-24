from dotenv import load_dotenv
from literature_seed import LITERATURE_COURSES_SEED, FACULTY_SEED, ENGLISH_DRAMA_SEED
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

import asyncio
import ipaddress
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urlparse

import bcrypt
import httpx
import jwt
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field

mongo_url = os.environ["MONGO_URL"]
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ["DB_NAME"]]

JWT_ALGORITHM = "HS256"
JWT_SECRET = os.environ["JWT_SECRET"]
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000")

EMAIL_BASE_URL = "https://integrations.emergentagent.com"
EMAIL_KEY = os.environ.get("EMERGENT_EMAIL_KEY")
EMAIL_FROM_NAME = os.environ.get("EMAIL_FROM_NAME", "LearnYourWay")
EMAIL_REPLY_TO = os.environ.get("EMAIL_REPLY_TO")

logger = logging.getLogger(__name__)

app = FastAPI(title="LearnYourWay API")
api_router = APIRouter(prefix="/api")


# ---------------- Auth helpers ----------------

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def create_access_token(user_id: str, email: str) -> str:
    payload = {"sub": user_id, "email": email, "type": "access",
               "exp": datetime.now(timezone.utc) + timedelta(minutes=15)}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_refresh_token(user_id: str) -> str:
    payload = {"sub": user_id, "type": "refresh",
               "exp": datetime.now(timezone.utc) + timedelta(days=7)}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def set_auth_cookies(response: Response, user_id: str, email: str):
    response.set_cookie("access_token", create_access_token(user_id, email),
                        httponly=True, secure=True, samesite="none", max_age=900, path="/")
    response.set_cookie("refresh_token", create_refresh_token(user_id),
                        httponly=True, secure=True, samesite="none", max_age=604800, path="/")


def public_user(user: dict) -> dict:
    user = dict(user)
    user.pop("_id", None)
    user.pop("password_hash", None)
    return user


async def get_current_user(request: Request) -> dict:
    token = request.cookies.get("access_token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")
    user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


# ---------------- Email (managed Resend proxy) ----------------

_SHORTENERS = ("bit.ly", "tinyurl.com", "t.co", "is.gd", "cutt.ly", "goo.gl", "rebrand.ly")
_CRED_ASK = ("reply with your password", "reply with the code", "send your password", "cvv",
             "send us your password", "enter your password below", "confirm your card number",
             "your full card number", "seed phrase", "recovery phrase", "verify your card",
             "social security number", "confirm your bank details")
_HOSTISH = re.compile(r"\b(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})", re.I)


def _host_ok(host: str) -> bool:
    if not host or "xn--" in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    return not any(host == s or host.endswith("." + s) for s in _SHORTENERS)


def _same_site(shown: str, real: str) -> bool:
    return shown == real or real.endswith("." + shown) or shown.endswith("." + real)


class _EmailScan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.urls, self.anchors = set(), [], []
        self._href, self._text = None, []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag.lower())
        self.urls += [v for k, v in attrs if k.lower() in ("href", "src") and v]
        if tag.lower() == "a":
            self._href = dict((k.lower(), v) for k, v in attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            self.anchors.append((self._href, "".join(self._text)))
            self._href, self._text = None, []


def _assert_safe_email(subject: str, html: str) -> None:
    scan = _EmailScan()
    scan.feed(html)
    if scan.tags & {"form", "input", "textarea", "select"}:
        raise ValueError("No forms or input fields in email (G2)")
    body = f"{subject}\n{html}".lower()
    for p in _CRED_ASK:
        if p in body:
            raise ValueError(f"Email asks the recipient for credentials: {p!r} (G2)")
    for url in scan.urls:
        low = url.strip().lower()
        if low.startswith(("mailto:", "tel:", "cid:", "#")):
            continue
        if not low.startswith("https://"):
            raise ValueError(f"Email links/assets must be absolute https: {url!r} (G3)")
        host = urlparse(low).hostname or ""
        if not _host_ok(host) or urlparse(low).username is not None:
            raise ValueError(f"Shortened, numeric-host or credential-bearing URL: {url!r} (G3)")
    for href, text in scan.anchors:
        real = urlparse(href.strip().lower()).hostname or ""
        if not real:
            continue
        for m in _HOSTISH.finditer(text):
            if not _same_site(m.group(1).lower(), real):
                raise ValueError(f"Anchor text {m.group(1)!r} != real link host {real!r} (G3)")


async def send_email(*, to: str, subject: str, html: str, reply_to: Optional[str] = None):
    _assert_safe_email(subject, html)
    payload = {"to": [to], "subject": subject, "html": html, "from_name": EMAIL_FROM_NAME}
    if reply_to or EMAIL_REPLY_TO:
        payload["contact_email"] = reply_to or EMAIL_REPLY_TO
    async with httpx.AsyncClient(timeout=30) as http:
        resp = await http.post(f"{EMAIL_BASE_URL}/api/v1/email/send",
                               headers={"X-Email-Key": EMAIL_KEY}, json=payload)
    resp.raise_for_status()
    return resp.json().get("id")


def lead_confirmation_html(lead: dict) -> str:
    name = escape(lead["name"])
    goal = escape(lead.get("goal") or "your next step")
    site = FRONTEND_URL
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#FAF9F5;padding:32px 0;"><tr><td align="center">'
        '<table role="presentation" width="560" cellpadding="0" cellspacing="0" '
        'style="background:#ffffff;border-radius:16px;overflow:hidden;font-family:Arial,Helvetica,sans-serif;">'
        '<tr><td style="background:#0A291E;padding:28px 32px;">'
        '<p style="margin:0;color:#D4AF37;font-size:12px;letter-spacing:3px;text-transform:uppercase;">'
        f'{escape(EMAIL_FROM_NAME)}</p>'
        f'<h1 style="margin:8px 0 0;color:#ffffff;font-size:22px;">We received your request, {name}</h1>'
        '</td></tr>'
        '<tr><td style="padding:28px 32px;color:#0F1A15;font-size:15px;line-height:1.6;">'
        '<p>Thank you for requesting a <strong>free strategy call</strong> with our consulting team.</p>'
        f'<p><strong>Your focus area:</strong> {goal}</p>'
        '<p><strong>What happens next:</strong> a consultant will personally reach out within 24 hours '
        'to schedule your call at a time that suits you.</p>'
        '<p style="margin:28px 0;">'
        f'<a href="{site}" style="background:#134E3A;color:#ffffff;text-decoration:none;'
        'padding:12px 24px;border-radius:999px;font-weight:bold;">Explore our services</a></p>'
        '<p style="font-size:12px;color:#52635A;">Sent by LearnYourWay. '
        'We never ask for your password or payment details by email.</p>'
        '</td></tr></table></td></tr></table>'
    )


async def _send_lead_email(lead: dict):
    try:
        await send_email(
            to=lead["email"],
            subject="Your free strategy call request is received",
            html=lead_confirmation_html(lead),
        )
        await db.leads.update_one({"id": lead["id"]}, {"$set": {"confirmation_email_sent": True}})
    except Exception as e:
        logger.error(f"Lead confirmation email failed for lead {lead.get('id')}: {e}")


# ---------------- Input models ----------------

PASSWORD_RE = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)(?=.*[^A-Za-z0-9]).{8,15}$")


class RegisterInput(BaseModel):
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    email: EmailStr
    phone: str
    password: str


class LoginInput(BaseModel):
    email: EmailStr
    password: str


class ForgotInput(BaseModel):
    email: EmailStr


class ResetInput(BaseModel):
    token: str
    password: str


class LeadCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    role: Optional[str] = Field(default=None, max_length=60)
    goal: str = Field(min_length=2, max_length=120)
    current_stage: Optional[str] = Field(default=None, max_length=60)
    timeline: Optional[str] = Field(default=None, max_length=60)
    country: Optional[str] = Field(default=None, max_length=60)
    preferred_time: Optional[str] = Field(default=None, max_length=60)
    area_of_interest: Optional[str] = Field(default=None, max_length=120)
    source: str = Field(default="unknown", max_length=120)


class NotifyInput(BaseModel):
    email: EmailStr
    topic: str = Field(min_length=1, max_length=120)


class AnalyticsEvent(BaseModel):
    event_type: str = Field(min_length=1, max_length=60)
    payload: dict = {}


# ---------------- Auth routes ----------------

@api_router.post("/auth/register", status_code=201)
async def register(data: RegisterInput, response: Response):
    email = data.email.lower()
    if not re.fullmatch(r"\d{11}", data.phone):
        raise HTTPException(status_code=400, detail="Phone number must be exactly 11 digits.")
    if not PASSWORD_RE.match(data.password):
        raise HTTPException(status_code=400,
                            detail="Password must be 8-15 characters with letters, numbers, and a special character.")
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    user = {
        "id": str(uuid.uuid4()),
        "first_name": data.first_name.strip(),
        "last_name": data.last_name.strip(),
        "name": f"{data.first_name.strip()} {data.last_name.strip()}",
        "email": email,
        "phone": data.phone,
        "password_hash": hash_password(data.password),
        "role": "user",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.users.insert_one(user)
    set_auth_cookies(response, user["id"], email)
    return public_user(user)


@api_router.post("/auth/login")
async def login(data: LoginInput, request: Request, response: Response):
    email = data.email.lower()
    ip = request.client.host if request.client else "unknown"
    identifier = f"{ip}:{email}"
    now_iso = datetime.now(timezone.utc).isoformat()
    attempts = await db.login_attempts.find_one({"identifier": identifier})
    if attempts and attempts.get("locked_until") and attempts["locked_until"] > now_iso:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again in 15 minutes.")
    user = await db.users.find_one({"email": email})
    if not user or not verify_password(data.password, user["password_hash"]):
        count = (attempts.get("count", 0) if attempts else 0) + 1
        update = {"count": count, "last_attempt": now_iso}
        if count >= 5:
            update["locked_until"] = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
            update["count"] = 0
        await db.login_attempts.update_one({"identifier": identifier}, {"$set": update}, upsert=True)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    await db.login_attempts.delete_one({"identifier": identifier})
    set_auth_cookies(response, user["id"], email)
    return public_user(user)


@api_router.post("/auth/logout")
async def logout(response: Response):
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("refresh_token", path="/")
    return {"status": "logged_out"}


@api_router.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    return user


@api_router.post("/auth/refresh")
async def refresh(request: Request, response: Response):
    token = request.cookies.get("refresh_token")
    if not token:
        raise HTTPException(status_code=401, detail="No refresh token")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    user = await db.users.find_one({"id": payload["sub"]})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    response.set_cookie("access_token", create_access_token(user["id"], user["email"]),
                        httponly=True, secure=True, samesite="none", max_age=900, path="/")
    return {"status": "refreshed"}


@api_router.post("/auth/forgot-password")
async def forgot_password(data: ForgotInput):
    email = data.email.lower()
    user = await db.users.find_one({"email": email})
    if user:
        token = secrets.token_urlsafe(32)
        await db.password_reset_tokens.insert_one({
            "token": token, "email": email, "used": False,
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        })
        logger.info(f"Password reset link for {email}: {FRONTEND_URL}/reset-password?token={token}")
    return {"status": "ok", "message": "If that email exists, a reset link has been sent."}


@api_router.post("/auth/reset-password")
async def reset_password(data: ResetInput):
    if not PASSWORD_RE.match(data.password):
        raise HTTPException(status_code=400,
                            detail="Password must be 8-15 characters with letters, numbers, and a special character.")
    rec = await db.password_reset_tokens.find_one({"token": data.token, "used": False})
    if not rec or rec["expires_at"] < datetime.now(timezone.utc).isoformat():
        raise HTTPException(status_code=400, detail="Reset link is invalid or expired.")
    await db.users.update_one({"email": rec["email"]},
                              {"$set": {"password_hash": hash_password(data.password)}})
    await db.password_reset_tokens.update_one({"token": data.token}, {"$set": {"used": True}})
    return {"status": "ok", "message": "Password updated. You can now log in."}


# ---------------- Leads / CRM ----------------

@api_router.post("/leads", status_code=201)
async def create_lead(data: LeadCreate, request: Request):
    lead = data.model_dump()
    lead["email"] = lead["email"].lower()
    lead.update({
        "id": str(uuid.uuid4()),
        "status": "new",
        "confirmation_email_sent": False,
        "ip": request.client.host if request.client else None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    await db.leads.insert_one(lead)
    if EMAIL_KEY:
        asyncio.create_task(_send_lead_email(lead))
    return {"id": lead["id"], "status": "received",
            "message": "Thank you. A consultant will reach out within 24 hours."}


@api_router.get("/leads")
async def list_leads(admin: dict = Depends(require_admin)):
    return await db.leads.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)


LEAD_STATUSES = {"new", "contacted", "call_scheduled", "converted", "not_a_fit"}


class LeadUpdate(BaseModel):
    status: Optional[str] = Field(default=None, max_length=30)
    notes: Optional[str] = Field(default=None, max_length=2000)


@api_router.patch("/leads/{lead_id}")
async def update_lead(lead_id: str, data: LeadUpdate, admin: dict = Depends(require_admin)):
    update = {k: v for k, v in data.model_dump().items() if v is not None}
    if not update:
        raise HTTPException(status_code=400, detail="Nothing to update")
    if "status" in update and update["status"] not in LEAD_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")
    update["updated_at"] = datetime.now(timezone.utc).isoformat()
    update["updated_by"] = admin["email"]
    result = await db.leads.update_one({"id": lead_id}, {"$set": update})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Lead not found")
    return await db.leads.find_one({"id": lead_id}, {"_id": 0})


@api_router.post("/notify", status_code=201)
async def notify_me(data: NotifyInput):
    await db.notify_list.update_one(
        {"email": data.email.lower(), "topic": data.topic},
        {"$set": {"email": data.email.lower(), "topic": data.topic,
                  "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"status": "subscribed"}


# ---------------- CMS content (public read) ----------------

@api_router.get("/content/site")
async def get_site_content():
    doc = await db.site_content.find_one({"id": "site"}, {"_id": 0})
    return doc or {}


_CONTENT_COLLECTIONS = {
    "services": "services",
    "testimonials": "testimonials",
    "faqs": "faqs",
    "case-studies": "case_studies",
    "tutors": "tutors",
    "courses": "quranic_courses",
    "faculty": "faculty",
}


@api_router.get("/content/{name}")
async def get_content(name: str):
    if name not in _CONTENT_COLLECTIONS:
        raise HTTPException(status_code=404, detail="Unknown content type")
    return await db[_CONTENT_COLLECTIONS[name]].find({}, {"_id": 0}).sort("order", 1).to_list(200)


# ---------------- CMS content (admin write) ----------------

class ServiceInput(BaseModel):
    slug: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=120)
    outcome: str = Field(min_length=1, max_length=120)
    icon: str = Field(default="Compass", max_length=40)
    path: str = Field(default="/", max_length=120)
    description: str = Field(min_length=1, max_length=600)
    order: int = 0


class TestimonialInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(default="", max_length=160)
    quote: str = Field(min_length=1, max_length=800)
    order: int = 0


class FaqInput(BaseModel):
    question: str = Field(min_length=1, max_length=240)
    answer: str = Field(min_length=1, max_length=1500)
    order: int = 0


class CaseStudyInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(default="", max_length=120)
    before: str = Field(min_length=1, max_length=500)
    after: str = Field(min_length=1, max_length=500)
    outcome: str = Field(default="", max_length=120)
    quote: str = Field(default="", max_length=500)
    order: int = 0


class SiteContentInput(BaseModel):
    mission: str = Field(default="", max_length=800)
    contact: dict = {}
    socials: dict = {}
    metrics: list = []


class TutorInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    subject: str = Field(min_length=1, max_length=160)
    bio: str = Field(default="", max_length=500)
    tags: list = []
    rate: float = Field(default=0, ge=0)
    rating: float = Field(default=5.0, ge=0, le=5)
    sessions_held: int = Field(default=0, ge=0)
    order: int = 0


class FacultyInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qualification: str = Field(default="", max_length=160)
    institution: str = Field(default="", max_length=200)
    courses: list = []
    bio: str = Field(default="", max_length=600)
    order: int = 0


class CourseInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    level: str = Field(default="Beginner", max_length=40)
    category: str = Field(default="Tajweed", max_length=40)
    instructor: str = Field(default="", max_length=120)
    duration: str = Field(default="", max_length=60)
    lessons: int = Field(default=0, ge=0)
    price: float = Field(default=0, ge=0)
    description: str = Field(min_length=1, max_length=1000)
    outcomes: list = []
    curriculum: list = []
    order: int = 0


_CONTENT_WRITE = {
    "services": ("services", ServiceInput),
    "testimonials": ("testimonials", TestimonialInput),
    "faqs": ("faqs", FaqInput),
    "case-studies": ("case_studies", CaseStudyInput),
    "tutors": ("tutors", TutorInput),
    "courses": ("quranic_courses", CourseInput),
    "faculty": ("faculty", FacultyInput),
}


@api_router.post("/content/{name}", status_code=201)
async def create_content(name: str, data: dict, admin: dict = Depends(require_admin)):
    if name not in _CONTENT_WRITE:
        raise HTTPException(status_code=404, detail="Unknown content type")
    coll, model = _CONTENT_WRITE[name]
    try:
        doc = model(**data).model_dump()
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Invalid content: {e}")
    doc["id"] = str(uuid.uuid4())
    await db[coll].insert_one(doc)
    doc.pop("_id", None)
    return doc


@api_router.put("/content/site")
async def update_site_content(data: SiteContentInput, admin: dict = Depends(require_admin)):
    doc = data.model_dump()
    doc.update({
        "id": "site",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": admin["email"],
    })
    await db.site_content.update_one({"id": "site"}, {"$set": doc}, upsert=True)
    return doc


@api_router.put("/content/{name}/{doc_id}")
async def update_content(name: str, doc_id: str, data: dict, admin: dict = Depends(require_admin)):
    if name not in _CONTENT_WRITE:
        raise HTTPException(status_code=404, detail="Unknown content type")
    coll, model = _CONTENT_WRITE[name]
    existing = await db[coll].find_one({"id": doc_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Document not found")
    merged = {**existing, **data, "id": doc_id}
    try:
        doc = model(**merged).model_dump()
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Invalid content: {e}")
    doc.update({
        "id": doc_id,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": admin["email"],
    })
    await db[coll].update_one({"id": doc_id}, {"$set": doc})
    return doc


@api_router.delete("/content/{name}/{doc_id}")
async def delete_content(name: str, doc_id: str, admin: dict = Depends(require_admin)):
    if name not in _CONTENT_WRITE:
        raise HTTPException(status_code=404, detail="Unknown content type")
    coll, _ = _CONTENT_WRITE[name]
    result = await db[coll].delete_one({"id": doc_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"status": "deleted"}


@api_router.get("/categories")
async def get_categories():
    return await db.categories.find({}, {"_id": 0}).sort("order", 1).to_list(100)


# ---------------- Analytics ----------------

@api_router.post("/analytics/events", status_code=201)
async def track_event(event: AnalyticsEvent, request: Request):
    await db.analytics_events.insert_one({
        "id": str(uuid.uuid4()),
        "event_type": event.event_type,
        "payload": event.payload,
        "ip": request.client.host if request.client else None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"status": "tracked"}


# ---------------- Online Tutoring & Quranic Studies ----------------

SLOT_HOURS = [9, 10, 11, 12, 14, 15, 16, 17]

TUTORS_SEED = [
    {"name": "Dr Ayaz Afsar", "subject": "Comparative Study of the Bible and the Qur'an", "order": 1,
     "bio": "Specialist in comparative religious texts with extensive research experience in Biblical and Quranic scholarship.",
     "tags": ["Comparative Religion", "Biblical Studies", "Quranic Studies"], "rate": 30, "rating": 4.9, "sessions_held": 180},
    {"name": "Dr Umaima Kamran", "subject": "English Language and Linguistics", "order": 2,
     "bio": "PhD in Linguistics with a focus on applied language teaching and academic writing for international students.",
     "tags": ["Linguistics", "Academic Writing", "Language Teaching"], "rate": 25, "rating": 4.8, "sessions_held": 240},
    {"name": "Dr Shaheen-uz-Zaman", "subject": "IELTS and TOEFL", "order": 3,
     "bio": "Certified IELTS and TOEFL trainer with a proven track record of helping students achieve their target band scores.",
     "tags": ["IELTS", "TOEFL", "Test Preparation"], "rate": 22, "rating": 4.9, "sessions_held": 350},
    {"name": "Dr Faseeha Ayaz", "subject": "Interview Prep", "order": 4,
     "bio": "Expert in academic and professional interview coaching, helping students succeed in competitive university and scholarship interviews.",
     "tags": ["Interview Coaching", "Scholarship Prep", "Communication"], "rate": 28, "rating": 5.0, "sessions_held": 195},
    {"name": "Dr Awais Wassi", "subject": "English Language and Literature", "order": 5,
     "bio": "PhD in English Literature with expertise in literary analysis, critical writing, and language development at university level.",
     "tags": ["Literature", "Critical Writing", "English Language"], "rate": 25, "rating": 4.8, "sessions_held": 210},
    {"name": "Fatima Khan", "subject": "IT and AI Training", "order": 6,
     "bio": "Technology educator specializing in foundational IT skills and practical AI literacy for students and professionals.",
     "tags": ["IT", "Artificial Intelligence", "Digital Skills"], "rate": 30, "rating": 4.9, "sessions_held": 160},
    {"name": "Adeeba Waqar", "subject": "Communication Skills", "order": 7,
     "bio": "Communication skills trainer focused on professional presentation, public speaking, and interpersonal effectiveness.",
     "tags": ["Public Speaking", "Presentation Skills", "Interpersonal Skills"], "rate": 20, "rating": 4.8, "sessions_held": 190},
]

COURSES_SEED = [
    {"title": "Foundations of Tajweed", "level": "Beginner", "category": "Tajweed", "order": 1,
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "8 weeks", "lessons": 16, "price": 0,
     "description": "Master the rules of proper Quranic recitation from the ground up — articulation points, letter characteristics, and the core rules of noon sakinah — in small live cohorts.",
     "outcomes": ["Articulate every letter from its correct point of origin",
                  "Apply the rules of noon sakinah and tanween in recitation",
                  "Recite short surahs with confident, rule-based tajweed"],
     "curriculum": ["Makharij: points of articulation", "Sifaat: letter characteristics",
                    "Noon Sakinah & Tanween rules", "Rules of Meem Sakinah",
                    "Madd: elongation rules", "Recitation practicum & feedback"]},
    {"title": "Tafsir of the Last Ten Surahs", "level": "Intermediate", "category": "Tafsir", "order": 2,
     "instructor": "Dr Ayaz Afsar", "duration": "6 weeks", "lessons": 12, "price": 39,
     "description": "Understand the meanings, context, and life lessons of the most frequently recited surahs, drawing on classical and contemporary scholarship.",
     "outcomes": ["Explain the theme and context of each of the last ten surahs",
                  "Connect classical tafsir to daily life decisions",
                  "Recite with understanding, not just sound"],
     "curriculum": ["Methodology of tafsir", "Al-Fatiha: the opening", "Al-Ikhlas to An-Nas",
                    "Revelation context (asbab an-nuzul)", "Themes of the short surahs", "Reflection & application seminar"]},
    {"title": "Quranic Arabic for Beginners", "level": "Beginner", "category": "Arabic", "order": 3,
     "instructor": "Dr Umaima Kamran", "duration": "10 weeks", "lessons": 20, "price": 59,
     "description": "Learn to read and understand Quranic Arabic without any prior background — script, vocabulary, and grammar patterns drawn directly from the Quran.",
     "outcomes": ["Read Quranic script fluently without transliteration",
                  "Recognize the 300 most frequent Quranic words",
                  "Parse basic sentence structures in short surahs"],
     "curriculum": ["The Arabic alphabet & script", "Reading with vowels (harakat)",
                    "High-frequency Quranic vocabulary", "Nominal sentences",
                    "Verbal sentences & past tense", "Guided reading of short surahs"]},
    {"title": "Quranic Narrative Discourse", "level": "Intermediate", "category": "Tafsir", "order": 4,
     "instructor": "Dr Ayaz Afsar", "duration": "8 weeks", "lessons": 16, "price": 49,
     "description": "Examine how the Quran constructs its narratives — the stories of the prophets, repetition as emphasis, and the structural logic of Quranic storytelling.",
     "outcomes": ["Identify narrative patterns and rhetorical structures across Quranic stories",
                  "Analyse how repetition serves thematic and moral purposes",
                  "Read Quranic narratives with greater depth and appreciation"],
     "curriculum": ["What is Quranic narrative?", "The stories of the prophets", "Repetition and variation",
                    "Dialogue and character in Quranic narratives", "Structural analysis of key passages", "Seminar: close reading"]},
    {"title": "Quranic Stylistics", "level": "Advanced", "category": "Tafsir", "order": 5,
     "instructor": "Dr Umaima Kamran", "duration": "10 weeks", "lessons": 20, "price": 79,
     "description": "A literary and linguistic exploration of the Quran's rhetorical features — its imagery, rhythm, sound patterns, and devices of persuasion — for students with a foundation in Arabic.",
     "outcomes": ["Identify and explain key rhetorical devices in Quranic Arabic",
                  "Analyse the Quran's use of imagery, metaphor, and sound",
                  "Situate Quranic style within the broader literary tradition of Arabic"],
     "curriculum": ["Introduction to stylistics and the Quran", "Sound and rhythm in Quranic Arabic",
                    "Imagery and metaphor", "Rhetorical devices: iltifat, repetition, parallelism",
                    "Case studies from selected surahs", "Final analysis project"]},
    {"title": "Comparative Study of the Bible and the Quran", "level": "Intermediate", "category": "Tafsir", "order": 6,
     "instructor": "Dr Ayaz Afsar", "duration": "12 weeks", "lessons": 24, "price": 89,
     "description": "A scholarly comparison of shared narratives, theological themes, and literary traditions in the Bible and the Quran — approached with academic rigour and mutual respect.",
     "outcomes": ["Compare key narratives common to both texts with textual evidence",
                  "Understand theological similarities and differences across traditions",
                  "Apply comparative methodology to religious texts responsibly"],
     "curriculum": ["Foundations of comparative religious textual study", "Creation narratives",
                    "Prophetic figures: Ibrahim, Musa, Isa", "Ethical teachings and law",
                    "Eschatology and the afterlife", "Contemporary relevance and interfaith dialogue"]},
    {"title": "Quran in its Historical Context", "level": "Intermediate", "category": "Tafsir", "order": 7,
     "instructor": "Dr Ayaz Afsar", "duration": "8 weeks", "lessons": 16, "price": 59,
     "description": "Understand the Quran through the lens of 7th-century Arabia — its social, political, and religious environment — and trace how the revelation addressed its original audience.",
     "outcomes": ["Explain the historical and social context of key revelations",
                  "Apply knowledge of asbab al-nuzul to Quranic passages",
                  "Situate the Quran within the religious landscape of late antiquity"],
     "curriculum": ["Pre-Islamic Arabia: religion and society", "The life of the Prophet and the revelation",
                    "Meccan and Medinan surahs: themes and context", "Asbab al-nuzul: occasions of revelation",
                    "The Quran and contemporaneous religious traditions", "Historical interpretation seminar"]},
]


def booking_confirmation_html(session: dict) -> str:
    name = escape(session["name"])
    tutor = escape(session["tutor_name"])
    try:
        when = datetime.strptime(f"{session['date']} {session['time']}", "%Y-%m-%d %H:%M").strftime("%A, %B %d, %Y at %H:%M")
    except Exception:
        when = f"{session['date']} {session['time']}"
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#FAF9F5;padding:32px 0;"><tr><td align="center">'
        '<table role="presentation" width="560" cellpadding="0" cellspacing="0" '
        'style="background:#ffffff;border-radius:16px;overflow:hidden;font-family:Arial,Helvetica,sans-serif;">'
        '<tr><td style="background:#0A291E;padding:28px 32px;">'
        f'<p style="margin:0;color:#D4AF37;font-size:12px;letter-spacing:3px;text-transform:uppercase;">{escape(EMAIL_FROM_NAME)}</p>'
        f'<h1 style="margin:8px 0 0;color:#ffffff;font-size:22px;">Your session is booked, {name}</h1>'
        '</td></tr>'
        '<tr><td style="padding:28px 32px;color:#0F1A15;font-size:15px;line-height:1.6;">'
        f'<p><strong>Tutor:</strong> {tutor}</p>'
        f'<p><strong>When:</strong> {escape(when)} (GMT)</p>'
        + (f'<p><strong>Topic:</strong> {escape(session["topic"])}</p>' if session.get("topic") else "")
        + '<p>Your secure meeting link will be emailed to you before the session begins. '
        'You can view or cancel this session anytime under My Sessions on the Online Tutoring page.</p>'
        f'<p style="margin:28px 0;"><a href="{FRONTEND_URL}/services/online-tutoring" '
        'style="background:#134E3A;color:#ffffff;text-decoration:none;padding:12px 24px;border-radius:999px;font-weight:bold;">View my sessions</a></p>'
        '<p style="font-size:12px;color:#52635A;">Sent by LearnYourWay. '
        'We never ask for your password or payment details by email.</p>'
        '</td></tr></table></td></tr></table>'
    )


def enrollment_confirmation_html(course: dict, name: str) -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#FAF9F5;padding:32px 0;"><tr><td align="center">'
        '<table role="presentation" width="560" cellpadding="0" cellspacing="0" '
        'style="background:#ffffff;border-radius:16px;overflow:hidden;font-family:Arial,Helvetica,sans-serif;">'
        '<tr><td style="background:#0A291E;padding:28px 32px;">'
        f'<p style="margin:0;color:#D4AF37;font-size:12px;letter-spacing:3px;text-transform:uppercase;">{escape(EMAIL_FROM_NAME)}</p>'
        f'<h1 style="margin:8px 0 0;color:#ffffff;font-size:22px;">You are enrolled, {escape(name)}</h1>'
        '</td></tr>'
        '<tr><td style="padding:28px 32px;color:#0F1A15;font-size:15px;line-height:1.6;">'
        f'<p><strong>Course:</strong> {escape(course["title"])}</p>'
        f'<p><strong>Instructor:</strong> {escape(course["instructor"])} · <strong>Duration:</strong> {escape(course["duration"])}</p>'
        '<p>Your instructor will reach out with your orientation details and first session schedule. '
        'Course materials and schedules will appear on the course page as they are released.</p>'
        f'<p style="margin:28px 0;"><a href="{FRONTEND_URL}/quranic-studies" '
        'style="background:#134E3A;color:#ffffff;text-decoration:none;padding:12px 24px;border-radius:999px;font-weight:bold;">Browse more courses</a></p>'
        '<p style="font-size:12px;color:#52635A;">Sent by LearnYourWay. '
        'We never ask for your password or payment details by email.</p>'
        '</td></tr></table></td></tr></table>'
    )


async def _send_booking_email(session: dict):
    try:
        await send_email(to=session["email"],
                         subject=f"Session booked with {session['tutor_name']}",
                         html=booking_confirmation_html(session))
        await db.tutoring_sessions.update_one({"id": session["id"]}, {"$set": {"confirmation_email_sent": True}})
    except Exception as e:
        logger.error(f"Booking email failed for session {session.get('id')}: {e}")


async def _send_enrollment_email(course: dict, name: str, email: str, enrollment_id: str):
    try:
        await send_email(to=email, subject=f"You're enrolled in {course['title']}",
                         html=enrollment_confirmation_html(course, name))
        await db.enrollments.update_one({"id": enrollment_id}, {"$set": {"confirmation_email_sent": True}})
    except Exception as e:
        logger.error(f"Enrollment email failed for {enrollment_id}: {e}")


async def _optional_user(request: Request):
    token = request.cookies.get("access_token")
    if not token:
        return None
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError:
        return None
    return await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})


def _session_past(session: dict) -> bool:
    try:
        return f"{session['date']}T{session['time']}:00" < datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    except Exception:
        return False


class BookingInput(BaseModel):
    tutor_id: str
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str = Field(pattern=r"^\d{2}:\d{2}$")
    topic: Optional[str] = Field(default=None, max_length=200)
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    notes: Optional[str] = Field(default=None, max_length=500)


class RatingInput(BaseModel):
    rating: int = Field(ge=1, le=5)
    feedback: Optional[str] = Field(default=None, max_length=600)


class EnrollInput(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr


@api_router.get("/tutors")
async def list_tutors():
    return await db.tutors.find({}, {"_id": 0}).sort("order", 1).to_list(50)


@api_router.get("/tutors/{tutor_id}/availability")
async def tutor_availability(tutor_id: str, date: str):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise HTTPException(status_code=400, detail="Invalid date")
    tutor = await db.tutors.find_one({"id": tutor_id})
    if not tutor:
        raise HTTPException(status_code=404, detail="Tutor not found")
    booked = await db.tutoring_sessions.find(
        {"tutor_id": tutor_id, "date": date, "status": {"$ne": "cancelled"}},
        {"_id": 0, "time": 1},
    ).to_list(50)
    booked_times = {b["time"] for b in booked}
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    slots = []
    for h in SLOT_HOURS:
        t = f"{h:02d}:00"
        available = t not in booked_times
        if date < today or (date == today and h <= now.hour):
            available = False
        slots.append({"time": t, "available": available})
    return {"date": date, "slots": slots}


@api_router.post("/tutoring/book", status_code=201)
async def book_session(data: BookingInput, request: Request):
    tutor = await db.tutors.find_one({"id": data.tutor_id})
    if not tutor:
        raise HTTPException(status_code=404, detail="Tutor not found")
    hour = int(data.time.split(":")[0])
    if hour not in SLOT_HOURS:
        raise HTTPException(status_code=400, detail="Invalid time slot")
    today = datetime.now(timezone.utc)
    if data.date < today.strftime("%Y-%m-%d") or (
        data.date == today.strftime("%Y-%m-%d") and hour <= today.hour
    ):
        raise HTTPException(status_code=400, detail="That slot is in the past")
    clash = await db.tutoring_sessions.find_one(
        {"tutor_id": data.tutor_id, "date": data.date, "time": data.time, "status": {"$ne": "cancelled"}}
    )
    if clash:
        raise HTTPException(status_code=409, detail="That slot was just taken — please pick another")
    user = await _optional_user(request)
    session = {
        "id": str(uuid.uuid4()),
        "tutor_id": tutor["id"],
        "tutor_name": tutor["name"],
        "tutor_subject": tutor["subject"],
        "date": data.date,
        "time": data.time,
        "topic": data.topic,
        "notes": data.notes,
        "name": data.name.strip(),
        "email": data.email.lower(),
        "user_id": user["id"] if user else None,
        "rate": tutor.get("rate"),
        "status": "upcoming",
        "confirmation_email_sent": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.tutoring_sessions.insert_one(session)
    if EMAIL_KEY:
        asyncio.create_task(_send_booking_email(session))
    session.pop("_id", None)
    return session


@api_router.get("/tutoring/my-sessions")
async def my_sessions(user: dict = Depends(get_current_user)):
    sessions = await db.tutoring_sessions.find(
        {"email": user["email"]}, {"_id": 0}
    ).sort([("date", -1), ("time", -1)]).to_list(200)
    for s in sessions:
        s["past"] = _session_past(s)
        if s["past"] and s["status"] == "upcoming":
            s["status"] = "completed"
    return sessions


@api_router.post("/tutoring/sessions/{session_id}/cancel")
async def cancel_session(session_id: str, user: dict = Depends(get_current_user)):
    session = await db.tutoring_sessions.find_one({"id": session_id})
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if session["email"] != user["email"]:
        raise HTTPException(status_code=403, detail="Not your session")
    if session["status"] == "cancelled":
        return {"status": "cancelled"}
    if _session_past(session):
        raise HTTPException(status_code=400, detail="Past sessions can't be cancelled")
    await db.tutoring_sessions.update_one(
        {"id": session_id},
        {"$set": {"status": "cancelled", "cancelled_at": datetime.now(timezone.utc).isoformat()}},
    )
    return {"status": "cancelled"}


@api_router.post("/tutoring/sessions/{session_id}/rate")
async def rate_session(session_id: str, data: RatingInput, user: dict = Depends(get_current_user)):
    session = await db.tutoring_sessions.find_one({"id": session_id})
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if session["email"] != user["email"]:
        raise HTTPException(status_code=403, detail="Not your session")
    if not _session_past(session):
        raise HTTPException(status_code=400, detail="You can rate the session after it takes place")
    await db.tutoring_sessions.update_one(
        {"id": session_id},
        {"$set": {"rating": data.rating, "feedback": data.feedback,
                  "rated_at": datetime.now(timezone.utc).isoformat()}},
    )
    return {"status": "rated"}


@api_router.get("/quranic-courses")
async def list_courses():
    return await db.quranic_courses.find({}, {"_id": 0}).sort("order", 1).to_list(50)


@api_router.get("/quranic-courses/{course_id}")
async def get_course(course_id: str):
    course = await db.quranic_courses.find_one({"id": course_id}, {"_id": 0})
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    return course


@api_router.post("/quranic-courses/{course_id}/enroll", status_code=201)
async def enroll_course(course_id: str, data: EnrollInput, request: Request):
    course = await db.quranic_courses.find_one({"id": course_id})
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    email = data.email.lower()
    existing = await db.enrollments.find_one({"course_id": course_id, "email": email, "type": {"$ne": "registration"}})
    if existing:
        raise HTTPException(status_code=409, detail="You're already enrolled in this course")
    user = await _optional_user(request)
    enrollment = {
        "id": str(uuid.uuid4()),
        "course_id": course_id,
        "course_title": course["title"],
        "name": data.name.strip(),
        "email": email,
        "user_id": user["id"] if user else None,
        "status": "active",
        "confirmation_email_sent": False,
        "enrolled_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.enrollments.insert_one(enrollment)
    if EMAIL_KEY:
        asyncio.create_task(_send_enrollment_email(course, enrollment["name"], email, enrollment["id"]))
    enrollment.pop("_id", None)
    return enrollment


@api_router.get("/quranic-courses/my/enrollments")
async def my_enrollments(user: dict = Depends(get_current_user)):
    return await db.enrollments.find({"email": user["email"], "type": {"$ne": "registration"}}, {"_id": 0}).sort("enrolled_at", -1).to_list(100)


# ---------------- Language Courses (IELTS / TOEFL / English Language) ----------------

LANGUAGE_COURSES_SEED = [
    # ── IELTS ──
    {"title": "IELTS Reading", "program": "ielts", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 1,
     "description": "Master skimming, scanning, and inference skills required for IELTS Academic Reading Band 7+, with intensive practice on all question types.",
     "outcomes": ["Identify main ideas and locate specific information rapidly using skimming and scanning",
                  "Answer True/False/Not Given and Yes/No/Not Given questions with precision",
                  "Complete matching, sentence completion, and summary tasks within time limits"],
     "curriculum": ["Academic text structures and reading strategies", "Skimming and scanning for speed",
                    "True/False/Not Given question types", "Matching headings and features",
                    "Sentence and summary completion", "Vocabulary in context and inference",
                    "Timed full-practice tests", "Error analysis and targeted review"]},
    {"title": "IELTS Writing", "program": "ielts", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 2,
     "description": "Develop Task 1 and Task 2 writing skills with targeted practice on the four marking criteria: Task Response, Coherence, Lexical Resource, and Grammar.",
     "outcomes": ["Write accurate and well-organised Task 1 reports and diagram descriptions",
                  "Construct a Band 7 argument-led Task 2 essay with clear coherence and cohesion",
                  "Apply a range of grammatical structures and precise academic vocabulary"],
     "curriculum": ["Task 1: describing graphs, charts, and processes", "Task 2: opinion, discussion, and problem-solution essays",
                    "Coherence and cohesion: linking and paragraph flow", "Lexical resource: collocations and paraphrase",
                    "Grammatical range and accuracy", "Timed writing under exam conditions",
                    "Peer feedback and model answer analysis", "Final timed practice and marking feedback"]},
    {"title": "IELTS Listening", "program": "ielts", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 3,
     "description": "Develop academic listening skills required for IELTS Sections 1–4, with focus on paraphrase recognition, note-taking, and predicting answers.",
     "outcomes": ["Identify and record key information across social and academic listening tasks",
                  "Recognise paraphrased information and anticipate answers from context",
                  "Complete all IELTS Listening question types accurately and within time"],
     "curriculum": ["Sections 1–2: social and practical listening", "Sections 3–4: academic and lecture listening",
                    "Note completion and form filling", "Multiple choice and map/diagram labelling",
                    "Paraphrase recognition strategies", "Predicting and pre-reading questions",
                    "Full timed practice tests", "Error analysis and score improvement strategies"]},
    {"title": "IELTS Speaking", "program": "ielts", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 4,
     "description": "Build the fluency, coherence, and grammatical range needed for IELTS Speaking Band 7+, with structured practice across all three parts of the speaking test.",
     "outcomes": ["Extend answers naturally in Part 1 using exemplification and contrast",
                  "Speak for two full minutes on any Part 2 cue card topic with organisation and fluency",
                  "Sustain a well-developed abstract discussion in Part 3"],
     "curriculum": ["Part 1: personal questions and extending answers", "Part 2: cue card preparation and delivery",
                    "Part 3: developing abstract ideas and arguments", "Fluency techniques and self-correction",
                    "Lexical resource: idioms and less common vocabulary", "Intonation and stress for natural delivery",
                    "Mock speaking tests with structured feedback", "Recording, self-evaluation, and improvement plan"]},
    {"title": "IELTS Grammar", "program": "ielts", "category": "Linguistics", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "3 weeks", "lessons": 6, "price": 0, "order": 5,
     "description": "Consolidate the grammatical range and accuracy required for Band 7 across Writing and Speaking, targeting the structures IELTS examiners reward.",
     "outcomes": ["Deploy complex sentence structures including conditionals, relative clauses, and passive voice accurately",
                  "Eliminate the most frequent IELTS grammar errors in writing and speech",
                  "Vary grammatical structures to demonstrate the range required for Band 7+"],
     "curriculum": ["Complex and compound sentences for academic writing", "Conditional structures and hypothetical language",
                    "Passive voice in formal academic contexts", "Noun phrases, relative clauses, and nominalization",
                    "Tense accuracy and verb forms", "Targeted error correction and grammar drills"]},
    {"title": "IELTS Pronunciation", "program": "ielts", "category": "Linguistics", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "3 weeks", "lessons": 6, "price": 0, "order": 6,
     "description": "Develop clear, intelligible pronunciation that directly improves IELTS Speaking scores, with focus on word stress, connected speech, and intonation.",
     "outcomes": ["Apply word stress rules in academic and test vocabulary",
                  "Use connected speech features — linking, elision, and weak forms — naturally",
                  "Vary intonation and sentence stress to signal meaning"],
     "curriculum": ["Word stress and syllable patterns", "Sentence stress and focus words",
                    "Connected speech: linking and elision", "Intonation for questions, lists, and contrast",
                    "Sounds in academic vocabulary", "Recording, self-evaluation, and improvement plan"]},
    # ── TOEFL ──
    {"title": "TOEFL Reading", "program": "toefl", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 7,
     "description": "Prepare for TOEFL iBT Reading with strategies for understanding academic passages, answering inference questions, and building speed under timed conditions.",
     "outcomes": ["Identify the main idea, purpose, and rhetorical function of academic passages",
                  "Answer inference, vocabulary-in-context, and reference questions with accuracy",
                  "Complete TOEFL Reading tasks within strict time limits"],
     "curriculum": ["TOEFL Reading question types and format", "Main idea and purpose questions",
                    "Vocabulary in context and reference", "Inference and rhetorical function",
                    "Insert-a-sentence and summary questions", "Reading speed and time management",
                    "Timed practice tests", "Score analysis and targeted review"]},
    {"title": "TOEFL Writing", "program": "toefl", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 8,
     "description": "Master both TOEFL Writing tasks — Integrated and Independent — with practice on synthesising lecture and reading material and constructing evidence-based arguments.",
     "outcomes": ["Write a coherent Integrated task that accurately synthesises lecture and reading content",
                  "Develop a well-supported Independent essay with clear position and logical structure",
                  "Demonstrate grammatical range and academic vocabulary across both tasks"],
     "curriculum": ["Integrated task: reading, lecture, and synthesis", "Independent task: opinion essays and support structures",
                    "Academic vocabulary and precise language", "Coherence, cohesion, and paragraph development",
                    "Avoiding paraphrase and note-taking in Integrated tasks", "Grammatical accuracy under timed conditions",
                    "Timed practice essays with scoring feedback", "Model responses and comparative analysis"]},
    {"title": "TOEFL Listening", "program": "toefl", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 9,
     "description": "Build academic listening skills for TOEFL iBT, with practice on university lectures, campus conversations, and the test's specific question types.",
     "outcomes": ["Identify the main idea, purpose, and key details in lectures and campus conversations",
                  "Answer attitude, function, and inference questions accurately",
                  "Take effective notes during extended listening passages"],
     "curriculum": ["TOEFL Listening format: conversations and lectures", "Main idea and gist questions",
                    "Detail and purpose questions", "Attitude and function questions",
                    "Inference and connecting information", "Note-taking strategies for extended lectures",
                    "Timed practice tests", "Error review and focused improvement"]},
    {"title": "TOEFL Speaking", "program": "toefl", "category": "Language", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 10,
     "description": "Develop the fluency, organisation, and academic language needed for TOEFL Speaking, with focused practice across all four tasks including Integrated responses.",
     "outcomes": ["Deliver a clear, well-organised Independent Speaking response within the time limit",
                  "Synthesise reading and listening material effectively in Integrated tasks",
                  "Use academic vocabulary and transitional language naturally under time pressure"],
     "curriculum": ["Task 1: Independent speaking — opinion and preference",
                    "Tasks 2 and 3: Campus and academic Integrated responses",
                    "Tasks 4 and 5: Lecture and problem-solution responses",
                    "Note-taking for Integrated speaking", "Transitional language and academic phrases",
                    "Fluency and pace under timed conditions", "Mock speaking tests with evaluator feedback",
                    "Response templates and delivery practice"]},
    {"title": "TOEFL Grammar", "program": "toefl", "category": "Linguistics", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "3 weeks", "lessons": 6, "price": 0, "order": 11,
     "description": "Develop the grammatical accuracy and range required for TOEFL Writing and Speaking, with focused practice on academic sentence structures and common error patterns.",
     "outcomes": ["Use a variety of sentence structures accurately in written and spoken production",
                  "Eliminate high-frequency grammar errors in TOEFL Writing",
                  "Apply correct verb tense, agreement, and clause structures in both tasks"],
     "curriculum": ["Sentence variety for academic writing", "Subordinate clauses and complex structures",
                    "Passive voice and nominalization in TOEFL writing", "Verb tenses and aspect in academic English",
                    "Agreement and reference errors", "Targeted grammar drills and correction practice"]},
    {"title": "TOEFL Pronunciation", "program": "toefl", "category": "Linguistics", "level": "Intermediate",
     "instructor": "Dr Shaheen-uz-Zaman", "duration": "3 weeks", "lessons": 6, "price": 0, "order": 12,
     "description": "Improve the intelligibility and naturalness of your spoken English for TOEFL Speaking, focusing on word stress, intonation, and connected academic speech.",
     "outcomes": ["Produce accurate stress patterns in academic and test vocabulary",
                  "Use natural intonation to signal meaning and coherence in spoken responses",
                  "Speak with connected speech features that improve delivery scores"],
     "curriculum": ["Word stress in academic vocabulary", "Phrasal and sentence stress",
                    "Rising and falling intonation patterns", "Connected speech: linking and reduction",
                    "Clarity and pace in timed responses", "Recording, evaluation, and targeted improvement"]},
    # ── English Language ──
    {"title": "English Language: Reading", "program": "english-language", "category": "Language", "level": "Beginner",
     "instructor": "Dr Umaima Kamran", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 13,
     "description": "Build the reading comprehension skills needed to understand a wide range of everyday and academic texts in English, from graded readers to general non-fiction.",
     "outcomes": ["Read and understand general English texts fluently with strong comprehension",
                  "Identify the main idea, supporting details, and text structure in non-fiction passages",
                  "Develop vocabulary in context and improve reading speed"],
     "curriculum": ["Reading for meaning: main idea and gist", "Text structures: chronological, descriptive, argumentative",
                    "Reading strategies: skimming, scanning, detailed reading", "Vocabulary in context and word building",
                    "Inferring meaning from context", "Non-fiction and general academic reading",
                    "Timed comprehension exercises", "Progress review and reading plan"]},
    {"title": "English Language: Writing", "program": "english-language", "category": "Language", "level": "Beginner",
     "instructor": "Dr Umaima Kamran", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 14,
     "description": "Develop clear and accurate writing skills for everyday and professional purposes in English, including emails, paragraphs, short reports, and structured essays.",
     "outcomes": ["Write clear, correctly punctuated sentences and well-developed paragraphs",
                  "Compose structured short essays with an introduction, body, and conclusion",
                  "Produce professional emails and practical written communications in English"],
     "curriculum": ["Sentence construction and punctuation", "Paragraph structure: topic sentence, support, conclusion",
                    "Describing, narrating, and explaining in writing", "Linking words and discourse markers",
                    "Writing emails and professional messages", "Short essay structure and planning",
                    "Editing and proofreading strategies", "Final written assignments with feedback"]},
    {"title": "English Language: Listening", "program": "english-language", "category": "Language", "level": "Beginner",
     "instructor": "Dr Umaima Kamran", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 15,
     "description": "Train your ear to understand spoken English in a range of everyday and professional contexts, from conversations and announcements to talks and short lectures.",
     "outcomes": ["Understand the main idea and key details in everyday spoken English",
                  "Follow conversations, announcements, and short talks with confidence",
                  "Identify vocabulary and phrases from natural speech"],
     "curriculum": ["Listening for gist and main ideas", "Understanding conversations and dialogues",
                    "Announcements, news, and broadcasts", "Academic and professional talks",
                    "Dealing with fast speech and accents", "Note-taking from spoken English",
                    "Extensive listening practice", "Progress review and listening plan"]},
    {"title": "English Language: Speaking", "program": "english-language", "category": "Language", "level": "Beginner",
     "instructor": "Dr Umaima Kamran", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 16,
     "description": "Build confidence and fluency to communicate effectively in English across everyday and professional situations, from introductions to discussions and short presentations.",
     "outcomes": ["Hold a natural conversation in English on familiar topics with confidence",
                  "Express opinions, describe events, and ask for information clearly",
                  "Deliver a short spoken presentation or talk in English"],
     "curriculum": ["Introductions, greetings, and social English", "Asking and answering questions",
                    "Describing people, places, and events", "Expressing opinions and agreeing or disagreeing",
                    "Telephone and professional communication", "Short presentations and talks",
                    "Fluency practice and role-plays", "Confidence-building and feedback sessions"]},
    {"title": "English Language: Grammar", "program": "english-language", "category": "Linguistics", "level": "Beginner",
     "instructor": "Dr Umaima Kamran", "duration": "4 weeks", "lessons": 8, "price": 0, "order": 17,
     "description": "Learn and practise the essential grammar of English from the ground up — tenses, articles, prepositions, and sentence structure — with clear explanations and exercises.",
     "outcomes": ["Use present, past, and future tenses accurately in spoken and written English",
                  "Apply articles, prepositions, and determiners correctly",
                  "Build grammatically correct sentences with growing complexity and confidence"],
     "curriculum": ["Present tenses: simple and continuous", "Past tenses: simple and continuous",
                    "Future forms: will, going to, present continuous", "Articles, determiners, and quantifiers",
                    "Prepositions of time, place, and manner", "Modal verbs: can, could, should, must",
                    "Questions, negatives, and sentence structure", "Grammar in context: writing and speaking exercises"]},
    {"title": "English Language: Pronunciation", "program": "english-language", "category": "Linguistics", "level": "Beginner",
     "instructor": "Dr Umaima Kamran", "duration": "3 weeks", "lessons": 6, "price": 0, "order": 18,
     "description": "Develop clear and natural English pronunciation from the basics — the sounds of English, word stress, and the rhythm and intonation that make speech intelligible.",
     "outcomes": ["Produce the core vowel and consonant sounds of English accurately",
                  "Apply word stress rules to improve intelligibility",
                  "Use natural rhythm and intonation in everyday English speech"],
     "curriculum": ["The sounds of English: vowels and consonants", "Minimal pairs and commonly confused sounds",
                    "Word stress and syllable patterns", "Sentence rhythm and chunking",
                    "Intonation patterns for statements and questions", "Practical pronunciation drills and recording work"]},
]


@api_router.get("/language-courses/my/enrollments")
async def my_language_enrollments(user: dict = Depends(get_current_user)):
    return await db.language_enrollments.find({"email": user["email"]}, {"_id": 0}).sort("enrolled_at", -1).to_list(100)


@api_router.get("/language-courses")
async def list_language_courses(program: Optional[str] = None):
    query = {"program": program} if program else {}
    return await db.language_courses.find(query, {"_id": 0}).sort("order", 1).to_list(300)


@api_router.get("/language-courses/{course_id}")
async def get_language_course(course_id: str):
    course = await db.language_courses.find_one({"id": course_id}, {"_id": 0})
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    return course


@api_router.post("/language-courses/{course_id}/enroll", status_code=201)
async def enroll_language_course(course_id: str, data: EnrollInput, request: Request):
    course = await db.language_courses.find_one({"id": course_id})
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    email = data.email.lower()
    existing = await db.language_enrollments.find_one({"course_id": course_id, "email": email})
    if existing:
        raise HTTPException(status_code=409, detail="You're already enrolled in this module")
    user = await _optional_user(request)
    enrollment = {
        "id": str(uuid.uuid4()),
        "course_id": course_id,
        "course_title": course["title"],
        "program": course.get("program", ""),
        "name": data.name.strip(),
        "email": email,
        "user_id": user["id"] if user else None,
        "status": "active",
        "enrolled_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.language_enrollments.insert_one(enrollment)
    if EMAIL_KEY:
        asyncio.create_task(_send_enrollment_email(course, enrollment["name"], email, enrollment["id"]))
    enrollment.pop("_id", None)
    return enrollment


# ---------------- Course Registration & Stripe Payments ----------------

STRIPE_KEY = os.environ.get("STRIPE_SECRET_KEY") or os.environ.get("STRIPE_API_KEY")


class RegistrationInput(BaseModel):
    course_id: str
    course_type: str = Field(pattern=r"^(quranic|language)$")
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=20, pattern=r"^\+?[0-9 ()\-]{7,20}$")
    start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    origin_url: str = Field(min_length=8, max_length=300)


def registration_confirmation_html(reg: dict) -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#FAF9F5;padding:32px 0;"><tr><td align="center">'
        '<table role="presentation" width="560" cellpadding="0" cellspacing="0" '
        'style="background:#ffffff;border-radius:16px;overflow:hidden;font-family:Arial,Helvetica,sans-serif;">'
        '<tr><td style="background:#0A291E;padding:28px 32px;">'
        f'<p style="margin:0;color:#D4AF37;font-size:12px;letter-spacing:3px;text-transform:uppercase;">{escape(EMAIL_FROM_NAME)}</p>'
        f'<h1 style="margin:8px 0 0;color:#ffffff;font-size:22px;">Registration confirmed, {escape(reg["name"])}</h1>'
        '</td></tr>'
        '<tr><td style="padding:28px 32px;color:#0F1A15;font-size:15px;line-height:1.6;">'
        '<p>Thank you — your payment was received and your course registration is complete.</p>'
        f'<p><strong>Course:</strong> {escape(reg["course_title"])}</p>'
        f'<p><strong>Preferred start date:</strong> {escape(reg["start_date"])}</p>'
        f'<p><strong>Phone:</strong> {escape(reg["phone"])}</p>'
        '<p>Your instructor will contact you with orientation details and your first session schedule.</p>'
        f'<p style="margin:28px 0;"><a href="{FRONTEND_URL}" '
        'style="background:#134E3A;color:#ffffff;text-decoration:none;padding:12px 24px;border-radius:999px;font-weight:bold;">Visit LearnYourWay</a></p>'
        '<p style="font-size:12px;color:#52635A;">Sent by LearnYourWay. '
        'We never ask for your password or payment details by email.</p>'
        '</td></tr></table></td></tr></table>'
    )


async def _send_registration_email(reg: dict):
    try:
        await send_email(to=reg["email"], subject=f"Registration confirmed — {reg['course_title']}",
                         html=registration_confirmation_html(reg))
        await db.enrollments.update_one({"id": reg["id"]}, {"$set": {"confirmation_email_sent": True}})
    except Exception as e:
        logger.error(f"Registration email failed for {reg.get('id')}: {e}")


async def _mark_registration_paid(session_id: str):
    now = datetime.now(timezone.utc).isoformat()
    tx = await db.payment_transactions.find_one_and_update(
        {"session_id": session_id, "payment_status": {"$ne": "paid"}},
        {"$set": {"status": "completed", "payment_status": "paid", "updated_at": now}},
    )
    if not tx:
        return
    await db.enrollments.update_one({"id": tx["enrollment_id"]},
                                    {"$set": {"payment_status": "paid", "paid_at": now}})
    reg = await db.enrollments.find_one({"id": tx["enrollment_id"]}, {"_id": 0})
    if reg and EMAIL_KEY:
        asyncio.create_task(_send_registration_email(reg))


def _stripe(request: Request):
    from emergentintegrations.payments.stripe.checkout import StripeCheckout
    return StripeCheckout(api_key=STRIPE_KEY, webhook_url=f"{str(request.base_url)}api/webhook/stripe")


@api_router.post("/registrations/checkout", status_code=201)
async def create_registration_checkout(data: RegistrationInput, request: Request):
    from emergentintegrations.payments.stripe.checkout import CheckoutSessionRequest
    coll = db.quranic_courses if data.course_type == "quranic" else db.language_courses
    course = await coll.find_one({"id": data.course_id}, {"_id": 0})
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    origin = data.origin_url.rstrip("/")
    if origin not in {FRONTEND_URL.rstrip("/"), (request.headers.get("origin") or "").rstrip("/")}:
        raise HTTPException(status_code=400, detail="Invalid origin")
    try:
        start = datetime.strptime(data.start_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid start date")
    if start < datetime.now(timezone.utc).date():
        raise HTTPException(status_code=422, detail="Start date cannot be in the past")
    amount = float(course.get("price") or 0)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Registration for this course is not open yet — no price has been set")
    reg = {
        "id": str(uuid.uuid4()),
        "type": "registration",
        "course_id": course["id"],
        "course_type": data.course_type,
        "course_title": course["title"],
        "name": data.name.strip(),
        "email": data.email.lower(),
        "phone": data.phone.strip(),
        "start_date": data.start_date,
        "amount": amount,
        "currency": "usd",
        "payment_status": "pending",
        "confirmation_email_sent": False,
        "enrolled_at": datetime.now(timezone.utc).isoformat(),
    }
    session = await _stripe(request).create_checkout_session(CheckoutSessionRequest(
        amount=amount, currency="usd",
        success_url=f"{origin}/payment/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{origin}/payment/cancel",
        metadata={"enrollment_id": reg["id"], "course_id": course["id"], "email": reg["email"]},
    ))
    reg["session_id"] = session.session_id
    await db.enrollments.insert_one(reg)
    await db.payment_transactions.insert_one({
        "session_id": session.session_id, "enrollment_id": reg["id"], "email": reg["email"],
        "amount": amount, "currency": "usd", "metadata": {"course_id": course["id"]},
        "status": "initiated", "payment_status": "pending",
        "created_at": reg["enrolled_at"], "updated_at": reg["enrolled_at"],
    })
    return {"checkout_url": session.url, "session_id": session.session_id}


@api_router.get("/payments/status/{session_id}")
async def payment_status(session_id: str, request: Request):
    tx = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if tx["payment_status"] != "paid":
        try:
            st = await _stripe(request).get_checkout_status(session_id)
            if st.payment_status == "paid":
                await _mark_registration_paid(session_id)
            elif st.status == "expired":
                await db.payment_transactions.update_one({"session_id": session_id},
                                                         {"$set": {"status": "expired", "payment_status": "expired"}})
                await db.enrollments.update_one({"id": tx["enrollment_id"]}, {"$set": {"payment_status": "expired"}})
        except Exception as e:
            logger.error(f"Stripe status check failed for {session_id}: {e}")
        tx = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
    reg = await db.enrollments.find_one({"id": tx["enrollment_id"]}, {"_id": 0, "course_title": 1, "start_date": 1})
    return {"session_id": session_id, "status": tx["status"], "payment_status": tx["payment_status"],
            "course_title": (reg or {}).get("course_title"), "start_date": (reg or {}).get("start_date")}


@api_router.post("/webhook/stripe")
async def stripe_webhook(request: Request):
    body = await request.body()
    try:
        evt = await _stripe(request).handle_webhook(body, request.headers.get("Stripe-Signature"))
    except Exception as e:
        logger.error(f"Stripe webhook error: {e}")
        raise HTTPException(status_code=400, detail="Invalid webhook")
    if evt.payment_status == "paid" and evt.session_id:
        await _mark_registration_paid(evt.session_id)
    return {"status": "ok"}


@api_router.get("/admin/enrollments")
async def admin_list_enrollments(admin: dict = Depends(require_admin)):
    return await db.enrollments.find({"type": "registration"}, {"_id": 0}).sort("enrolled_at", -1).to_list(1000)



# ---------------- Blogs ----------------

BLOGS_SEED = [
    {"title": "How to Choose a University That's Actually Right for You", "slug": "choose-right-university",
     "category": "Admissions", "tags": ["admissions", "universities", "study abroad"], "order": 1,
     "author": "LearnYourWay Team", "status": "published",
     "image_url": "https://images.unsplash.com/photo-1573496267526-08a69e46a409?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NTYxODF8MHwxfHNlYXJjaHwzfHxzdHVkZW50JTIwY2FyZWVyJTIwY291bnNlbGluZyUyMGVkdWNhdGlvbiUyMGNvbnN1bHRhbnQlMjBhZHZpc29yJTIwbWVudG9yc2hpcHxlbnwwfHx8fDE3ODkyMzEzNDV8MA&ixlib=rb-4.1.0&q=85",
     "excerpt": "Rankings are easy to compare, but they won't tell you whether a program fits your goals, budget, and learning style. Here's what to look at instead.",
     "content": "Most students begin with league tables, and that's understandable — rankings are easy to compare. But they measure research output and reputation, not whether a specific program fits your goals, budget, and learning style.\n\nStart instead with the curriculum. Read the actual module list for your program and ask: do these courses build the skills my target job requires? A lower-ranked university with the right modules and industry placements will serve you better than a famous name with a generic syllabus.\n\nNext, pressure-test the finances. Tuition is only part of the picture — rent, transport, visa rules on part-time work, and scholarship renewability all change the real cost. Build a three-year budget, not a one-year estimate.\n\nFinally, talk to people who are living it. Current students and recent graduates will tell you what the brochure won't: teaching quality, supervisor availability, and how international students are actually supported.\n\nWe run this exact exercise with every student we advise. Bring us your shortlist, and we'll stress-test it together in a free strategy call."},
    {"title": "The Six-Month Career Switch Playbook", "slug": "six-month-career-switch-playbook",
     "category": "Careers", "tags": ["career change", "upskilling", "planning"], "order": 2,
     "author": "Dr Faseeha Ayaz", "status": "published",
     "image_url": "https://images.unsplash.com/photo-1507537362848-9c7e70b7b5c1?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NTYxODF8MHwxfHNlYXJjaHwyfHxzdHVkZW50JTIwY2FyZWVyJTIwY291bnNlbGluZyUyMGVkdWNhdGlvbiUyMGNvbnN1bHRhbnQlMjBhZHZpc29yJTIwbWVudG9yc2hpcHxlbnwwfHx8fDE3ODkyMzEzNDV8MA&ixlib=rb-4.1.0&q=85",
     "excerpt": "Career changes fail when they're vague. This is the month-by-month structure we use with clients who switch fields without starting over.",
     "content": "Career changes rarely fail from lack of effort. They fail because the plan is vague. 'Learn to code' is not a plan; 'ship three portfolio projects by March and apply to fifteen roles a week' is.\n\nMonth one is for proof of fit. Shadow someone, take a short course, do a small real project. You're testing whether you enjoy the daily work, not the idea of the job.\n\nMonths two and three are for structured skill-building. Pick one recognized curriculum and finish it. Collect evidence — projects, certifications, references — not just knowledge.\n\nMonth four is translation. Rewrite your CV so your past experience reads as an asset in the new field. Most switchers undersell transferable skills; this is where a coach earns their fee.\n\nMonths five and six are execution: targeted applications, interview reps, and weekly reviews of what's landing. Expect rejections; measure response rate, not emotions.\n\nOur clients follow this playbook with a mentor reviewing each month. If you're considering a switch, the first call is free."},
    {"title": "IELTS Band 7: What Examiners Actually Look For", "slug": "ielts-band-7-what-examiners-look-for",
     "category": "Language Tests", "tags": ["IELTS", "English", "test prep"], "order": 3,
     "author": "Dr Shaheen-uz-Zaman", "status": "published",
     "image_url": "https://images.unsplash.com/photo-1784573333051-17a4006f741d?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjA1NTJ8MHwxfHNlYXJjaHwyfHx1bml2ZXJzaXR5JTIwY2FtcHVzJTIwZ3JhZHVhdGUlMjBzdHVkZW50JTIwc3VjY2VzcyUyMGNhcmVlciUyMHBsYW5uaW5nfGVufDB8fHx8MTc4OTIzMTM0NHww&ixlib=rb-4.1.0&q=85",
     "excerpt": "Most candidates prepare by practicing more English. Band 7 candidates prepare by practicing the marking criteria. There's a difference.",
     "content": "After coaching hundreds of IELTS candidates, I can tell you the biggest mistake: preparing by 'improving your English' instead of preparing for the criteria. Examiners score four specific things, and each can be trained.\n\nIn Writing, Task Response matters more than vocabulary. Examiners want a clear position, developed ideas, and a direct answer to the actual question. Memorable phrases you shoehorned in will cost you, not save you.\n\nIn Speaking, fluency beats perfection. Band 7 speakers self-correct naturally and keep going. Band 6 speakers pause hunting for the perfect word. Practice speaking for two minutes without stopping — record yourself and count the silences.\n\nFor Reading and Listening, the skill is paraphrase recognition. The test rewrites the same idea in different words. Build that reflex with past papers, not vocabulary lists.\n\nGive yourself six to eight focused weeks. One of our students moved from 5.5 to 7.5 in exactly that window — the plan, not the talent, made the difference."},
    {"title": "How the Quran Tells a Story: An Introduction to Quranic Narrative Discourse",
     "slug": "quranic-narrative-discourse-introduction",
     "category": "Quranic Studies", "tags": ["Quranic studies", "narrative", "literature", "tafsir"], "order": 4,
     "author": "Dr Ayaz Afsar", "status": "published",
     "image_url": "https://images.unsplash.com/photo-1585036156171-384164a8c675?crop=entropy&cs=srgb&fm=jpg&ixlib=rb-4.1.0&q=85",
     "excerpt": "The Quran is one of the most artfully constructed narrative texts in literary history. Understanding how it tells a story transforms the way you read it.",
     "content": "The Quran is not a novel. It does not unfold chronologically, and it does not introduce characters the way a biography would. Yet it contains some of the most powerful narratives in human literary history — and understanding how those narratives are constructed is one of the most rewarding journeys a reader can take.\n\nQuranic narrative discourse is the study of how the Quran tells a story. It examines the structural choices, rhetorical devices, and thematic patterns that shape the accounts of the prophets, the creation, the day of judgment, and the recurring moral arguments that run through the text.\n\nOne of the most distinctive features of Quranic narrative is deliberate repetition. The story of Prophet Ibrahim appears multiple times, in different surahs, with different details foregrounded each time. This is not redundancy — it is a rhetorical strategy. Each telling illuminates a different dimension of the same event: the theological argument, the personal trial, the communal warning.\n\nAnother defining feature is the use of dialogue. The Quran's narratives are remarkably dramatic. Characters speak directly to God, to kings, to their people. The exchanges are spare but charged with meaning — a few words carry the weight of an entire moral confrontation.\n\nFor the reader who approaches these texts with literary awareness, the Quran opens in new ways. The compression, the sudden shifts in scene, the recurring motifs of light and darkness, of covenant and betrayal — these are not accidental. They are part of a coherent and sophisticated narrative design.\n\nOur course in Quranic Narrative Discourse, led by Dr Ayaz Afsar, offers a structured introduction to these questions. It is open to students with no prior background in literary theory and to those who wish to deepen an existing reading practice."},
    {"title": "Scholarship Essay Mistakes We See Every Year", "slug": "scholarship-essay-mistakes",
     "category": "Admissions", "tags": ["scholarships", "essays"], "order": 5,
     "author": "LearnYourWay Team", "status": "draft",
     "image_url": "https://images.unsplash.com/photo-1752650732081-8f61e81813ed?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NTYxODF8MHwxfHNlYXJjaHw0fHxzdHVkZW50JTIwY2FyZWVyJTIwY291bnNlbGluZyUyMGVkdWNhdGlvbiUyMGNvbnN1bHRhbnQlMjBhZHZpc29yJTIwbWVudG9yc2hpcHxlbnwwfHx8fDE3ODkyMzEzNDV8MA&ixlib=rb-4.1.0&q=85",
     "excerpt": "Draft in progress — the patterns that sink otherwise strong applications.",
     "content": "Every admission cycle we review hundreds of scholarship essays, and the same mistakes appear again and again. This draft collects the most frequent ones: generic openings, listing achievements instead of telling a story, ignoring the funder's actual mission, and conclusions that trail off instead of landing.\n\nFull guide coming soon."},
]


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def _read_time(text: str) -> int:
    return max(1, round(_word_count(text) / 200))


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:90] or "post"


class BlogInput(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    slug: Optional[str] = Field(default=None, max_length=220)
    excerpt: str = Field(default="", max_length=300)
    content: str = Field(default="", max_length=12000)
    category: str = Field(default="General", max_length=60)
    tags: list = []
    image_url: Optional[str] = Field(default=None, max_length=500)
    author: str = Field(default="LearnYourWay Team", max_length=120)
    status: str = Field(default="draft", max_length=20)


class LikeInput(BaseModel):
    fingerprint: str = Field(min_length=1, max_length=80)


async def _unique_blog_slug(base: str, exclude_id: Optional[str] = None) -> str:
    slug = base
    n = 2
    while True:
        existing = await db.blogs.find_one({"slug": slug})
        if not existing or (exclude_id and existing.get("id") == exclude_id):
            return slug
        slug = f"{base}-{n}"
        n += 1


@api_router.get("/blogs")
async def list_blogs(search: str = "", category: str = ""):
    query = {"status": "published"}
    if category:
        query["category"] = category
    docs = await db.blogs.find(query, {"_id": 0, "content": 0}).sort("published_at", -1).to_list(200)
    for d in docs:
        d["likes"] = len(d.pop("liked_by", []))
    if search:
        q = search.lower()
        docs = [d for d in docs if q in d.get("title", "").lower() or q in d.get("excerpt", "").lower()
                or any(q in str(t).lower() for t in d.get("tags", []))]
    categories = sorted({d["category"] for d in await db.blogs.find({"status": "published"}, {"category": 1}).to_list(100)})
    return {"blogs": docs, "categories": categories}


@api_router.get("/blogs/{slug}")
async def get_blog(slug: str, fp: str = ""):
    blog = await db.blogs.find_one({"slug": slug, "status": "published"}, {"_id": 0})
    if not blog:
        raise HTTPException(status_code=404, detail="Post not found")
    liked_by = blog.pop("liked_by", [])
    blog["liked"] = bool(fp and fp in liked_by)
    blog["likes"] = len(liked_by)
    related = await db.blogs.find(
        {"status": "published", "id": {"$ne": blog["id"]}, "category": blog["category"]},
        {"_id": 0, "content": 0},
    ).sort("published_at", -1).to_list(3)
    if len(related) < 3:
        others = await db.blogs.find(
            {"status": "published", "id": {"$ne": blog["id"]}, "category": {"$ne": blog["category"]}},
            {"_id": 0, "content": 0},
        ).sort("published_at", -1).to_list(3 - len(related))
        related += others
    for r in related:
        r["likes"] = len(r.pop("liked_by", []))
    return {"blog": blog, "related": related}


@api_router.post("/blogs/{blog_id}/like")
async def like_blog(blog_id: str, data: LikeInput):
    blog = await db.blogs.find_one({"id": blog_id, "status": "published"})
    if not blog:
        raise HTTPException(status_code=404, detail="Post not found")
    liked_by = blog.get("liked_by", [])
    if data.fingerprint in liked_by:
        await db.blogs.update_one({"id": blog_id}, {"$pull": {"liked_by": data.fingerprint}})
        liked = False
    else:
        await db.blogs.update_one({"id": blog_id}, {"$addToSet": {"liked_by": data.fingerprint}})
        liked = True
    updated = await db.blogs.find_one({"id": blog_id}, {"liked_by": 1})
    return {"liked": liked, "likes": len(updated.get("liked_by", []))}


@api_router.get("/blogs/{blog_id}/download")
async def download_blog(blog_id: str):
    from fpdf import FPDF

    blog = await db.blogs.find_one({"id": blog_id, "status": "published"})
    if not blog:
        raise HTTPException(status_code=404, detail="Post not found")

    def safe(t: str) -> str:
        return (t or "").encode("latin-1", "replace").decode("latin-1")

    pdf = FPDF()
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.set_font("helvetica", "B", 20)
    pdf.multi_cell(0, 10, safe(blog["title"]))
    pdf.ln(2)
    pdf.set_font("helvetica", "", 10)
    pdf.set_text_color(120, 120, 120)
    pdf.multi_cell(0, 6, safe(f"{blog.get('author', '')} | {blog.get('category', '')} | LearnYourWay"))
    pdf.ln(6)
    pdf.set_text_color(20, 20, 20)
    pdf.set_font("helvetica", "", 12)
    for para in blog.get("content", "").split("\n\n"):
        pdf.multi_cell(0, 7, safe(para))
        pdf.ln(3)
    return Response(
        content=bytes(pdf.output()),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{blog["slug"]}.pdf"'},
    )


def _validate_blog_payload(data: dict) -> dict:
    try:
        doc = BlogInput(**data).model_dump()
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Invalid post: {e}")
    if doc["status"] not in ("draft", "published"):
        raise HTTPException(status_code=422, detail="Status must be draft or published")
    words = _word_count(doc["content"])
    if doc["status"] == "published" and not (150 <= words <= 500):
        raise HTTPException(status_code=422,
                            detail=f"Posts must be 150-500 words to publish (currently {words}). Save as draft instead.")
    doc["word_count"] = words
    doc["read_time"] = _read_time(doc["content"])
    return doc


@api_router.get("/admin/blogs")
async def admin_list_blogs(admin: dict = Depends(require_admin)):
    docs = await db.blogs.find({}, {"_id": 0}).sort("created_at", -1).to_list(300)
    for d in docs:
        d["likes"] = len(d.pop("liked_by", []))
    return docs


@api_router.post("/admin/blogs", status_code=201)
async def admin_create_blog(data: dict, admin: dict = Depends(require_admin)):
    doc = _validate_blog_payload(data)
    doc["id"] = str(uuid.uuid4())
    doc["slug"] = await _unique_blog_slug(_slugify(doc.get("slug") or doc["title"]))
    doc["liked_by"] = []
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    doc["author"] = doc["author"] or "LearnYourWay Team"
    if doc["status"] == "published":
        doc["published_at"] = datetime.now(timezone.utc).isoformat()
    await db.blogs.insert_one(doc)
    doc.pop("_id", None)
    doc.pop("liked_by", None)
    return doc


@api_router.put("/admin/blogs/{blog_id}")
async def admin_update_blog(blog_id: str, data: dict, admin: dict = Depends(require_admin)):
    existing = await db.blogs.find_one({"id": blog_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Post not found")
    merged = {**existing, **data}
    merged.pop("_id", None)
    doc = _validate_blog_payload(merged)
    if doc.get("slug") and doc["slug"] != existing.get("slug"):
        doc["slug"] = await _unique_blog_slug(_slugify(doc["slug"]), exclude_id=blog_id)
    else:
        doc["slug"] = existing.get("slug")
    doc["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.blogs.update_one({"id": blog_id}, {"$set": doc})
    return await db.blogs.find_one({"id": blog_id}, {"_id": 0, "liked_by": 0})


@api_router.post("/admin/blogs/{blog_id}/publish")
async def admin_toggle_publish(blog_id: str, admin: dict = Depends(require_admin)):
    blog = await db.blogs.find_one({"id": blog_id})
    if not blog:
        raise HTTPException(status_code=404, detail="Post not found")
    if blog["status"] == "published":
        await db.blogs.update_one({"id": blog_id}, {"$set": {"status": "draft"}})
        return {"status": "draft"}
    words = _word_count(blog.get("content", ""))
    if not (150 <= words <= 500):
        raise HTTPException(status_code=422,
                            detail=f"Posts must be 150-500 words to publish (currently {words}).")
    await db.blogs.update_one(
        {"id": blog_id},
        {"$set": {"status": "published", "word_count": words, "read_time": _read_time(blog.get("content", "")),
                  "published_at": datetime.now(timezone.utc).isoformat()}},
    )
    return {"status": "published"}


@api_router.delete("/admin/blogs/{blog_id}")
async def admin_delete_blog(blog_id: str, admin: dict = Depends(require_admin)):
    result = await db.blogs.delete_one({"id": blog_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Post not found")
    return {"status": "deleted"}


# ---------------- Session reminders ----------------

def session_reminder_html(session: dict) -> str:
    name = escape(session["name"])
    tutor = escape(session["tutor_name"])
    try:
        when = datetime.strptime(f"{session['date']} {session['time']}", "%Y-%m-%d %H:%M").strftime("%A, %B %d, %Y at %H:%M")
    except Exception:
        when = f"{session['date']} {session['time']}"
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#FAF9F5;padding:32px 0;"><tr><td align="center">'
        '<table role="presentation" width="560" cellpadding="0" cellspacing="0" '
        'style="background:#ffffff;border-radius:16px;overflow:hidden;font-family:Arial,Helvetica,sans-serif;">'
        '<tr><td style="background:#0A291E;padding:28px 32px;">'
        f'<p style="margin:0;color:#D4AF37;font-size:12px;letter-spacing:3px;text-transform:uppercase;">{escape(EMAIL_FROM_NAME)}</p>'
        f'<h1 style="margin:8px 0 0;color:#ffffff;font-size:22px;">Your session is tomorrow, {name}</h1>'
        '</td></tr>'
        '<tr><td style="padding:28px 32px;color:#0F1A15;font-size:15px;line-height:1.6;">'
        f'<p><strong>Tutor:</strong> {tutor}</p>'
        f'<p><strong>When:</strong> {escape(when)} (GMT)</p>'
        + (f'<p><strong>Topic:</strong> {escape(session["topic"])}</p>' if session.get("topic") else "")
        + '<p>Your secure meeting link will be emailed to you before the session begins. '
        'Need to change plans? You can cancel from My Sessions on the Online Tutoring page.</p>'
        f'<p style="margin:28px 0;"><a href="{FRONTEND_URL}/services/online-tutoring" '
        'style="background:#134E3A;color:#ffffff;text-decoration:none;padding:12px 24px;border-radius:999px;font-weight:bold;">View my sessions</a></p>'
        '<p style="font-size:12px;color:#52635A;">Sent by LearnYourWay. '
        'We never ask for your password or payment details by email.</p>'
        '</td></tr></table></td></tr></table>'
    )


async def _send_reminder_email(session: dict):
    try:
        await send_email(
            to=session["email"],
            subject=f"Reminder: your session with {session['tutor_name']} is tomorrow",
            html=session_reminder_html(session),
        )
        await db.tutoring_sessions.update_one({"id": session["id"]}, {"$set": {"reminder_sent": True}})
        logger.info(f"Reminder sent for session {session['id']}")
    except Exception as e:
        logger.error(f"Reminder email failed for session {session.get('id')}: {e}")


async def _reminder_loop():
    await asyncio.sleep(15)
    while True:
        try:
            tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
            due = await db.tutoring_sessions.find(
                {"date": tomorrow, "status": "upcoming", "reminder_sent": {"$ne": True}},
                {"_id": 0},
            ).to_list(200)
            for session in due:
                await _send_reminder_email(session)
        except Exception as e:
            logger.error(f"Reminder loop error: {e}")
        await asyncio.sleep(1800)


# ---------------- Health ----------------

@api_router.get("/")
async def root():
    return {"message": "LearnYourWay API", "status": "ok"}


@api_router.get("/health")
async def health():
    return {"status": "healthy"}


# ---------------- Seed data ----------------

SERVICES_SEED = [
    {"slug": "educational-consultation", "title": "Educational Consulting",
     "outcome": "Clear academic roadmap", "icon": "MessagesSquare",
     "path": "/services/educational-consultation", "order": 1,
     "description": "One-on-one consultation for students and parents — from choosing the right program to building a semester-by-semester academic plan."},
    {"slug": "career-planning", "title": "Career Development",
     "outcome": "Direction & confidence", "icon": "Compass",
     "path": "/services/career-planning", "order": 2,
     "description": "Self-assessments, curated career guides, and expert mentorship that turn uncertainty into a concrete, week-by-week career path."},
    {"slug": "language-skills", "title": "Language & Skill Development",
     "outcome": "Measurable progress", "icon": "Languages",
     "path": "/services/visa-support", "order": 3,
     "description": "IELTS, TOEFL, and professional skill programs with practice materials, benchmarks, and visible score improvement."},
    {"slug": "quranic-learning", "title": "Faith-Based & Quranic Learning",
     "outcome": "Consistent growth", "icon": "BookOpen",
     "path": "/quranic-studies", "order": 4,
     "description": "Structured Quranic studies with qualified instructors, flexible pacing, and a supportive global learning community."},
    {"slug": "admission-guidance", "title": "Admission & Career Guidance",
     "outcome": "Admissions with clarity", "icon": "GraduationCap",
     "path": "/services/admission-guidance", "order": 5,
     "description": "Country, field, and level-specific admission strategy — scholarships, study visas, and application timelines handled end to end."},
]

TESTIMONIALS_SEED = [
    {"name": "Mansoor Azam", "role": "Master's student, University of Munich, Germany", "order": 1,
     "quote": "I had three rejection letters and no idea why. LearnYourWay rebuilt my application strategy from scratch — this year I opened an acceptance email instead."},
    {"name": "Hassan Khan", "role": "Data Analyst, Career Switcher", "order": 2,
     "quote": "The roadmap was the difference. Every week I knew exactly what to do next. Seven months later I signed my first tech offer."},
    {"name": "Ayesha Rahman", "role": "Parent of Two Applicants", "order": 3,
     "quote": "They treated my children's futures like their own. Clear advice, honest timelines, and no pressure — just a plan that worked."},
]

CASE_STUDIES_SEED = [
    {"title": "From 3 rejections to a full scholarship", "category": "Graduate Admissions", "order": 1,
     "before": "Unfocused school list, a generic SOP, and three straight rejections.",
     "after": "Fully funded MSc in Data Science at a top-50 university.",
     "outcome": "Full Scholarship Secured",
     "quote": "They didn't just edit my essays — they rebuilt how I told my story."},
    {"title": "Accountant to UX designer in 7 months", "category": "Career Transition", "order": 2,
     "before": "Eight years in accounting, afraid of starting over from zero.",
     "after": "Junior UX designer at a fintech, with a 40% salary jump within a year.",
     "outcome": "Career Switched",
     "quote": "The assessment showed me a path I didn't know existed — then we walked it step by step."},
    {"title": "IELTS 5.5 to 7.5 — and a UK visa", "category": "Language & Visa", "order": 3,
     "before": "Stuck at band 5.5 after two attempts and losing confidence.",
     "after": "Band 7.5, CAS issued, and a study visa approved in three weeks.",
     "outcome": "Visa Approved",
     "quote": "The practice plan was exact. Nothing on test day surprised me."},
]

FAQS_SEED = [
    {"question": "Who is LearnYourWay for?", "order": 1,
     "answer": "Students choosing a program, parents planning for their children, and professionals considering a career change. If you feel overwhelmed by options and want a clear, expert-backed plan, this is built for you."},
    {"question": "Is the strategy call really free?", "order": 2,
     "answer": "Yes. The first 30-minute strategy call is completely free with no obligation. You leave with clarity on your next step whether or not we continue working together."},
    {"question": "What happens after the call?", "order": 3,
     "answer": "Within 24 hours you receive a written summary of your situation and recommended next steps. If you choose to continue, we build your personalized roadmap and schedule ongoing check-ins."},
    {"question": "How personalized is the guidance?", "order": 4,
     "answer": "Every roadmap starts with a one-on-one assessment of your background, goals, timeline, and constraints. Nothing is templated — your plan is built around your specific academic and career situation."},
    {"question": "Do you help with scholarships and visas?", "order": 5,
     "answer": "Yes. We prepare scholarship shortlists matched to your profile, review your statements of purpose, and guide you through study visa documentation and timelines for your target country."},
    {"question": "How do online sessions work?", "order": 6,
     "answer": "You book a time that suits you, receive a secure meeting link and a reminder before the session, and meet your consultant or tutor one-on-one online. Sessions can be rescheduled with notice."},
]

SITE_SEED = {
    "id": "site",
    "mission": "LearnYourWay provides personalized coaching and training to help learners boost confidence, unlock potential, and achieve academic and career success.",
    "contact": {
        "email": "hello@learnyourwayconsultants.com",
        "phone": "+1 (555) 010-2244",
        "address": "Suite 204, 1200 Education Way, Toronto, ON",
    },
    "socials": {"linkedin": "#", "instagram": "#", "facebook": "#", "youtube": "#"},
    "metrics": [
        {"value": 500, "suffix": "+", "label": "Clients Guided"},
        {"value": 98, "suffix": "%", "label": "Admission Success"},
        {"value": 15, "suffix": "+", "label": "Destination Countries"},
        {"value": 2.5, "prefix": "$", "suffix": "M+", "label": "Scholarships Secured", "decimals": 1},
    ],
}

CATEGORIES_SEED = [
    {"slug": "quranic-studies", "name": "Quranic Studies", "group": "Programs", "order": 1,
     "sub_features": ["Course enrollment", "Materials & lecture schedules", "Discussion forums", "Research publications"]},
    {"slug": "career-planning", "name": "Career Planning", "group": "Services", "order": 2,
     "sub_features": ["Self-assessment tests", "Career guides & resources", "Automated recommendations"]},
    {"slug": "educational-consultation", "name": "Educational Consultation", "group": "Services", "order": 3,
     "sub_features": ["Personal expert chat", "24-hour answers", "Searchable history", "Notifications"]},
    {"slug": "admission-guidance", "name": "Admission & Career Guidance", "group": "Services", "order": 4,
     "sub_features": ["Country admissions", "Scholarships", "Study visas", "Expert Q&A"]},
    {"slug": "visa-support", "name": "Language & Visa Support", "group": "Services", "order": 5,
     "sub_features": ["IELTS & TOEFL prep", "Citizenship guidance", "Visa application support", "Practice materials"]},
    {"slug": "online-tutoring", "name": "Online Tutoring", "group": "Services", "order": 7,
     "sub_features": ["Tutor booking", "Calendar view", "Secure meeting links", "Session ratings"]},
    {"slug": "blogs", "name": "Blogs", "group": "Resources", "order": 8,
     "sub_features": ["Articles & guides", "Search & filters", "Likes & downloads", "Recommendations"]},
    {"slug": "resource-hub", "name": "Resource Hub", "group": "Resources", "order": 9,
     "sub_features": ["Book library", "Categories & tags", "Previews", "Downloads"]},
    {"slug": "research-papers", "name": "Research Papers", "group": "Resources", "order": 10,
     "sub_features": ["Paper library", "Metadata & abstracts", "Previews", "Downloads"]},
    {"slug": "training", "name": "Training", "group": "Programs", "order": 11,
     "sub_features": ["Scheduled sessions", "Materials & recordings", "Certificates", "Notifications"]},
    {"slug": "interview-prep", "name": "Interview Preparation", "group": "Programs", "order": 12,
     "sub_features": ["AI mock interviews", "Question library", "1-on-1 coaching", "Tutorials & articles"]},
]


async def seed_admin():
    admin_email = os.environ.get("ADMIN_EMAIL", "admin@example.com").lower()
    admin_password = os.environ.get("ADMIN_PASSWORD", "admin123")
    existing = await db.users.find_one({"email": admin_email})
    if existing is None:
        await db.users.insert_one({
            "id": str(uuid.uuid4()), "first_name": "Admin", "last_name": "LYW",
            "name": "Admin", "email": admin_email, "phone": "00000000000",
            "password_hash": hash_password(admin_password), "role": "admin",
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        logger.info(f"Seeded admin user: {admin_email}")
    elif not verify_password(admin_password, existing["password_hash"]):
        await db.users.update_one({"email": admin_email},
                                  {"$set": {"password_hash": hash_password(admin_password)}})


async def seed_collection(name: str, docs: list):
    if await db[name].count_documents({}) == 0:
        for d in docs:
            d.setdefault("id", str(uuid.uuid4()))
        await db[name].insert_many(docs)
        logger.info(f"Seeded {name} ({len(docs)} docs)")


@app.on_event("startup")
async def startup():
    await db.users.create_index("email", unique=True)
    await db.login_attempts.create_index("identifier")
    await db.leads.create_index("created_at")
    await db.analytics_events.create_index("created_at")
    await seed_admin()
    await seed_collection("services", SERVICES_SEED)
    await seed_collection("testimonials", TESTIMONIALS_SEED)
    await seed_collection("faqs", FAQS_SEED)
    await seed_collection("case_studies", CASE_STUDIES_SEED)
    await seed_collection("categories", CATEGORIES_SEED)
    await seed_collection("site_content", [SITE_SEED])
    await seed_collection("tutors", TUTORS_SEED)
    await seed_collection("quranic_courses", COURSES_SEED)
    await seed_collection("language_courses", LANGUAGE_COURSES_SEED)
    for program in ("english-literature", "ai-digital-literature"):
        if await db.language_courses.count_documents({"program": program}) == 0:
            docs = [{**d, "id": str(uuid.uuid4())} for d in LITERATURE_COURSES_SEED if d["program"] == program]
            await db.language_courses.insert_many(docs)
            logger.info(f"Seeded language_courses program {program} ({len(docs)} docs)")
    for d in ENGLISH_DRAMA_SEED:
        if not await db.language_courses.find_one({"program": d["program"], "title": d["title"]}):
            await db.language_courses.insert_one({**d, "id": str(uuid.uuid4())})
            logger.info(f"Seeded language course {d['title']}")
    await seed_collection("faculty", FACULTY_SEED)
    await seed_collection("blogs", BLOGS_SEED)
    async for blog in db.blogs.find({"word_count": {"$exists": False}}):
        content = blog.get("content", "")
        await db.blogs.update_one(
            {"_id": blog["_id"]},
            {"$set": {
                "word_count": _word_count(content),
                "read_time": _read_time(content),
                "likes": blog.get("likes", 0),
                "liked_by": blog.get("liked_by", []),
                "published_at": blog.get("published_at") or (
                    datetime.now(timezone.utc).isoformat() if blog.get("status") == "published" else None
                ),
            }},
        )
    asyncio.create_task(_reminder_loop())


app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_URL, "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
