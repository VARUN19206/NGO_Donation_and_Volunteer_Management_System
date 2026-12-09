"""Module 9 tests: platform admin oversees only; campaign edits wait for approval; close with reason; graphs."""
import _env  # noqa: F401  (must be first)
import json
import os
import unittest

from test_module6 import ADMIN, DONOR, VOL_A, Base as Base6, png, sql  # noqa: E402
from test_module7 import CADMIN, PLATFORM, PREFIX as P7  # noqa: E402

PLATFORM_MAIL = PLATFORM


class Oversight(Base6):
    def setUp(self):
        super().setUp()
        self.cid = self.make_campaign()          # approved, owned by the campaign admin
        self.tid = self.make_task(self.cid, assigned=VOL_A)
        self.goal0 = int(self.live()["goal_amount"])

    def edit_form(self, **over):
        row = sql("SELECT * FROM campaigns WHERE campaign_id=%s", (self.cid,))[0]
        d = {"title": row["title"], "category": row["category"], "goal_amount": str(int(row["goal_amount"])),
             "description": row["description"], "status": row["status"], "location": row["location"],
             "city": row["city"], "contact_name": row["contact_name"], "contact_phone": row["contact_phone"],
             "registration_no": row["registration_no"]}
        d.update(over)
        return d

    def live(self):
        return sql("SELECT * FROM campaigns WHERE campaign_id=%s", (self.cid,))[0]

    def title(self):
        return self.live()["title"]

    def submit_edit(self, **over):
        self.login(ADMIN, "admin")
        data = self.edit_form(**over)
        return self.post(f"/manage/campaigns/{self.cid}/edit", data, token_from="/manage/campaigns",
                         content_type="multipart/form-data")

    # --- platform admin cannot create or edit
    def test_platform_admin_cannot_post_updates_or_touch_tasks(self):
        self.login(PLATFORM_MAIL, "admin")
        self.assertEqual(self.client.get(f"/manage/campaigns/{self.cid}/updates/new").status_code, 302)
        r = self.post(f"/manage/campaigns/{self.cid}/updates/new",
                      {"title": "Hello update", "description": "Spent the money on wells for the village."},
                      token_from="/manage/campaigns")
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM campaign_updates WHERE campaign_id=%s", (self.cid,))[0]["n"], 0)
        self.post("/manage/tasks/new", {"title": "Sneaky task", "campaign_id": str(self.cid), "location": "Somewhere, Town",
                  "description": "A task the platform admin should not create."}, token_from="/manage/tasks")
        self.assertEqual(sql("SELECT COUNT(*) AS n FROM tasks WHERE title='Sneaky task'")[0]["n"], 0)
        self.post(f"/manage/tasks/{self.tid}/edit", {"title": "Changed", "campaign_id": str(self.cid), "location": "Somewhere, Town",
                  "description": "A task the platform admin should not edit."}, token_from="/manage/tasks")
        self.assertEqual(sql("SELECT title FROM tasks WHERE task_id=%s", (self.tid,))[0]["title"], "Pack books")
        self.assertIn("Pack books", self.client.get("/manage/tasks").get_data(as_text=True))   # can still view

    def test_campaign_page_hides_edit_buttons_from_platform_admin(self):
        self.login(PLATFORM_MAIL, "admin")
        page = self.client.get(f"/campaigns/{self.cid}").get_data(as_text=True)
        self.assertNotIn("Edit campaign", page)
        self.assertNotIn("Post update", page)

    # --- close with a reason
    def test_platform_admin_closes_with_reason_and_owner_sees_it(self):
        self.login(PLATFORM_MAIL, "admin")
        page = self.client.get("/manage/campaigns").get_data(as_text=True)
        self.assertIn("Reason for closing", page)
        bad = self.post(f"/admin/campaigns/{self.cid}/close", {"reason": "no"}, token_from="/manage/campaigns")
        self.assertEqual(self.live()["status"], "active")
        self.post(f"/admin/campaigns/{self.cid}/close", {"reason": "Registration papers could not be verified."},
                  token_from="/manage/campaigns")
        row = self.live()
        self.assertEqual((row["status"], row["closed_reason"]), ("closed", "Registration papers could not be verified."))
        self.login(ADMIN, "admin")
        self.assertIn("Registration papers could not be verified.", self.client.get("/manage/campaigns").get_data(as_text=True))
        self.login(DONOR, "donor")
        self.assertIn("closed", self.client.get(f"/campaigns/{self.cid}/donate", follow_redirects=True).get_data(as_text=True).lower())

    def test_only_platform_admin_can_close(self):
        self.login(ADMIN, "admin")
        self.post(f"/admin/campaigns/{self.cid}/close", {"reason": "I want to close it myself"}, token_from="/manage/campaigns")
        self.assertEqual(self.live()["status"], "active")
        self.login(DONOR, "donor")
        self.post(f"/admin/campaigns/{self.cid}/close", {"reason": "A donor trying to close it"}, token_from="/campaigns")
        self.assertEqual(self.live()["status"], "active")

    # --- edits wait for approval
    def test_edit_goes_to_edits_tab_with_a_diff_and_can_be_approved(self):
        self.submit_edit(title="TEST M6 New Title", goal_amount="40000")
        self.assertEqual(self.title(), "TEST M6 Books")
        self.login(PLATFORM_MAIL, "admin")
        page = self.client.get("/admin/reviews?state=edits").get_data(as_text=True)
        self.assertIn("TEST M6 New Title", page)
        self.assertIn("Proposed", page)
        self.assertIn("40,000", page)
        self.post(f"/admin/campaigns/{self.cid}/approve", {"state": "edits"}, token_from="/admin/reviews?state=edits")
        row = self.live()
        self.assertEqual((row["title"], int(row["goal_amount"]), row["pending_edit"]), ("TEST M6 New Title", 40000, None))

    def test_rejecting_an_edit_keeps_old_details_and_shows_reason(self):
        self.submit_edit(title="TEST M6 Wrong Title")
        self.login(PLATFORM_MAIL, "admin")
        self.post(f"/admin/campaigns/{self.cid}/reject", {"reason": "Title does not match the registration.", "state": "edits"},
                  token_from="/admin/reviews?state=edits")
        row = self.live()
        self.assertEqual((row["title"], row["pending_edit"], row["approval_status"]), ("TEST M6 Books", None, "approved"))
        self.login(ADMIN, "admin")
        self.assertIn("Title does not match the registration.", self.client.get("/manage/campaigns").get_data(as_text=True))

    def test_second_edit_replaces_the_first_and_form_shows_waiting_changes(self):
        self.submit_edit(title="TEST M6 First Idea")
        self.submit_edit(title="TEST M6 Second Idea")
        self.assertIn("TEST M6 Second Idea", self.live()["pending_edit"])
        self.assertNotIn("TEST M6 First Idea", self.live()["pending_edit"])
        page = self.client.get(f"/manage/campaigns/{self.cid}/edit").get_data(as_text=True)
        self.assertIn("still waiting", page)
        self.assertIn("TEST M6 Second Idea", page)

    def test_edit_cannot_be_approved_below_amount_raised(self):
        self.submit_edit(goal_amount=str(max(1, self.goal0 - 3000)))
        self.donate_directly(self.cid, self.goal0)           # donations arrive while the edit waits
        self.login(PLATFORM_MAIL, "admin")
        self.post(f"/admin/campaigns/{self.cid}/approve", {"state": "edits"}, token_from="/admin/reviews?state=edits")
        row = self.live()
        self.assertEqual(int(row["goal_amount"]), self.goal0)
        self.assertIsNotNone(row["pending_edit"])

    def test_only_platform_admin_can_approve_an_edit(self):
        self.submit_edit(title="TEST M6 Self Approved")
        self.post(f"/admin/campaigns/{self.cid}/approve", {"state": "edits"}, token_from="/manage/campaigns")
        self.assertEqual(self.title(), "TEST M6 Books")

    def test_photo_change_applies_only_on_approval(self):
        self.login(ADMIN, "admin")
        data = self.edit_form()
        data["image"] = (png(), "new.png")
        self.post(f"/manage/campaigns/{self.cid}/edit", data, token_from="/manage/campaigns",
                  content_type="multipart/form-data")
        self.assertIsNone(self.live()["image_filename"])
        new_name = json.loads(self.live()["pending_edit"])["image"]
        self.assertTrue(new_name.endswith(".jpg"))
        self.login(PLATFORM_MAIL, "admin")
        self.assertIn("New photo", self.client.get("/admin/reviews?state=edits").get_data(as_text=True))
        self.post(f"/admin/campaigns/{self.cid}/approve", {"state": "edits"}, token_from="/admin/reviews?state=edits")
        self.assertEqual(self.live()["image_filename"], new_name)

    def test_closed_by_platform_admin_stays_closed_after_unrelated_edit_is_approved(self):
        self.login(PLATFORM_MAIL, "admin")
        self.post(f"/admin/campaigns/{self.cid}/close", {"reason": "Documents are under review."}, token_from="/manage/campaigns")
        self.submit_edit(status="closed", contact_name="New Contact")
        self.login(PLATFORM_MAIL, "admin")
        self.post(f"/admin/campaigns/{self.cid}/approve", {"state": "edits"}, token_from="/admin/reviews?state=edits")
        row = self.live()
        self.assertEqual((row["status"], row["closed_reason"], row["contact_name"]),
                         ("closed", "Documents are under review.", "New Contact"))

    # --- graphs
    def test_donation_records_show_graphs_for_platform_admin(self):
        self.donate_directly(self.cid, 700)
        self.donate_directly(self.cid, 300)
        self.login(PLATFORM_MAIL, "admin")
        page = self.client.get("/admin/donations").get_data(as_text=True)
        for part in ("Donations per day", "Amount per campaign", "Share by category", "bar-chart", "conic-gradient"):
            self.assertIn(part, page)
        one = self.client.get(f"/admin/donations?campaign={self.cid}").get_data(as_text=True)
        self.assertIn("Donations per day", one)
        self.assertNotIn("Share by category", one)

    def test_no_graphs_when_there_are_no_donations(self):
        self.login(PLATFORM_MAIL, "admin")
        page = self.client.get(f"/admin/donations?campaign={self.cid}").get_data(as_text=True)
        self.assertNotIn("Donations per day", page)
        self.assertIn("No donations yet", page)


if __name__ == "__main__":
    unittest.main()
