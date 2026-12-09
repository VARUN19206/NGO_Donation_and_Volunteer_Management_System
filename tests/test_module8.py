"""Module 8 tests: task place, near-you order, Interested / Not interested, proof photo, PDF certificate."""
import _env  # noqa: F401  (must be first)
import os
import unittest

os.environ.setdefault("DB_NAME", "ngo_donation_test")

from test_module6 import ADMIN, PREFIX, VOL_A, VOL_B, DONOR, Base, png, sql  # noqa: E402


class TaskFlow(Base):
    def setUp(self):
        super().setUp()
        self.cid = self.make_campaign()
        self.tid = self.make_task(self.cid, assigned=VOL_A)             # given to Vol A by the admin
        sql("UPDATE tasks SET location=%s WHERE task_id=%s", ("Gandhi Bazaar, Shivamogga", self.tid))
        self.login(VOL_A, "volunteer")

    def row(self):
        return sql("SELECT * FROM tasks WHERE task_id=%s", (self.tid,))[0]

    def act(self, action, data=None, **kw):
        return self.post(f"/volunteer/tasks/{self.tid}/{action}", data, token_from="/volunteer/tasks", **kw)

    def to_in_progress(self):
        self.act("interested")
        self.act("start")

    def complete(self, file=None):
        data = {"proof": file} if file else {}
        return self.act("complete", data, content_type="multipart/form-data")

    # --- admin side
    def test_admin_saves_place_and_sees_it_listed(self):
        self.login(ADMIN, "admin")
        r = self.post("/manage/tasks/new", {"title": "Clean the hall", "campaign_id": str(self.cid),
                      "description": "Sweep and arrange chairs.", "location": "Town Hall, Shivamogga"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(sql("SELECT location FROM tasks WHERE title='Clean the hall'")[0]["location"],
                         "Town Hall, Shivamogga")
        self.assertIn("Town Hall, Shivamogga", self.client.get("/manage/tasks").get_data(as_text=True))

    def test_place_is_required_and_length_checked(self):
        self.login(ADMIN, "admin")
        base = {"title": "Clean the hall", "campaign_id": str(self.cid), "description": "Sweep and arrange chairs."}
        for place in ("", "ab", "x" * 201):
            self.assertEqual(self.post("/manage/tasks/new", dict(base, location=place)).status_code, 400, place)

    # --- near you, using the task's own place
    def test_available_tasks_near_the_volunteer_come_first(self):
        far = self.make_task(self.cid, title="Far one")
        near = self.make_task(self.cid, title="Near one")
        sql("UPDATE tasks SET location='Hebbal, Bengaluru' WHERE task_id=%s", (far,))
        sql("UPDATE tasks SET location='Vinoba Nagar, Shivamogga' WHERE task_id=%s", (near,))
        sql("UPDATE users SET city='Shivamogga' WHERE email=%s", (VOL_B,))
        self.login(VOL_B, "volunteer")
        page = self.client.get("/volunteer/available").get_data(as_text=True)
        self.assertLess(page.index("Near one"), page.index("Far one"))
        self.assertIn("Other places", page)
        self.assertEqual(page.count("Near you"), 1)
        only = self.client.get("/volunteer/available?near=1").get_data(as_text=True)
        self.assertIn("Near one", only)
        self.assertNotIn("Far one", only)

    def test_city_must_match_whole_word(self):
        t = self.make_task(self.cid, title="Odd place")
        sql("UPDATE tasks SET location='Shivamoggaville Road' WHERE task_id=%s", (t,))
        sql("UPDATE users SET city='Shivamogga' WHERE email=%s", (VOL_B,))
        self.login(VOL_B, "volunteer")
        self.assertEqual(self.client.get("/volunteer/available?near=1").get_data(as_text=True).count("Odd place"), 0)

    def test_not_interested_hides_open_task_for_that_volunteer_only(self):
        open_id = self.make_task(self.cid, title="Open job")
        self.login(VOL_B, "volunteer")
        self.post(f"/volunteer/tasks/{open_id}/decline", token_from="/volunteer/available")
        self.assertNotIn("Open job", self.client.get("/volunteer/available").get_data(as_text=True))
        self.assertIsNone(sql("SELECT assigned_to FROM tasks WHERE task_id=%s", (open_id,))[0]["assigned_to"])
        self.login(VOL_A, "volunteer")
        self.assertIn("Open job", self.client.get("/volunteer/available").get_data(as_text=True))

    def test_interested_on_open_task_takes_it_with_interest_set(self):
        open_id = self.make_task(self.cid, title="Open job")
        self.login(VOL_B, "volunteer")
        self.post(f"/volunteer/tasks/{open_id}/claim", token_from="/volunteer/available")
        row = sql("SELECT interest, status FROM tasks WHERE task_id=%s", (open_id,))[0]
        self.assertEqual((row["interest"], row["status"]), ("interested", "pending"))

    # --- Interested / Not interested on an assigned task
    def test_assigned_task_first_asks_interested_or_not(self):
        page = self.client.get("/volunteer/tasks").get_data(as_text=True)
        self.assertIn("Waiting for your answer", page)
        self.assertIn("Not interested", page)
        self.assertNotIn("Start task", page)
        self.assertNotIn("contributed", page)                 # full details only after Interested
        self.assertEqual(self.act("start").status_code, 302)   # cannot skip the answer
        self.assertEqual(self.row()["status"], "pending")

    def test_interested_shows_campaign_details_and_donor_count(self):
        self.donate_directly(self.cid, 500)
        self.donate_directly(self.cid, 250)
        self.act("interested")
        self.assertEqual(self.row()["interest"], "interested")
        page = self.client.get("/volunteer/tasks").get_data(as_text=True)
        self.assertIn("Start task", page)
        self.assertIn("<strong>1</strong> donor contributed", page)      # one donor, two donations
        self.assertIn("Ravi Kumar", page)
        self.assertIn("Books and uniforms for children", page)

    def test_not_interested_gives_task_back_and_hides_it(self):
        self.act("release")
        self.assertIsNone(self.row()["assigned_to"])
        self.assertNotIn("Pack books", self.client.get("/volunteer/available").get_data(as_text=True))

    def test_admin_reassigning_resets_the_answer(self):
        self.act("interested")
        vol_b = sql("SELECT user_id FROM users WHERE email=%s", (VOL_B,))[0]["user_id"]
        self.login(ADMIN, "admin")
        r = self.post(f"/manage/tasks/{self.tid}/edit", {"title": "Pack books", "campaign_id": str(self.cid),
                      "description": "Pack and label the books for the school.", "location": "Gandhi Bazaar, Shivamogga",
                      "assigned_to": str(vol_b)})
        self.assertEqual(r.status_code, 302)
        row = self.row()
        self.assertEqual((row["assigned_to"], row["interest"], row["status"]), (vol_b, "offered", "pending"))

    # --- completing with a photo, then the certificate
    def test_cannot_complete_without_a_photo_or_before_starting(self):
        self.assertEqual(self.complete((png(), "p.png")).status_code, 302)     # not started yet
        self.assertEqual(self.row()["status"], "pending")
        self.to_in_progress()
        self.complete()                                                         # no photo
        self.assertEqual(self.row()["status"], "in_progress")
        self.complete((__import__("io").BytesIO(b"not an image"), "x.png"))     # not a picture
        self.assertEqual(self.row()["status"], "in_progress")

    def test_complete_with_photo_makes_a_pdf_certificate(self):
        self.to_in_progress()
        r = self.complete((png(), "work.png"))
        self.assertEqual(r.status_code, 302)
        row = self.row()
        self.assertEqual(row["status"], "completed")
        self.assertTrue(row["proof_image"] and row["completed_at"])
        self.assertRegex(row["certificate_no"], r"^NGO-VC-\d{4}-\d{5}$")
        pdf = self.client.get(f"/volunteer/tasks/{self.tid}/certificate")
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.mimetype, "application/pdf")
        body = pdf.get_data()
        self.assertTrue(body.startswith(b"%PDF"))
        for part in (b"Certificate of Volunteering", b"Vol A", b"Pack books", row["certificate_no"].encode()):
            self.assertIn(part, body)
        self.assertIn("Download certificate", self.client.get("/volunteer/tasks").get_data(as_text=True))

    def test_completed_task_cannot_be_completed_again(self):
        self.to_in_progress()
        self.complete((png(), "a.png"))
        first = self.row()["proof_image"]
        self.complete((png("blue"), "b.png"))
        self.assertEqual(self.row()["proof_image"], first)

    def test_certificate_only_after_completion_and_only_for_owner(self):
        self.to_in_progress()
        self.assertEqual(self.client.get(f"/volunteer/tasks/{self.tid}/certificate").status_code, 302)
        self.complete((png(), "a.png"))
        self.login(VOL_B, "volunteer")
        self.assertEqual(self.client.get(f"/volunteer/tasks/{self.tid}/certificate").status_code, 404)
        self.login(DONOR, "donor")
        self.assertNotEqual(self.client.get(f"/volunteer/tasks/{self.tid}/certificate").status_code, 200)

    def test_proof_photo_is_private(self):
        self.to_in_progress()
        self.complete((png(), "a.png"))
        url = f"/tasks/{self.tid}/proof"
        self.assertEqual(self.client.get(url).status_code, 200)               # the volunteer
        self.login(ADMIN, "admin")
        self.assertEqual(self.client.get(url).status_code, 200)               # the campaign admin
        self.assertIn("View proof", self.client.get("/manage/tasks").get_data(as_text=True))
        self.login(VOL_B, "volunteer")
        self.assertEqual(self.client.get(url).status_code, 404)               # another volunteer
        self.login(DONOR, "donor")
        self.assertNotEqual(self.client.get(url).status_code, 200)
        self.client.get("/logout")
        self.assertNotEqual(self.client.get(url).status_code, 200)             # not logged in

    def test_admin_cannot_complete_by_editing_and_completed_task_keeps_volunteer(self):
        self.to_in_progress()
        self.complete((png(), "a.png"))
        self.login(ADMIN, "admin")
        vol_b = sql("SELECT user_id FROM users WHERE email=%s", (VOL_B,))[0]["user_id"]
        self.post(f"/manage/tasks/{self.tid}/edit", {"title": "Pack books v2", "campaign_id": str(self.cid),
                  "description": "Pack and label the books for the school.", "location": "Gandhi Bazaar, Shivamogga",
                  "assigned_to": str(vol_b), "status": "pending"})
        row = self.row()
        self.assertEqual((row["status"], row["title"]), ("completed", "Pack books v2"))
        self.assertNotEqual(row["assigned_to"], vol_b)


if __name__ == "__main__":
    unittest.main()
