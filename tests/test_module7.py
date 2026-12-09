"""Tests for: platform admin adds campaign admins, campaign approval, formatted Excel and CSV downloads."""
import _env  # noqa: F401
import io
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from openpyxl import load_workbook  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

import db  # noqa: E402
from app import create_app  # noqa: E402

PASSWORD = "Demo@1234"
PLATFORM = "platform.admin@example.com"
CADMIN = "campaign.admin@example.com"
NEW_ADMIN, DONOR = "newadmin7@t.example", "donor7@t.example"
PREFIX = "TEST M7"


def sql(statement, params=()):
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(statement, params or None)
            return cur.fetchall()
    finally:
        conn.close()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "test" not in os.environ["DB_NAME"]:
            raise RuntimeError("Tests must run on a database whose name contains 'test'.")

    def setUp(self):
        self.cleanup()
        sql("INSERT INTO users (full_name, email, password_hash, role) VALUES ('Donor Seven', %s, %s, 'donor')",
            (DONOR, generate_password_hash(PASSWORD, method="pbkdf2:sha256")))
        self.client = create_app().test_client()

    def tearDown(self):
        self.cleanup()

    def cleanup(self):
        cids = f"(SELECT campaign_id FROM (SELECT campaign_id FROM campaigns WHERE title LIKE '{PREFIX}%') x)"
        sql(f"DELETE FROM donations WHERE campaign_id IN {cids}")
        sql(f"DELETE FROM campaigns WHERE title LIKE '{PREFIX}%'")
        sql("DELETE FROM users WHERE email IN (%s,%s)", (NEW_ADMIN, DONOR))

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

    def form(self, **over):
        d = {"title": f"{PREFIX} Clinic", "category": "health", "goal_amount": "5000",
             "description": "Free health check-up camp for the village families.",
             "location": "Community Hall, Gandhi Bazaar", "city": "Shivamogga", "contact_name": "Asha",
             "contact_phone": "9876543210", "registration_no": "KA/NGO/2021/777"}
        d.update(over)
        return d

    def submit_as_campaign_admin(self, **over):
        self.login(CADMIN, "admin")
        r = self.post("/manage/campaigns/new", self.form(**over), content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        return sql("SELECT campaign_id FROM campaigns WHERE title=%s", (over.get("title", f"{PREFIX} Clinic"),))[0]["campaign_id"]

    def state(self, cid):
        return sql("SELECT approval_status, review_note FROM campaigns WHERE campaign_id=%s", (cid,))[0]


class Approval(Base):
    def test_new_campaign_by_campaign_admin_waits_and_is_hidden(self):
        cid = self.submit_as_campaign_admin()
        self.assertEqual(self.state(cid)["approval_status"], "pending")
        public = create_app().test_client()
        self.assertNotIn(PREFIX, public.get("/campaigns").get_data(as_text=True))
        self.assertNotIn(PREFIX, public.get("/").get_data(as_text=True))
        self.assertEqual(public.get(f"/campaigns/{cid}").status_code, 404)
        owner_page = self.client.get(f"/campaigns/{cid}")
        self.assertEqual(owner_page.status_code, 200)
        self.assertIn("waiting for the platform admin", owner_page.get_data(as_text=True))
        self.assertIn("Waiting for approval", self.client.get("/manage/campaigns").get_data(as_text=True))

    def test_donations_blocked_until_approved(self):
        cid = self.submit_as_campaign_admin()
        self.login(DONOR, "donor")
        self.assertEqual(self.client.get(f"/campaigns/{cid}/donate").status_code, 404)

    def test_platform_admin_cannot_create_a_campaign(self):
        self.login(PLATFORM, "admin")
        self.post("/manage/campaigns/new", self.form(title=f"{PREFIX} Own"), content_type="multipart/form-data")
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM campaigns WHERE title=%s", (f"{PREFIX} Own",))[0]["n"], 0)

    def test_registration_number_required(self):
        self.login(CADMIN, "admin")
        for bad in ("", "ab", "<script>"):
            r = self.post("/manage/campaigns/new", self.form(registration_no=bad), content_type="multipart/form-data")
            self.assertEqual(r.status_code, 400, bad)

    def test_approve_makes_it_public(self):
        cid = self.submit_as_campaign_admin()
        self.login(PLATFORM, "admin")
        page = self.client.get("/admin/reviews").get_data(as_text=True)
        self.assertIn(f"{PREFIX} Clinic", page)
        self.assertIn("KA/NGO/2021/777", page)
        r = self.post(f"/admin/campaigns/{cid}/approve", token_from="/admin/reviews")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.state(cid)["approval_status"], "approved")
        self.assertIn(f"{PREFIX} Clinic", create_app().test_client().get("/campaigns").get_data(as_text=True))
        self.login(DONOR, "donor")
        self.assertEqual(self.client.get(f"/campaigns/{cid}/donate").status_code, 200)

    def test_reject_needs_reason_and_stays_hidden(self):
        cid = self.submit_as_campaign_admin()
        self.login(PLATFORM, "admin")
        self.post(f"/admin/campaigns/{cid}/reject", {"reason": "no"}, token_from="/admin/reviews")
        self.assertEqual(self.state(cid)["approval_status"], "pending")
        self.post(f"/admin/campaigns/{cid}/reject", {"reason": "Registration number cannot be verified"},
                  token_from="/admin/reviews")
        st = self.state(cid)
        self.assertEqual((st["approval_status"], st["review_note"]), ("rejected", "Registration number cannot be verified"))
        self.assertNotIn(PREFIX, create_app().test_client().get("/campaigns").get_data(as_text=True))
        self.login(CADMIN, "admin")
        self.assertIn("Registration number cannot be verified", self.client.get("/manage/campaigns").get_data(as_text=True))

    def test_resubmit_after_rejection_goes_back_to_pending(self):
        cid = self.submit_as_campaign_admin()
        sql("UPDATE campaigns SET approval_status='rejected', review_note='Fix the details' WHERE campaign_id=%s", (cid,))
        self.login(CADMIN, "admin")
        r = self.post(f"/manage/campaigns/{cid}/edit", self.form(status="active"), content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        st = self.state(cid)
        self.assertEqual((st["approval_status"], st["review_note"]), ("pending", None))

    def test_edit_of_a_live_campaign_changes_nothing_until_approved(self):
        cid = self.submit_as_campaign_admin()
        sql("UPDATE campaigns SET approval_status='approved' WHERE campaign_id=%s", (cid,))
        self.login(CADMIN, "admin")
        self.post(f"/manage/campaigns/{cid}/edit", self.form(goal_amount="9000", registration_no="OTHER/555"),
                  content_type="multipart/form-data")
        row = sql("SELECT approval_status, goal_amount, registration_no, pending_edit FROM campaigns WHERE campaign_id=%s", (cid,))[0]
        self.assertEqual((row["approval_status"], int(row["goal_amount"]), row["registration_no"]),
                         ("approved", 5000, "KA/NGO/2021/777"))
        self.assertIsNotNone(row["pending_edit"])
        public = create_app().test_client()
        self.assertEqual(public.get(f"/campaigns/{cid}").status_code, 200)         # still live with the old details
        self.assertIn("Edit waiting for approval", self.client.get("/manage/campaigns").get_data(as_text=True))

    def test_only_platform_admin_can_review(self):
        cid = self.submit_as_campaign_admin()
        self.assertEqual(self.client.get("/admin/reviews").status_code, 302)
        self.post(f"/admin/campaigns/{cid}/approve", token_from="/manage/campaigns")
        self.assertEqual(self.state(cid)["approval_status"], "pending")
        self.login(DONOR, "donor")
        self.post(f"/admin/campaigns/{cid}/approve", token_from="/donor")
        self.assertEqual(self.state(cid)["approval_status"], "pending")

    def test_existing_campaigns_default_to_approved(self):
        n = sql("SELECT COUNT(*) AS n FROM campaigns WHERE title IN ('Education Support','Food Distribution','Medical Camp') "
                "AND approval_status <> 'approved'")[0]["n"]
        self.assertEqual(n, 0)


class AddCampaignAdmin(Base):
    def data(self, **over):
        d = {"full_name": "New Admin", "email": NEW_ADMIN, "password": "Admin@1234", "confirm_password": "Admin@1234"}
        d.update(over)
        return d

    def test_platform_admin_creates_campaign_admin_who_can_log_in(self):
        self.login(PLATFORM, "admin")
        self.assertIn("Add Campaign Admin", self.client.get("/admin/users").get_data(as_text=True))
        r = self.post("/admin/users/new", self.data())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(sql("SELECT role FROM users WHERE email=%s", (NEW_ADMIN,))[0]["role"], "campaign_admin")
        self.assertEqual(self.login(NEW_ADMIN, "admin", "Admin@1234").status_code, 302)
        self.assertIn("Manage Campaigns", self.client.get("/dashboard", follow_redirects=True).get_data(as_text=True))

    def test_validation_and_duplicates(self):
        self.login(PLATFORM, "admin")
        for bad in (dict(full_name="1"), dict(email="nope"), dict(password="short", confirm_password="short"),
                    dict(confirm_password="Different1"), dict(email=CADMIN)):
            self.assertEqual(self.post("/admin/users/new", self.data(**bad)).status_code, 400, bad)
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM users WHERE email=%s", (NEW_ADMIN,))[0]["n"], 0)

    def test_other_roles_cannot_use_it(self):
        self.login(CADMIN, "admin")
        self.assertEqual(self.client.get("/admin/users/new").status_code, 302)
        self.post("/admin/users/new", self.data(), token_from="/manage/campaigns")
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM users WHERE email=%s", (NEW_ADMIN,))[0]["n"], 0)

    def test_public_registration_still_cannot_make_admins(self):
        c = create_app().test_client()
        html = c.get("/register").get_data(as_text=True)
        tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
        c.post("/register", data={"csrf_token": tok, "full_name": "Sneaky", "email": NEW_ADMIN, "role": "campaign_admin",
                                  "password": "Admin@1234", "confirm_password": "Admin@1234"})
        rows = sql("SELECT role FROM users WHERE email=%s", (NEW_ADMIN,))
        self.assertTrue(not rows or rows[0]["role"] != "campaign_admin")


class Downloads(Base):
    def seed(self, title):
        cid = sql("SELECT created_by FROM campaigns LIMIT 1")[0]["created_by"]
        sql("INSERT INTO campaigns (title, description, category, goal_amount, created_by, approval_status) "
            "VALUES (%s, 'Description for a test campaign', 'other', 5000, %s, 'approved')", (title, cid))
        camp = sql("SELECT campaign_id FROM campaigns WHERE title=%s", (title,))[0]["campaign_id"]
        donor = sql("SELECT user_id FROM users WHERE email=%s", (DONOR,))[0]["user_id"]
        sql("INSERT INTO donations (campaign_id, donor_id, amount, transaction_ref) VALUES (%s,%s,1250.50,'TEST-M7AAAAAAAA')",
            (camp, donor))

    def test_excel_is_formatted(self):
        self.seed(f"{PREFIX} =cmd")
        self.login(PLATFORM, "admin")
        r = self.client.get("/admin/donations.xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r.mimetype)
        ws = load_workbook(io.BytesIO(r.data)).active
        self.assertEqual(ws["A2"].value, "Donation Records")
        headers = [c.value for c in ws[5]]
        self.assertEqual(headers, ["Date", "Campaign", "Donor", "Donor email", "Amount (INR)", "Test reference"])
        self.assertEqual(ws["A5"].fill.fgColor.rgb[-6:], "1F6FEB")
        self.assertEqual(ws.freeze_panes, "A6")
        row = [r_ for r_ in ws.iter_rows(min_row=6, values_only=True) if r_[1] and r_[1].startswith(f"{PREFIX} ")][0]
        self.assertEqual(row[1], f"{PREFIX} =cmd")
        self.assertEqual(float(row[4]), 1250.5)
        cell = [c for rr in ws.iter_rows(min_row=6) for c in rr if c.value == f"{PREFIX} =cmd"][0]
        self.assertEqual(cell.data_type, "s")                      # text, not a formula
        self.assertEqual(ws["E6"].number_format, '"₹"#,##0.00')
        last = ws.max_row
        self.assertEqual(ws.cell(row=last, column=1).value, "Total")
        self.assertTrue(str(ws.cell(row=last, column=5).value).startswith("=SUM("))

    def test_report_excel_and_csv_have_clean_layout(self):
        self.seed(f"{PREFIX} Report")
        self.login(PLATFORM, "admin")
        r = self.client.get("/admin/reports.xlsx")
        ws = load_workbook(io.BytesIO(r.data)).active
        self.assertEqual([c.value for c in ws[5]][:4], ["Campaign", "Status", "Goal (INR)", "Raised (INR, test)"])
        csv_r = self.client.get("/admin/reports.csv")
        self.assertTrue(csv_r.data.startswith(b"\xef\xbb\xbfCampaign,Status,Goal (INR)"))
        self.assertIn(f"{PREFIX} Report,Active,5000.00,1250.50,1,0,0", csv_r.get_data(as_text=True))

    def test_downloads_scoped_and_protected(self):
        self.assertEqual(self.client.get("/admin/donations.xlsx").status_code, 302)
        self.login(DONOR, "donor")
        self.assertEqual(self.client.get("/admin/reports.xlsx").status_code, 302)


if __name__ == "__main__":
    unittest.main()
