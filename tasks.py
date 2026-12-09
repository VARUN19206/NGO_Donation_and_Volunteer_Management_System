"""Module 4: volunteer tasks.

Admins create tasks (with a place) for a campaign and assign them to a volunteer, or leave them open.
A volunteer first answers Interested / Not interested, then starts the task, and finishes it by
uploading a photo as proof. A PDF certificate is made automatically when the task is completed.
"""
import re
import secrets
from datetime import date, datetime

from html import escape

from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   send_file, url_for)

import config
import db
import images
import mailer
from validators import place_matches, same_place
from auth import role_required
from campaigns import get_campaign, can_edit
from certificate import build_certificate

bp = Blueprint("tasks", __name__)

ADMIN_ROLES = ("campaign_admin", "platform_admin")

TASK_SELECT = (
    "SELECT t.task_id, t.campaign_id, t.title, t.description, t.due_date, t.assigned_to, t.interest, "
    "t.status, t.created_by, t.created_at, t.location AS task_location, t.proof_image, t.completed_at, "
    "t.certificate_no, c.title AS campaign_title, c.description AS campaign_description, c.category, "
    "c.goal_amount, c.created_by AS campaign_owner, c.status AS campaign_status, "
    "c.location AS campaign_location, c.city AS campaign_city, c.contact_name, c.contact_phone, "
    "v.full_name AS volunteer_name, v.email AS volunteer_email, "
    "(SELECT COUNT(DISTINCT d.donor_id) FROM donations d WHERE d.campaign_id = c.campaign_id) AS donor_count, "
    "COALESCE((SELECT SUM(d.amount) FROM donations d WHERE d.campaign_id = c.campaign_id), 0) AS raised "
    "FROM tasks t JOIN campaigns c ON c.campaign_id = t.campaign_id "
    "LEFT JOIN users v ON v.user_id = t.assigned_to ")

STATUS_ORDER = "FIELD(t.status, 'pending', 'in_progress', 'completed')"
SORT = f"ORDER BY {STATUS_ORDER}, t.due_date IS NULL, t.due_date, t.task_id DESC"


def get_task(task_id):
    return db.query_one(TASK_SELECT + "WHERE t.task_id = %s", (task_id,))


def can_manage(user, task):
    """Only the campaign admin who owns the campaign creates and edits its tasks. The platform admin only views."""
    return user["role"] == "campaign_admin" and task["campaign_owner"] == user["user_id"]


def form_options(user):
    """Campaigns this campaign admin may add tasks to, and the active volunteers."""
    campaigns = db.all_rows("SELECT campaign_id, title FROM campaigns WHERE created_by = %s ORDER BY title",
                            (user["user_id"],))
    volunteers = db.all_rows("SELECT user_id, full_name, email FROM users "
                             "WHERE role = 'volunteer' AND is_active = 1 ORDER BY full_name")
    return campaigns, volunteers


def validate_task(form, user, editing):
    title = " ".join(form.get("title", "").split())
    description = form.get("description", "").replace("\r\n", "\n").strip()
    due_text = form.get("due_date", "").strip()
    location = " ".join(form.get("location", "").split())
    errors = []
    if not 3 <= len(location) <= 200:
        errors.append("Enter the place of the task (3 to 200 characters), for example: Gandhi Bazaar, Shivamogga.")

    if not 3 <= len(title) <= 120:
        errors.append("Task title must be 3 to 120 characters.")
    if not 10 <= len(description) <= 1000:
        errors.append("Task description must be 10 to 1000 characters.")

    campaign = None
    try:
        campaign = get_campaign(int(form.get("campaign_id", "")))
    except ValueError:
        pass
    if campaign is None or not can_edit(user, campaign):
        errors.append("Choose one of your campaigns.")
        campaign = None

    volunteer = None
    if form.get("assigned_to", "").strip():
        try:
            volunteer = db.query_one("SELECT user_id, full_name, email FROM users WHERE user_id = %s "
                                     "AND role = 'volunteer' AND is_active = 1", (int(form.get("assigned_to", "")),))
        except ValueError:
            pass
        if volunteer is None:
            errors.append("Choose a valid volunteer, or leave it open for volunteers to choose.")

    due = None
    if due_text:
        try:
            due = datetime.strptime(due_text, "%Y-%m-%d").date()
        except ValueError:
            errors.append("Enter the due date as day-month-year using the date picker.")
        else:
            if not editing and due < date.today():
                errors.append("The due date cannot be in the past.")

    values = {"title": title, "description": description, "due_date": due_text, "location": location,
              "campaign_id": form.get("campaign_id", ""), "assigned_to": form.get("assigned_to", "")}
    return values, campaign, volunteer, due, errors


# ---------- email with all task details ----------

def send_task_email(volunteer, task_id, how):
    """Email the volunteer everything they need for a task. how: 'chose' or 'assigned'.
    Logged in email_log; a failed email never blocks the action."""
    task = get_task(task_id)
    link = f"{config.BASE_URL}/volunteer/tasks"
    intro = ("You have shown interest in this task. Thank you for volunteering!" if how == "chose"
             else "A campaign admin has assigned this task to you. Open My Tasks and tell us if you are interested.")
    due = task["due_date"].strftime("%d %b %Y") if task["due_date"] else "No due date"
    lines = [("Task", task["title"]), ("What to do", task["description"]),
             ("Campaign", task["campaign_title"]), ("Due date", due),
             ("Where", task["task_location"] or ", ".join(x for x in (task["campaign_location"], task["campaign_city"]) if x) or "Not given"),
             ("Contact person", task["contact_name"] or "Not given"),
             ("Contact phone", task["contact_phone"] or "Not given")]
    text = (f"Hello {volunteer['full_name']},\n\n{intro}\n\n"
            + "\n".join(f"{k}: {v}" for k, v in lines)
            + f"\n\nSee all your tasks: {link}\n\nCollege project demo.\n")
    rows = "".join(f"<tr><td style='padding:4px 12px 4px 0;color:#555;vertical-align:top'>{escape(k)}</td>"
                   f"<td style='padding:4px 0;white-space:pre-line'><strong>{escape(str(v))}</strong></td></tr>"
                   for k, v in lines)
    html = (f"<div style='font-family:Arial,sans-serif;max-width:560px'><h2 style='color:#0f2a52'>Your volunteer task</h2>"
            f"<p>Hello {escape(volunteer['full_name'])}, {escape(intro)}</p><table>{rows}</table>"
            f"<p><a href='{escape(link)}'>Open My Tasks</a></p>"
            f"<p style='color:#777;font-size:12px'>College project demo.</p></div>")
    status, err = mailer.send_one(volunteer["email"], f"Your volunteer task: {task['title']}", text, html)
    db.execute("INSERT INTO email_log (task_id, user_id, status, error, kind) VALUES (%s, %s, %s, %s, 'task')",
               (task_id, volunteer["user_id"], status, err))
    return status


# ---------- admin: manage tasks ----------

@bp.route("/manage/tasks")
@role_required(*ADMIN_ROLES)
def manage(user):
    if user["role"] == "platform_admin":
        rows = db.all_rows(TASK_SELECT + SORT)
    else:
        rows = db.all_rows(TASK_SELECT + "WHERE c.created_by = %s " + SORT, (user["user_id"],))
    return render_template("manage_tasks.html", user=user, tasks=rows, today=date.today(), proof_url="tasks.proof",
                           statuses=config.TASK_STATUSES, active_nav="tasks")


@bp.route("/manage/tasks/new", methods=["GET", "POST"])
@role_required("campaign_admin", message="Only campaign admins can create tasks. The platform admin can view them.")
def create(user):
    campaigns, volunteers = form_options(user)
    if request.method == "POST":
        values, campaign, volunteer, due, errors = validate_task(request.form, user, editing=False)
        if not errors:
            task_id = db.execute(
                "INSERT INTO tasks (campaign_id, title, description, location, due_date, assigned_to, created_by) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (campaign["campaign_id"], values["title"], values["description"], values["location"], due,
                 volunteer["user_id"] if volunteer else None, user["user_id"]))
            if volunteer:
                send_task_email(volunteer, task_id, "assigned")
                flash("Task created and assigned. The volunteer was emailed and can say Interested or Not interested.", "success")
            else:
                flash("Task created and left open. Volunteers can now choose it.", "success")
            return redirect(url_for("tasks.manage"))
        for e in errors:
            flash(e, "error")
        return render_template("task_form.html", user=user, form=values, editing=False,
                               campaigns=campaigns, volunteers=volunteers, today=date.today(),
                               task=None, active_nav="tasks"), 400
    return render_template("task_form.html", user=user, form={}, editing=False, campaigns=campaigns,
                           volunteers=volunteers, today=date.today(), task=None, active_nav="tasks")


@bp.route("/manage/tasks/<int:task_id>/edit", methods=["GET", "POST"])
@role_required("campaign_admin", message="Only the campaign admin can edit tasks. The platform admin can view them.")
def edit(user, task_id):
    task = get_task(task_id)
    if task is None:
        abort(404)
    if not can_manage(user, task):
        flash("You can only edit tasks of campaigns that you created.", "error")
        return redirect(url_for("tasks.manage"))
    campaigns, volunteers = form_options(user)

    if request.method == "POST":
        form = request.form.to_dict()
        if task["status"] == "completed":                 # a completed task keeps its volunteer
            form["assigned_to"] = str(task["assigned_to"])
        values, campaign, volunteer, due, errors = validate_task(form, user, editing=True)
        if not errors:
            changed_volunteer = (volunteer["user_id"] if volunteer else None) != task["assigned_to"]
            if changed_volunteer:        # a new volunteer starts again: the task goes back to "waiting for answer"
                db.execute(
                    "UPDATE tasks SET campaign_id = %s, title = %s, description = %s, location = %s, due_date = %s, "
                    "assigned_to = %s, interest = 'offered', status = 'pending' WHERE task_id = %s",
                    (campaign["campaign_id"], values["title"], values["description"], values["location"], due,
                     volunteer["user_id"] if volunteer else None, task_id))
                if volunteer:
                    send_task_email(volunteer, task_id, "assigned")
            else:
                db.execute(
                    "UPDATE tasks SET campaign_id = %s, title = %s, description = %s, location = %s, due_date = %s "
                    "WHERE task_id = %s",
                    (campaign["campaign_id"], values["title"], values["description"], values["location"], due, task_id))
            flash("Task updated.", "success")
            return redirect(url_for("tasks.manage"))
        for e in errors:
            flash(e, "error")
        return render_template("task_form.html", user=user, form=values, editing=True,
                               campaigns=campaigns, volunteers=volunteers, today=date.today(),
                               task=task, active_nav="tasks"), 400

    form = {"title": task["title"], "description": task["description"],
            "due_date": task["due_date"].isoformat() if task["due_date"] else "",
            "location": task["task_location"] or task["campaign_location"] or "",
            "campaign_id": str(task["campaign_id"]), "assigned_to": str(task["assigned_to"] or "")}
    return render_template("task_form.html", user=user, form=form, editing=True, campaigns=campaigns,
                           volunteers=volunteers, today=date.today(), task=task, active_nav="tasks")


# ---------- volunteer: available tasks, my tasks ----------

def with_distance(rows, user):
    """Adds row['near'] and row['place'].

    near is True when the volunteer's city appears in the task's place (text match, not a map distance).
    A task without its own place falls back to the campaign's city."""
    for r in rows:
        r["place"] = r["task_location"] or r["campaign_location"] or ""
        if r["task_location"]:
            r["near"] = place_matches(user.get("city"), r["task_location"])
        else:
            r["near"] = same_place(user.get("city"), r["campaign_city"])
    return rows


@bp.route("/volunteer/available")
@role_required("volunteer")
def available(user):
    rows = db.all_rows(TASK_SELECT + "WHERE t.assigned_to IS NULL AND t.status = 'pending' "
                       "AND c.status = 'active' AND c.approval_status = 'approved' "
                       "AND t.task_id NOT IN (SELECT task_id FROM task_declines WHERE user_id = %s) " + SORT,
                       (user["user_id"],))
    rows = with_distance(list(rows), user)
    only_near = request.args.get("near") == "1"
    total = len(rows)
    if only_near:
        rows = [r for r in rows if r["near"]]
    rows.sort(key=lambda r: not r["near"])          # tasks near the volunteer first, order otherwise kept
    near_count = sum(1 for r in rows if r["near"])
    return render_template("available_tasks.html", user=user, tasks=rows, total=total, only_near=only_near,
                           near_count=near_count, today=date.today(), active_nav="available")


@bp.route("/volunteer/tasks/<int:task_id>/claim", methods=["POST"])
@role_required("volunteer")
def claim(user, task_id):
    # "Interested" on an open task. One UPDATE decides who gets it, so two volunteers can never both take it.
    with db.get_db().cursor() as cur:
        cur.execute("UPDATE tasks SET assigned_to = %s, interest = 'interested' WHERE task_id = %s "
                    "AND assigned_to IS NULL AND status = 'pending' AND campaign_id IN "
                    "(SELECT campaign_id FROM campaigns WHERE status = 'active' AND approval_status = 'approved')",
                    (user["user_id"], task_id))
        won = cur.rowcount == 1
    if not won:
        flash("Sorry, this task is no longer available.", "error")
        return redirect(url_for("tasks.available"))
    status = send_task_email(user, task_id, "chose")
    note = ("We emailed you the full details." if status != "failed"
            else "The email could not be sent, but all details are shown below.")
    flash(f"Thank you for your interest. {note}", "success")
    return redirect(url_for("tasks.mine"))


@bp.route("/volunteer/tasks/<int:task_id>/decline", methods=["POST"])
@role_required("volunteer")
def decline(user, task_id):
    """'Not interested' in an open task: it is hidden from this volunteer only."""
    open_task = db.query_one("SELECT task_id FROM tasks WHERE task_id = %s AND assigned_to IS NULL", (task_id,))
    if open_task is None:
        abort(404)
    db.execute("INSERT IGNORE INTO task_declines (task_id, user_id) VALUES (%s, %s)", (task_id, user["user_id"]))
    flash("Okay, we will not show this task to you again.", "success")
    return redirect(url_for("tasks.available"))


@bp.route("/volunteer/tasks/<int:task_id>/release", methods=["POST"])
@role_required("volunteer")
def release(user, task_id):
    """'Not interested' in an assigned task (or giving back one that is not started)."""
    with db.get_db().cursor() as cur:
        cur.execute("UPDATE tasks SET assigned_to = NULL, interest = 'offered' WHERE task_id = %s "
                    "AND assigned_to = %s AND status = 'pending'", (task_id, user["user_id"]))
        done = cur.rowcount == 1
        if done:
            cur.execute("INSERT IGNORE INTO task_declines (task_id, user_id) VALUES (%s, %s)",
                        (task_id, user["user_id"]))
    flash("Task given back. Other volunteers can choose it now." if done
          else "Only a task that you have not started can be given back.", "success" if done else "error")
    return redirect(url_for("tasks.mine"))


@bp.route("/volunteer/tasks")
@role_required("volunteer")
def mine(user):
    rows = with_distance(list(db.all_rows(TASK_SELECT + "WHERE t.assigned_to = %s " + SORT, (user["user_id"],))), user)
    groups = {"offered": [r for r in rows if r["status"] == "pending" and r["interest"] == "offered"],
              "pending": [r for r in rows if r["status"] == "pending" and r["interest"] == "interested"],
              "in_progress": [r for r in rows if r["status"] == "in_progress"],
              "completed": [r for r in rows if r["status"] == "completed"]}
    return render_template("volunteer_tasks.html", user=user, groups=groups, total=len(rows),
                           today=date.today(), statuses=config.TASK_STATUSES, active_nav="tasks")


def my_task_or_404(user, task_id):
    task = get_task(task_id)
    if task is None or task["assigned_to"] != user["user_id"]:
        abort(404)
    return task


@bp.route("/volunteer/tasks/<int:task_id>/interested", methods=["POST"])
@role_required("volunteer")
def interested(user, task_id):
    my_task_or_404(user, task_id)
    with db.get_db().cursor() as cur:
        cur.execute("UPDATE tasks SET interest = 'interested' WHERE task_id = %s AND assigned_to = %s "
                    "AND status = 'pending'", (task_id, user["user_id"]))
    flash("Great! The full details of the campaign and your task are shown below.", "success")
    return redirect(url_for("tasks.mine") + f"#task-{task_id}")


@bp.route("/volunteer/tasks/<int:task_id>/start", methods=["POST"])
@role_required("volunteer")
def start(user, task_id):
    my_task_or_404(user, task_id)
    with db.get_db().cursor() as cur:
        cur.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = %s AND assigned_to = %s "
                    "AND status = 'pending' AND interest = 'interested'", (task_id, user["user_id"]))
        ok = cur.rowcount == 1
    flash("Task started." if ok else "Say Interested first, then start the task.", "success" if ok else "error")
    return redirect(url_for("tasks.mine") + f"#task-{task_id}")


PROOF_DIR = "proofs"


def certificate_path(task):
    return config.UPLOAD_DIR / "certificates" / f"{task['certificate_no']}.pdf"


def write_certificate(task, volunteer_name):
    path = certificate_path(task)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_certificate(task, volunteer_name))
    return path


@bp.route("/volunteer/tasks/<int:task_id>/complete", methods=["POST"])
@role_required("volunteer")
def complete(user, task_id):
    task = my_task_or_404(user, task_id)
    back = redirect(url_for("tasks.mine") + f"#task-{task_id}")
    if task["status"] != "in_progress":
        flash("Only a task that is in progress can be completed.", "error")
        return back
    photo = request.files.get("proof")
    if photo is None or not photo.filename:
        flash("Upload a photo of the completed work to mark this task as completed.", "error")
        return back
    try:
        data = images.process_photo(photo)
    except images.PhotoError as exc:
        flash(str(exc), "error")
        return back
    folder = config.UPLOAD_DIR / PROOF_DIR
    folder.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16) + ".jpg"
    now = datetime.now().replace(microsecond=0)
    number = f"NGO-VC-{now:%Y}-{task_id:05d}"
    with db.get_db().cursor() as cur:
        cur.execute("UPDATE tasks SET status = 'completed', proof_image = %s, completed_at = %s, "
                    "certificate_no = %s WHERE task_id = %s AND assigned_to = %s AND status = 'in_progress'",
                    (name, now, number, task_id, user["user_id"]))
        done = cur.rowcount == 1
    if not done:
        flash("Only a task that is in progress can be completed.", "error")
        return back
    (folder / name).write_bytes(data)
    write_certificate(get_task(task_id), user["full_name"])
    flash("Task completed. Your certificate is ready to download.", "success")
    return back


@bp.route("/volunteer/tasks/<int:task_id>/certificate")
@role_required("volunteer")
def certificate(user, task_id):
    task = my_task_or_404(user, task_id)
    if task["status"] != "completed":
        flash("The certificate is made when you complete the task with a photo.", "error")
        return redirect(url_for("tasks.mine"))
    path = certificate_path(task)
    if not path.exists():
        write_certificate(task, user["full_name"])
    return send_file(path, mimetype="application/pdf", as_attachment=True,
                     download_name=f"certificate-{task['certificate_no']}.pdf")


@bp.route("/tasks/<int:task_id>/proof")
@role_required("volunteer", *ADMIN_ROLES)
def proof(user, task_id):
    """The completion photo: only the volunteer, the campaign's admin and the platform admin may open it."""
    task = get_task(task_id)
    if task is None or not task["proof_image"] or not re.match(images.NAME_RE, task["proof_image"]):
        abort(404)
    allowed = (task["assigned_to"] == user["user_id"] or user["role"] == "platform_admin"
               or (user["role"] == "campaign_admin" and task["campaign_owner"] == user["user_id"]))
    if not allowed:
        abort(404)
    return send_file(config.UPLOAD_DIR / PROOF_DIR / task["proof_image"], mimetype="image/jpeg")
