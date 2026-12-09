"""Module 2: home page, campaign list and details, and campaign management for admins."""
import json
import re
from decimal import Decimal

from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   url_for)

import config
import db
import images
from validators import clean_city, clean_phone
from auth import current_user, role_required

bp = Blueprint("campaigns", __name__)

ADMIN_ROLES = ("campaign_admin", "platform_admin")
GOAL_RE = re.compile(r"^\d{1,9}(\.\d{1,2})?$")
MAX_GOAL = Decimal("100000000")          # 10 crore


def inr(value):
    """Format a number as Indian rupees, e.g. 150000 -> ₹1,50,000."""
    d = Decimal(value)
    whole = str(int(d))
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    paise = int((d - int(d)) * 100)
    return "₹" + whole + (f".{paise:02d}" if paise else "")


def percent(raised, goal):
    """Progress bar value, 0 to 100."""
    goal = Decimal(goal)
    if goal <= 0:
        return 0
    return int(min(Decimal(100), Decimal(raised) * 100 / goal))


# ---------- helpers ----------

CAMPAIGN_SELECT = (
    "SELECT c.campaign_id, c.title, c.description, c.category, c.goal_amount, "
    "c.status, c.created_by, c.created_at, c.image_filename, c.location, c.city, "
    "c.contact_name, c.contact_phone, c.registration_no, c.approval_status, c.review_note, "
    "c.pending_edit, c.closed_reason, "
    "u.full_name AS organiser, u.email AS organiser_email, "
    "COALESCE((SELECT SUM(d.amount) FROM donations d "
    "WHERE d.campaign_id = c.campaign_id), 0) AS raised "
    "FROM campaigns c JOIN users u ON u.user_id = c.created_by ")


def get_campaign(campaign_id):
    return db.query_one(CAMPAIGN_SELECT + "WHERE c.campaign_id = %s", (campaign_id,))


def can_edit(user, campaign):
    """Only the campaign admin who created the campaign may edit it or post updates.
    The platform admin oversees: views, approves or rejects, and can close a campaign."""
    if not user:
        return False
    return user["role"] == "campaign_admin" and campaign["created_by"] == user["user_id"]


REG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 /\-.]{3,59}$")


def validate_campaign(form, editing, raised=None):
    title = " ".join(form.get("title", "").split())
    description = form.get("description", "").replace("\r\n", "\n").strip()
    category = form.get("category", "")
    goal_text = form.get("goal_amount", "").replace(",", "").strip()
    status = form.get("status", "active") if editing else "active"
    location = " ".join(form.get("location", "").split())
    city = clean_city(form.get("city", ""))
    contact_name = " ".join(form.get("contact_name", "").split())
    phone = clean_phone(form.get("contact_phone", ""))
    registration_no = " ".join(form.get("registration_no", "").split())
    errors = []

    if not 3 <= len(title) <= 120:
        errors.append("Title must be 3 to 120 characters.")
    if not 20 <= len(description) <= 2000:
        errors.append("Description must be 20 to 2000 characters.")
    if category not in config.CATEGORIES:
        errors.append("Choose a category.")
    goal = None
    if not GOAL_RE.match(goal_text) or not (Decimal("1") <= Decimal(goal_text) <= MAX_GOAL):
        errors.append("Goal amount must be a number from 1 to 10,00,00,000 (up to 2 decimals).")
    else:
        goal = Decimal(goal_text)
        if raised is not None and goal < raised:
            errors.append(f"The goal cannot be less than the amount already collected ({inr(raised)}). "
                          f"Please enter {inr(raised)} or more.")
            goal = None
    if status not in config.CAMPAIGN_STATUSES:
        errors.append("Choose a valid status.")
    if not 5 <= len(location) <= 200:
        errors.append("Location must be 5 to 200 characters (the place where volunteers should go).")
    if city is None:
        errors.append("Enter the city or town of the campaign (letters only).")
    if not 2 <= len(contact_name) <= 80:
        errors.append("Contact person name must be 2 to 80 characters.")
    if phone is None:
        errors.append("Enter a valid contact phone number (10 digits, for example 9876543210).")
    if not REG_RE.match(registration_no):
        errors.append("Enter the NGO / trust registration number (4 to 60 letters, numbers, / - .).")

    values = {"title": title, "description": description, "category": category,
              "goal_amount": goal_text, "status": status, "location": location,
              "city": form.get("city", "").strip(), "contact_name": contact_name,
              "contact_phone": form.get("contact_phone", "").strip(), "registration_no": registration_no}
    clean = {"registration_no": registration_no, "location": location, "city": city, "contact_name": contact_name, "contact_phone": phone}
    return values, goal, clean, errors


def read_image_upload():
    """Returns (jpeg_bytes_or_None, error_or_None) for the optional campaign photo."""
    upload = request.files.get("image")
    if not upload or not upload.filename:
        return None, None
    try:
        return images.process_photo(upload), None
    except images.PhotoError as exc:
        return None, str(exc)


# ---------- public pages ----------

@bp.route("/")
def home():
    featured = db.all_rows(CAMPAIGN_SELECT +
                           "WHERE c.status = 'active' AND c.approval_status = 'approved' ORDER BY c.created_at DESC, c.campaign_id DESC")
    stats = {
        "campaigns": db.query_one("SELECT COUNT(*) AS n FROM campaigns WHERE status = 'active' AND approval_status = 'approved'")["n"],
        "donors": db.query_one("SELECT COUNT(*) AS n FROM users WHERE role = 'donor' AND is_active = 1")["n"],
        "volunteers": db.query_one("SELECT COUNT(*) AS n FROM users WHERE role = 'volunteer' AND is_active = 1")["n"],
        "donations": db.query_one("SELECT COUNT(*) AS n FROM donations")["n"],
    }
    return render_template("home.html", featured=featured, stats=stats, active_nav="home")


@bp.route("/campaigns")
def listing():
    rows = db.all_rows(CAMPAIGN_SELECT +
                       "WHERE c.status = 'active' AND c.approval_status = 'approved' ORDER BY c.created_at DESC, c.campaign_id DESC")
    return render_template("campaigns.html", campaigns=rows, active_nav="campaigns")


@bp.route("/campaigns/<int:campaign_id>")
def detail(campaign_id):
    campaign = get_campaign(campaign_id)
    viewer = current_user()
    if campaign is None or (campaign["approval_status"] != "approved" and not can_edit(viewer, campaign)):
        abort(404)                      # a campaign waiting for approval is visible only to its owner and the platform admin
    from updates import updates_for
    return render_template("campaign_detail.html", c=campaign, updates=updates_for(campaign_id),
                           can_edit=can_edit(current_user(), campaign),
                           active_nav="campaigns")


# ---------- management (campaign admin / platform admin) ----------

@bp.route("/manage/campaigns")
@role_required(*ADMIN_ROLES)
def manage(user):
    if user["role"] == "platform_admin":
        rows = db.all_rows(CAMPAIGN_SELECT + "ORDER BY c.created_at DESC, c.campaign_id DESC")
    else:
        rows = db.all_rows(CAMPAIGN_SELECT + "WHERE c.created_by = %s "
                           "ORDER BY c.created_at DESC, c.campaign_id DESC", (user["user_id"],))
    return render_template("manage_campaigns.html", user=user, campaigns=rows,
                           active_nav="campaigns")


@bp.route("/manage/campaigns/new", methods=["GET", "POST"])
@role_required("campaign_admin", message="Only campaign admins can create campaigns. The platform admin approves them.")
def create(user):
    if request.method == "POST":
        values, goal, clean, errors = validate_campaign(request.form, editing=False)
        photo, photo_error = read_image_upload()
        if photo_error:
            errors.append(photo_error)
        if not errors:
            filename = images.save_bytes(photo) if photo else None
            approval = "pending"
            db.execute(
                "INSERT INTO campaigns (title, description, category, goal_amount, image_filename, location, "
                "city, contact_name, contact_phone, registration_no, approval_status, created_by) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (values["title"], values["description"], values["category"], goal, filename,
                 clean["location"], clean["city"], clean["contact_name"], clean["contact_phone"],
                 clean["registration_no"], approval, user["user_id"]))
            flash("Campaign submitted. It will appear on the website after the platform admin approves it.", "success")
            return redirect(url_for("campaigns.manage"))
        for e in errors:
            flash(e, "error")
        return render_template("campaign_form.html", user=user, form=values, editing=False,
                               active_nav="campaigns"), 400
    return render_template("campaign_form.html", user=user, editing=False, active_nav="campaigns",
                           form={"category": "education", "status": "active"})


@bp.route("/manage/campaigns/<int:campaign_id>/edit", methods=["GET", "POST"])
@role_required("campaign_admin", message="Only the campaign admin can edit a campaign. The platform admin approves the changes.")
def edit(user, campaign_id):
    campaign = get_campaign(campaign_id)
    if campaign is None:
        abort(404)
    if not can_edit(user, campaign):
        flash("You can only edit campaigns that you created.", "error")
        return redirect(url_for("campaigns.manage"))

    if request.method == "POST":
        values, goal, clean, errors = validate_campaign(request.form, editing=True, raised=campaign["raised"])
        photo, photo_error = read_image_upload()
        if photo_error:
            errors.append(photo_error)
        if not errors:
            old_image = campaign["image_filename"]
            pending = json.loads(campaign["pending_edit"]) if campaign["pending_edit"] else None
            if campaign["approval_status"] == "approved":
                # A live campaign keeps showing its old details. The edit waits for the platform admin.
                new_image = photo and images.save_bytes(photo)
                change = new_image or ("remove" if request.form.get("remove_image") else
                                       (pending or {}).get("image"))
                if pending and pending.get("image") not in (None, "remove") and pending["image"] != change:
                    images.delete_photo(pending["image"])        # an older unapproved photo is replaced
                proposal = {"title": values["title"], "description": values["description"],
                            "category": values["category"], "goal_amount": str(goal), "status": values["status"],
                            "location": clean["location"], "city": clean["city"],
                            "contact_name": clean["contact_name"], "contact_phone": clean["contact_phone"],
                            "registration_no": clean["registration_no"], "image": change}
                db.execute("UPDATE campaigns SET pending_edit = %s, review_note = NULL WHERE campaign_id = %s",
                           (json.dumps(proposal), campaign_id))
                flash("Your changes were sent to the platform admin. The campaign keeps its current details "
                      "until they approve.", "success")
                return redirect(url_for("campaigns.manage"))
            # not yet approved (waiting or rejected): nobody sees it yet, so it is saved and sent for review
            approval, note = "pending", None
            filename = old_image
            if photo:
                filename = images.save_bytes(photo)
            elif request.form.get("remove_image"):
                filename = None
            db.execute(
                "UPDATE campaigns SET title = %s, description = %s, category = %s, goal_amount = %s, "
                "status = %s, image_filename = %s, location = %s, city = %s, contact_name = %s, "
                "contact_phone = %s, registration_no = %s, approval_status = %s, review_note = %s, "
                "closed_reason = IF(%s = 'active', NULL, closed_reason) WHERE campaign_id = %s",
                (values["title"], values["description"], values["category"], goal, values["status"], filename,
                 clean["location"], clean["city"], clean["contact_name"], clean["contact_phone"],
                 clean["registration_no"], approval, note, values["status"], campaign_id))
            if filename != old_image:
                images.delete_photo(old_image)
            flash("Campaign updated and sent to the platform admin for approval.", "success")
            return redirect(url_for("campaigns.manage"))
        for e in errors:
            flash(e, "error")
        return render_template("campaign_form.html", user=user, form=values, editing=True,
                               campaign=campaign, active_nav="campaigns"), 400

    source = json.loads(campaign["pending_edit"]) if campaign["pending_edit"] else campaign   # continue a waiting edit
    form = {"title": source["title"], "description": source["description"],
            "category": source["category"], "status": source["status"],
            "goal_amount": str(source["goal_amount"]).rstrip("0").rstrip(".") if "." in str(source["goal_amount"]) else str(source["goal_amount"]),
            "location": source["location"] or "", "city": source["city"] or "",
            "contact_name": source["contact_name"] or "", "contact_phone": source["contact_phone"] or "",
            "registration_no": source["registration_no"] or ""}
    return render_template("campaign_form.html", user=user, form=form, editing=True,
                           campaign=campaign, active_nav="campaigns")
