"""Tests for: campaign photo, goal-edit rule, volunteer task choosing, profile photo, forgot password (OTP)."""
import _env  # noqa: F401  (temp upload/outbox folders; must be first)
import email
import email.policy
import io
import os
import re
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402
from app import create_app  # noqa: E402

PASSWORD = "Demo@1234"
ADMIN = "campaign.admin@example.com"
VOL_A, VOL_B, DONOR, RESETTER = "vola@t.example", "volb@t.example", "donor6@t.example", "reset6@t.example"
EMAILS = (VOL_A, VOL_B, DONOR, RESETTER)
PREFIX = "TEST M6"


def sql(statement, params=()):
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(statement, params or None)
            return cur.fetchall()
    finally:
        conn.close()


def png(color="red", size=(300, 200)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    buf.seek(0)
    return buf


def outbox_for(address):
    """Newest saved email to this address, as an email object (or None)."""
    folder = config.OUTBOX_DIR
    if not folder.exists():
        return None
    files = sorted(folder.glob("*.eml"), key=lambda p: p.stat().st_mtime)
    for path in reversed(files):
        msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        if msg["To"] == address:
            return msg
    return None


def body_text(msg):
    return msg.get_body(preferencelist=("plain",)).get_content()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "test" not in os.environ["DB_NAME"]:
            raise RuntimeError("Tests must run on a database whose name contains 'test'.")

    def setUp(self):
        self.cleanup()
        h = generate_password_hash(PASSWORD, method="pbkdf2:sha256")
        for name, mail, role in (("Vol A", VOL_A, "volunteer"), ("Vol B", VOL_B, "volunteer"),
                                 ("Donor Six", DONOR, "donor"), ("Reset Six", RESETTER, "donor")):
            sql("INSERT INTO users (full_name, email, password_hash, role) VALUES (%s,%s,%s,%s)", (name, mail, h, role))
        self.client = create_app().test_client()

    def tearDown(self):
        self.cleanup()

    def cleanup(self):
        cids = f"(SELECT campaign_id FROM (SELECT campaign_id FROM campaigns WHERE title LIKE '{PREFIX}%') x)"
        users = "(SELECT user_id FROM (SELECT user_id FROM users WHERE email IN (%s,%s,%s,%s)) x)"
        sql(f"DELETE FROM email_log WHERE task_id IN (SELECT task_id FROM tasks WHERE campaign_id IN {cids})")
        sql(f"DELETE FROM email_log WHERE user_id IN {users}", EMAILS)
        sql(f"DELETE FROM password_resets WHERE user_id IN {users}", EMAILS)
        sql(f"DELETE FROM tasks WHERE campaign_id IN {cids}")
        sql(f"DELETE FROM donations WHERE campaign_id IN {cids}")
        sql(f"DELETE FROM campaigns WHERE title LIKE '{PREFIX}%'")
        sql("DELETE FROM users WHERE email IN (%s,%s,%s,%s)", EMAILS)

    # helpers
    def token(self, path="/login"):
        for page in (path, "/dashboard"):
            html = self.client.get(page, follow_redirects=True).get_data(as_text=True)
            found = re.search(r'name="csrf_token" value="([^"]+)"', html)
            if found:
                return found.group(1)
        raise AssertionError("no CSRF token")

    def login(self, mail, tab, password=PASSWORD):
        self.client = create_app().test_client()
        return self.client.post("/login", data={"email": mail, "password": password, "role": tab,
                                                "csrf_token": self.token("/login")})

    def post(self, path, data=None, token_from=None, **kw):
        data = dict(data or {})
        data["csrf_token"] = self.token(token_from or path)
        return self.client.post(path, data=data, **kw)

    def campaign_data(self, **over):
        d = {"title": f"{PREFIX} Books", "category": "education", "goal_amount": "4000", "status": "active",
             "description": "Books and uniforms for children of the village school.",
             "location": "Govt School Ground, Vidyanagar", "city": "Shivamogga",
             "contact_name": "Ravi Kumar", "contact_phone": "9876543210", "registration_no": "KA/NGO/2020/1234"}
        d.update(over)
        return d

    def make_campaign(self, **over):
        self.login(ADMIN, "admin")
        r = self.post("/manage/campaigns/new", self.campaign_data(**over), content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:300])
        self.approve_all()
        title = over.get("title", f"{PREFIX} Books")
        return sql("SELECT campaign_id FROM campaigns WHERE title=%s", (title,))[0]["campaign_id"]

    def approve_all(self):
        sql("UPDATE campaigns SET approval_status='approved' WHERE title LIKE %s", (PREFIX + "%",))

    def donate_directly(self, cid, amount):
        donor = sql("SELECT user_id FROM users WHERE email=%s", (DONOR,))[0]["user_id"]
        sql("INSERT INTO donations (campaign_id, donor_id, amount, transaction_ref) VALUES (%s,%s,%s,%s)",
            (cid, donor, amount, "TEST-M6" + os.urandom(4).hex().upper()[:8]))

    def make_task(self, cid, assigned=None, title="Pack books"):
        a = sql("SELECT user_id FROM users WHERE email=%s", (assigned,))[0]["user_id"] if assigned else None
        admin = sql("SELECT user_id FROM users WHERE email=%s", (ADMIN,))[0]["user_id"]
        sql("INSERT INTO tasks (campaign_id, title, description, assigned_to, created_by) VALUES (%s,%s,%s,%s,%s)",
            (cid, title, "Pack and label the books for the school.", a, admin))
        return sql("SELECT task_id FROM tasks WHERE campaign_id=%s AND title=%s", (cid, title))[0]["task_id"]

    def owner(self, task_id):
        return sql("SELECT u.email FROM tasks t LEFT JOIN users u ON u.user_id=t.assigned_to WHERE t.task_id=%s",
                   (task_id,))[0]["email"]


class CampaignPhotoAndGoal(Base):
    def test_photo_upload_is_saved_and_shown(self):
        self.login(ADMIN, "admin")
        data = self.campaign_data()
        data["image"] = (png(), "logo.png")
        r = self.post("/manage/campaigns/new", data, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        self.approve_all()
        row = sql("SELECT campaign_id, image_filename FROM campaigns WHERE title=%s", (data["title"],))[0]
        self.assertRegex(row["image_filename"], r"^[0-9a-f]{32}\.jpg$")
        self.assertTrue((config.UPLOAD_DIR / row["image_filename"]).exists())
        for page in ("/campaigns", f"/campaigns/{row['campaign_id']}"):
            self.assertIn(f"/uploads/{row['image_filename']}", self.client.get(page).get_data(as_text=True))
        served = self.client.get(f"/uploads/{row['image_filename']}")
        self.assertEqual((served.status_code, served.mimetype), (200, "image/jpeg"))

    def test_no_photo_uses_icon(self):
        cid = self.make_campaign()
        self.assertIsNone(sql("SELECT image_filename FROM campaigns WHERE campaign_id=%s", (cid,))[0]["image_filename"])
        page = self.client.get(f"/campaigns/{cid}").get_data(as_text=True)
        self.assertNotIn("/uploads/", page)
        self.assertIn("detail-banner", page)

    def test_fake_image_rejected(self):
        self.login(ADMIN, "admin")
        data = self.campaign_data()
        data["image"] = (io.BytesIO(b"this is not a picture"), "evil.png")
        r = self.post("/manage/campaigns/new", data, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM campaigns WHERE title=%s", (data["title"],))[0]["n"], 0)

    def test_replace_and_remove_photo_delete_old_file(self):
        self.login(ADMIN, "admin")
        data = self.campaign_data()
        data["image"] = (png("red"), "a.png")
        self.post("/manage/campaigns/new", data, content_type="multipart/form-data")
        cid = sql("SELECT campaign_id FROM campaigns WHERE title=%s", (data["title"],))[0]["campaign_id"]
        first = sql("SELECT image_filename FROM campaigns WHERE campaign_id=%s", (cid,))[0]["image_filename"]
        edit = f"/manage/campaigns/{cid}/edit"
        data2 = self.campaign_data(); data2["image"] = (png("blue"), "b.png")
        self.assertEqual(self.post(edit, data2, content_type="multipart/form-data").status_code, 302)
        second = sql("SELECT image_filename FROM campaigns WHERE campaign_id=%s", (cid,))[0]["image_filename"]
        self.assertNotEqual(first, second)
        self.assertFalse((config.UPLOAD_DIR / first).exists())
        data3 = self.campaign_data(remove_image="1")
        self.assertEqual(self.post(edit, data3, content_type="multipart/form-data").status_code, 302)
        self.assertIsNone(sql("SELECT image_filename FROM campaigns WHERE campaign_id=%s", (cid,))[0]["image_filename"])
        self.assertFalse((config.UPLOAD_DIR / second).exists())

    def test_edit_without_new_photo_keeps_old(self):
        self.login(ADMIN, "admin")
        data = self.campaign_data(); data["image"] = (png(), "a.png")
        self.post("/manage/campaigns/new", data, content_type="multipart/form-data")
        cid = sql("SELECT campaign_id FROM campaigns WHERE title=%s", (data["title"],))[0]["campaign_id"]
        before = sql("SELECT image_filename FROM campaigns WHERE campaign_id=%s", (cid,))[0]["image_filename"]
        self.post(f"/manage/campaigns/{cid}/edit", self.campaign_data(goal_amount="5000"), content_type="multipart/form-data")
        after = sql("SELECT image_filename FROM campaigns WHERE campaign_id=%s", (cid,))[0]["image_filename"]
        self.assertEqual(before, after)

    def test_goal_cannot_go_below_collected(self):
        cid = self.make_campaign(goal_amount="4000")
        self.donate_directly(cid, 3500)
        edit = f"/manage/campaigns/{cid}/edit"
        r = self.post(edit, self.campaign_data(goal_amount="1000"), content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)
        page = r.get_data(as_text=True)
        self.assertIn("cannot be less than the amount already collected", page)
        self.assertIn("₹3,500", page)
        self.assertEqual(int(sql("SELECT goal_amount FROM campaigns WHERE campaign_id=%s", (cid,))[0]["goal_amount"]), 4000)

    def test_goal_equal_to_or_above_collected_is_allowed(self):
        cid = self.make_campaign(goal_amount="4000")
        self.donate_directly(cid, 3500)
        edit = f"/manage/campaigns/{cid}/edit"
        self.assertEqual(self.post(edit, self.campaign_data(goal_amount="3500"), content_type="multipart/form-data").status_code, 302)
        self.assertEqual(self.post(edit, self.campaign_data(goal_amount="9000"), content_type="multipart/form-data").status_code, 302)
        self.assertEqual(self.post(edit, self.campaign_data(goal_amount="3499.99"), content_type="multipart/form-data").status_code, 400)

    def test_edit_page_shows_collected_amount(self):
        cid = self.make_campaign(goal_amount="4000")
        self.donate_directly(cid, 3500)
        self.assertIn("Already collected: ₹3,500", self.client.get(f"/manage/campaigns/{cid}/edit").get_data(as_text=True))

    def test_location_and_contact_are_required_and_checked(self):
        self.login(ADMIN, "admin")
        for over in (dict(location=""), dict(location="abc"), dict(city=""), dict(city="12345"),
                     dict(contact_name=""), dict(contact_phone=""), dict(contact_phone="12345"),
                     dict(contact_phone="5876543210"), dict(contact_phone="98765abcde")):
            r = self.post("/manage/campaigns/new", self.campaign_data(**over), content_type="multipart/form-data")
            self.assertEqual(r.status_code, 400, over)

    def test_detail_page_shows_location_and_contact(self):
        cid = self.make_campaign()
        page = self.client.get(f"/campaigns/{cid}").get_data(as_text=True)
        self.assertIn("Govt School Ground, Vidyanagar", page)
        self.assertIn("Ravi Kumar", page)
        self.assertIn("9876543210", page)


class VolunteerTasks(Base):
    def setUp(self):
        super().setUp()
        self.cid = self.make_campaign()
        self.tid = self.make_task(self.cid)

    def test_open_task_listed_for_volunteers_only(self):
        self.login(VOL_A, "volunteer")
        self.assertIn("Pack books", self.client.get("/volunteer/available").get_data(as_text=True))
        self.assertNotIn("Pack books", self.client.get("/volunteer/tasks").get_data(as_text=True))
        self.login(DONOR, "donor")
        self.assertEqual(self.client.get("/volunteer/available").status_code, 302)

    def test_choose_task_assigns_and_emails_full_details(self):
        self.login(VOL_A, "volunteer")
        r = self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/volunteer/available")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.owner(self.tid), VOL_A)
        mine = self.client.get("/volunteer/tasks").get_data(as_text=True)
        for text in ("Govt School Ground, Vidyanagar", "Ravi Kumar", "9876543210", "Shivamogga"):
            self.assertIn(text, mine)
        mail = outbox_for(VOL_A)
        self.assertIsNotNone(mail)
        text = body_text(mail)
        for part in ("Pack books", "Govt School Ground, Vidyanagar", "Shivamogga", "Ravi Kumar", "9876543210", self_title(self)):
            self.assertIn(part, text)
        log = sql("SELECT kind, status FROM email_log WHERE task_id=%s", (self.tid,))
        self.assertEqual([(x["kind"], x["status"]) for x in log], [("task", "saved")])

    def test_two_volunteers_cannot_take_the_same_task(self):
        self.login(VOL_A, "volunteer")
        self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/volunteer/available")
        self.login(VOL_B, "volunteer")
        before = len(list(config.OUTBOX_DIR.glob("*.eml")))
        r = self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/volunteer/available", follow_redirects=True)
        self.assertIn("no longer available", r.get_data(as_text=True))
        self.assertEqual(self.owner(self.tid), VOL_A)
        self.assertEqual(len(list(config.OUTBOX_DIR.glob("*.eml"))), before)       # no email for the loser

    def test_donor_cannot_choose_a_task(self):
        self.login(DONOR, "donor")
        self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/donor")
        self.assertIsNone(self.owner(self.tid))

    def test_closed_campaign_task_not_available(self):
        sql("UPDATE campaigns SET status='closed' WHERE campaign_id=%s", (self.cid,))
        self.login(VOL_A, "volunteer")
        self.assertNotIn("Pack books", self.client.get("/volunteer/available").get_data(as_text=True))
        self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/volunteer/available")
        self.assertIsNone(self.owner(self.tid))

    def test_near_you_uses_city(self):
        far = self.make_task(self.cid, title="Far task")
        sql("UPDATE campaigns SET city='Mysuru' WHERE campaign_id=%s", (self.cid,))
        self.login(ADMIN, "admin")
        self.post("/manage/campaigns/new", self.campaign_data(title=f"{PREFIX} Mysuru Camp", city="Mysuru"),
                  content_type="multipart/form-data")
        # first campaign is now Mysuru; make a second Shivamogga one
        self.post("/manage/campaigns/new", self.campaign_data(title=f"{PREFIX} Local Camp", city="Shivamogga"),
                  content_type="multipart/form-data")
        self.approve_all()
        local = sql("SELECT campaign_id FROM campaigns WHERE title=%s", (f"{PREFIX} Local Camp",))[0]["campaign_id"]
        self.make_task(local, title="Local task")
        sql("UPDATE users SET city='  shivamogga ' WHERE email=%s", (VOL_A,))
        self.login(VOL_A, "volunteer")
        page = self.client.get("/volunteer/available").get_data(as_text=True)
        self.assertLess(page.index("Local task"), page.index("Far task"))     # near first
        self.assertEqual(page.count("Near you"), 1)
        only = self.client.get("/volunteer/available?near=1").get_data(as_text=True)
        self.assertIn("Local task", only)
        self.assertNotIn("Far task", only)

    def test_give_back_only_before_starting(self):
        self.login(VOL_A, "volunteer")
        self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/volunteer/available")
        self.post(f"/volunteer/tasks/{self.tid}/release", token_from="/volunteer/tasks")
        self.assertIsNone(self.owner(self.tid))
        self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/volunteer/available")
        self.post(f"/volunteer/tasks/{self.tid}/start", token_from="/volunteer/tasks")
        self.post(f"/volunteer/tasks/{self.tid}/release", token_from="/volunteer/tasks")
        self.assertEqual(self.owner(self.tid), VOL_A)

    def test_cannot_release_someone_elses_task(self):
        self.login(VOL_A, "volunteer")
        self.post(f"/volunteer/tasks/{self.tid}/claim", token_from="/volunteer/available")
        self.login(VOL_B, "volunteer")
        self.post(f"/volunteer/tasks/{self.tid}/release", token_from="/volunteer/available")
        self.assertEqual(self.owner(self.tid), VOL_A)

    def test_admin_can_leave_task_open_or_assign_with_email(self):
        self.login(ADMIN, "admin")
        base = {"title": "Distribute notebooks", "campaign_id": str(self.cid), "location": "School Road, Shivamogga",
                "description": "Hand out notebooks to every child."}
        self.assertEqual(self.post("/manage/tasks/new", base).status_code, 302)
        row = sql("SELECT assigned_to FROM tasks WHERE title='Distribute notebooks'")[0]
        self.assertIsNone(row["assigned_to"])
        vol = sql("SELECT user_id FROM users WHERE email=%s", (VOL_B,))[0]["user_id"]
        r = self.post("/manage/tasks/new", dict(base, title="Collect uniforms", assigned_to=str(vol)))
        self.assertEqual(r.status_code, 302)
        text = body_text(outbox_for(VOL_B))
        self.assertIn("Collect uniforms", text)
        self.assertIn("9876543210", text)
        self.assertIn("assigned this task", text)

    def test_task_needs_a_place_and_manage_page_shows_open(self):
        self.login(ADMIN, "admin")
        r = self.post("/manage/tasks/new", {"title": "No place task", "campaign_id": str(self.cid),
                      "description": "Pack and label the books for the school."})
        self.assertEqual(r.status_code, 400)
        page = self.client.get("/manage/tasks").get_data(as_text=True)
        self.assertIn("Open", page)
        self.assertIn("Place", page)


def self_title(case):
    return "Vol A"


class ProfileTests(Base):
    def test_save_profile_and_validation(self):
        self.login(VOL_A, "volunteer")
        ok = self.post("/profile", {"full_name": "Vol Alpha", "phone": "98765 43210", "city": "Shivamogga"},
                       content_type="multipart/form-data")
        self.assertEqual(ok.status_code, 302)
        row = sql("SELECT full_name, phone, city FROM users WHERE email=%s", (VOL_A,))[0]
        self.assertEqual((row["full_name"], row["phone"], row["city"]), ("Vol Alpha", "9876543210", "Shivamogga"))
        for bad in ({"phone": "123"}, {"city": "99"}, {"full_name": "1"}):
            data = {"full_name": "Vol Alpha", "phone": "", "city": ""}
            data.update(bad)
            self.assertEqual(self.post("/profile", data, content_type="multipart/form-data").status_code, 400, bad)

    def test_photo_is_optional_square_and_removable(self):
        self.login(DONOR, "donor")
        self.assertEqual(self.post("/profile", {"full_name": "Donor Six"}, content_type="multipart/form-data").status_code, 302)
        self.assertIsNone(sql("SELECT photo_filename FROM users WHERE email=%s", (DONOR,))[0]["photo_filename"])
        r = self.post("/profile", {"full_name": "Donor Six", "photo": (png(size=(800, 300)), "me.png")},
                      content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        name = sql("SELECT photo_filename FROM users WHERE email=%s", (DONOR,))[0]["photo_filename"]
        self.assertEqual(Image.open(config.UPLOAD_DIR / name).size, (400, 400))
        self.assertIn(f"/uploads/{name}", self.client.get("/donor").get_data(as_text=True))   # avatar in sidebar
        r = self.post("/profile", {"full_name": "Donor Six", "remove_photo": "1"}, content_type="multipart/form-data")
        self.assertIsNone(sql("SELECT photo_filename FROM users WHERE email=%s", (DONOR,))[0]["photo_filename"])
        self.assertFalse((config.UPLOAD_DIR / name).exists())

    def test_bad_photo_rejected(self):
        self.login(DONOR, "donor")
        r = self.post("/profile", {"full_name": "Donor Six", "photo": (io.BytesIO(b"nope"), "x.png")},
                      content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)

    def test_profile_requires_login(self):
        self.assertEqual(self.client.get("/profile").status_code, 302)


class ForgotPassword(Base):
    def ask(self, mail=RESETTER):
        return self.post("/forgot-password", {"email": mail})

    def code(self, mail=RESETTER):
        found = re.search(r"code is: (\d{6})", body_text(outbox_for(mail)))
        return found.group(1)

    def reset(self, otp, password="NewPass123", confirm=None):
        return self.post("/reset-password", {"otp": otp, "password": password,
                                             "confirm_password": confirm or password}, token_from="/reset-password")

    def uid(self, mail=RESETTER):
        return sql("SELECT user_id FROM users WHERE email=%s", (mail,))[0]["user_id"]

    def test_login_page_links_to_forgot_password(self):
        self.assertIn("/forgot-password", self.client.get("/login").get_data(as_text=True))

    def test_full_reset_flow(self):
        r = self.ask()
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/reset-password"))
        otp = self.code()
        row = sql("SELECT otp_hash FROM password_resets WHERE user_id=%s", (self.uid(),))[0]
        self.assertEqual(len(row["otp_hash"]), 64)
        self.assertNotIn(otp, row["otp_hash"])
        self.assertEqual(sql("SELECT kind FROM email_log WHERE user_id=%s", (self.uid(),))[0]["kind"], "otp")
        self.assertEqual(self.reset(otp).status_code, 302)
        self.assertEqual(self.login(RESETTER, "donor", "NewPass123").status_code, 302)
        self.assertEqual(self.login(RESETTER, "donor", PASSWORD).status_code, 401)

    def test_code_works_once_only(self):
        self.ask(); otp = self.code()
        self.assertEqual(self.reset(otp).status_code, 302)
        self.client = create_app().test_client()
        self.ask()                                      # session needed for reset page
        self.assertEqual(self.reset(otp, "Another123").status_code, 400)

    def test_wrong_code_rejected_and_attempts_limited(self):
        self.ask(); otp = self.code()
        wrong = "000000" if otp != "000000" else "111111"
        for _ in range(config.OTP_MAX_ATTEMPTS):
            r = self.reset(wrong)
            self.assertEqual(r.status_code, 400)
        self.assertEqual(self.reset(otp).status_code, 400)           # correct code now refused
        self.assertEqual(self.login(RESETTER, "donor", PASSWORD).status_code, 302)   # password unchanged

    def test_expired_code_rejected(self):
        self.ask(); otp = self.code()
        sql("UPDATE password_resets SET expires_at=%s WHERE user_id=%s", (datetime.utcnow() - timedelta(minutes=1), self.uid()))
        self.assertEqual(self.reset(otp).status_code, 400)

    def test_unknown_email_gets_same_answer_and_no_mail(self):
        r = self.ask("nobody@t.example")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/reset-password"))
        self.assertIsNone(outbox_for("nobody@t.example"))
        self.assertEqual(self.reset("123456").status_code, 400)

    def test_deactivated_user_gets_no_code(self):
        sql("UPDATE users SET is_active=0 WHERE email=%s", (RESETTER,))
        self.ask()
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM password_resets WHERE user_id=%s", (self.uid(),))[0]["n"], 0)

    def test_resend_wait(self):
        self.ask(); self.ask()
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM password_resets WHERE user_id=%s", (self.uid(),))[0]["n"], 1)
        # after the wait a new code replaces the old one
        sql("UPDATE password_resets SET expires_at=%s WHERE user_id=%s",
            (datetime.utcnow() + timedelta(minutes=config.OTP_TTL_MINUTES) - timedelta(seconds=config.OTP_RESEND_SECONDS + 5), self.uid()))
        self.ask()
        rows = sql("SELECT used FROM password_resets WHERE user_id=%s ORDER BY reset_id", (self.uid(),))
        self.assertEqual([r["used"] for r in rows], [1, 0])

    def test_weak_password_does_not_use_attempt(self):
        self.ask(); otp = self.code()
        self.assertEqual(self.reset(otp, "short").status_code, 400)
        self.assertEqual(self.reset(otp, "Password1", "Password2").status_code, 400)
        self.assertEqual(sql("SELECT attempts FROM password_resets WHERE user_id=%s", (self.uid(),))[0]["attempts"], 0)
        self.assertEqual(self.reset(otp).status_code, 302)

    def test_reset_page_needs_a_started_request(self):
        r = self.client.get("/reset-password")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/forgot-password"))

    def test_csrf_enforced(self):
        self.assertEqual(self.client.post("/forgot-password", data={"email": RESETTER}).status_code, 400)


class FreshInstallSchema(unittest.TestCase):
    def test_schema_creates_new_columns_and_tables(self):
        cols = {(r["TABLE_NAME"], r["COLUMN_NAME"]) for r in sql(
            "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()")}
        for pair in (("users", "phone"), ("users", "city"), ("users", "photo_filename"),
                     ("campaigns", "image_filename"), ("campaigns", "location"), ("campaigns", "city"),
                     ("campaigns", "contact_name"), ("campaigns", "contact_phone"), ("tasks", "assigned_to"),
                     ("email_log", "task_id"), ("email_log", "kind"), ("password_resets", "otp_hash")):
            self.assertIn(pair, cols)
        nullable = sql("SELECT IS_NULLABLE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
                       "AND TABLE_NAME='tasks' AND COLUMN_NAME='assigned_to'")[0]["IS_NULLABLE"]
        self.assertEqual(nullable, "YES")


if __name__ == "__main__":
    unittest.main()
