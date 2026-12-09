"""Module 5: admin tools - user management, donation records and reports.

Platform admin: all users, all campaigns. Campaign admin: only the records of their own campaigns.
"""
import csv
import io
import json
from decimal import Decimal

from datetime import datetime

import pymysql
from flask import (Blueprint, Response, abort, flash, redirect, render_template, request,
                   url_for)
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from werkzeug.security import generate_password_hash

import config
import db
import images
from campaigns import inr
from auth import EMAIL_RE, HASH_METHOD, NAME_RE, password_problem, role_required

bp = Blueprint("admin", __name__)
ADMIN_ROLES = ("campaign_admin", "platform_admin")


def scope(user, alias="c"):
    """SQL fragment and params limiting campaigns to what this admin may see."""
    if user["role"] == "platform_admin":
        return "1 = 1", ()
    return f"{alias}.created_by = %s", (user["user_id"],)


def csv_safe(value):
    """Stop spreadsheet formula injection: a cell starting with = + - @ is treated as text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


# ---------- user management (platform admin) ----------

@bp.route("/admin/users")
@role_required("platform_admin")
def users(user):
    role = request.args.get("role", "")
    sql = ("SELECT user_id, full_name, email, role, is_active, created_at FROM users ")
    args = ()
    if role in config.ROLE_LABELS:
        sql += "WHERE role = %s "
        args = (role,)
    rows = db.all_rows(sql + "ORDER BY created_at DESC, user_id DESC", args)
    return render_template("admin_users.html", user=user, rows=rows, role=role,
                           active_nav="users")


@bp.route("/admin/users/<int:user_id>/active", methods=["POST"])
@role_required("platform_admin")
def set_active(user, user_id):
    target = db.query_one("SELECT user_id, full_name, role, is_active FROM users WHERE user_id = %s", (user_id,))
    if target is None:
        abort(404)
    make_active = request.form.get("active") == "1"
    if target["user_id"] == user["user_id"]:
        flash("You cannot deactivate your own account.", "error")
    elif not make_active and target["role"] == "platform_admin":
        flash("Platform admin accounts cannot be deactivated here.", "error")
    else:
        db.execute("UPDATE users SET is_active = %s WHERE user_id = %s", (1 if make_active else 0, user_id))
        flash(f"{target['full_name']} is now {'active' if make_active else 'deactivated'}.", "success")
    return redirect(request.referrer if False else url_for("admin.users", role=request.form.get("role", "")))


# ---------- donation records ----------

def donation_rows(user, campaign_id=None):
    where, args = scope(user)
    sql = ("SELECT d.donation_id, d.amount, d.transaction_ref, d.created_at, c.campaign_id, c.title, c.category, "
           "u.full_name AS donor_name, u.email AS donor_email "
           "FROM donations d JOIN campaigns c ON c.campaign_id = d.campaign_id "
           "JOIN users u ON u.user_id = d.donor_id WHERE " + where)
    args = list(args)
    if campaign_id:
        sql += " AND c.campaign_id = %s"
        args.append(campaign_id)
    return db.all_rows(sql + " ORDER BY d.created_at DESC, d.donation_id DESC", args)


CHART_COLORS = ["#0f766e", "#f2a20c", "#2f6fd0", "#d6453d", "#7c4dcc", "#5b6b82"]


def donation_charts(rows, days=14):
    """Numbers for the three graphs on the Donation Records page (drawn with plain HTML/CSS)."""
    from datetime import date, timedelta
    today = date.today()
    per_day = {}
    for r in rows:
        per_day[r["created_at"].date()] = per_day.get(r["created_at"].date(), Decimal("0")) + r["amount"]
    daily = [{"label": (today - timedelta(days=i)).strftime("%d %b"), "amount": per_day.get(today - timedelta(days=i), Decimal("0"))}
             for i in range(days - 1, -1, -1)]
    top = max((d["amount"] for d in daily), default=Decimal("0"))
    for d in daily:
        d["pct"] = int(d["amount"] * 100 / top) if top else 0

    def share(totals, limit):
        items = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:limit]
        biggest = items[0][1] if items else Decimal("0")
        whole = sum(totals.values(), Decimal("0"))
        out = []
        for i, (label, amount) in enumerate(items):
            out.append({"label": label, "amount": amount, "color": CHART_COLORS[i % len(CHART_COLORS)],
                        "pct": int(amount * 100 / biggest) if biggest else 0,
                        "share": round(float(amount * 100 / whole), 1) if whole else 0})
        return out

    by_campaign, by_category = {}, {}
    for r in rows:
        by_campaign[r["title"]] = by_campaign.get(r["title"], Decimal("0")) + r["amount"]
        label = config.CATEGORIES.get(r["category"], {"label": "Other"})["label"]
        by_category[label] = by_category.get(label, Decimal("0")) + r["amount"]
    categories = share(by_category, 6)
    start, stops = 0.0, []
    for c in categories:
        stops.append(f"{c['color']} {start:.2f}% {start + c['share']:.2f}%")
        start += c["share"]
    return {"daily": daily, "daily_total": sum((d["amount"] for d in daily), Decimal("0")),
            "campaigns": share(by_campaign, 8), "categories": categories,
            "donut": ", ".join(stops) if stops else "#e7e1d3 0% 100%"}


def campaign_choices(user):
    where, args = scope(user)
    return db.all_rows(f"SELECT c.campaign_id, c.title FROM campaigns c WHERE {where} ORDER BY c.title", args)


@bp.route("/admin/donations")
@role_required(*ADMIN_ROLES)
def donations(user):
    choices = campaign_choices(user)
    try:
        cid = int(request.args.get("campaign", "")) if request.args.get("campaign") else None
    except ValueError:
        cid = None
    if cid and cid not in {c["campaign_id"] for c in choices}:
        cid = None
    rows = donation_rows(user, cid)
    total = sum((r["amount"] for r in rows), Decimal("0"))
    return render_template("admin_donations.html", user=user, rows=rows, total=total, choices=choices,
                           selected=cid, charts=donation_charts(rows), active_nav="donations")


def csv_response(filename, headers, rows):
    """CSV that opens cleanly in Excel: UTF-8 with BOM, one header row, plain numbers."""
    out = io.StringIO()
    out.write("\ufeff")
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(headers)
    for row in rows:
        w.writerow(row)
    return Response(out.getvalue(), mimetype="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


NAVY, SOFT, LINE = "0F2A52", "EEF3FA", "D5DDE8"


def xlsx_response(filename, title, headers, rows, widths, money=(), dates=(), total_cols=()):
    """A formatted Excel file: title block, coloured header, borders, widths, ₹ format, totals row."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.sheet_view.showGridLines = False
    last = len(headers)
    thin = Side(style="thin", color=LINE)
    box = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last)
    ws["A1"] = config.BRAND_NAME if hasattr(config, "BRAND_NAME") else "NGO Donation and Volunteer Management System"
    ws["A1"].font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last)
    ws["A2"] = title
    ws["A2"].font = Font(name="Calibri", size=16, bold=True, color=NAVY)
    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=last)
    ws["A3"] = f"Generated on {datetime.now():%d %b %Y, %H:%M}. Donations are simulated test transactions (no real money)."
    ws["A3"].font = Font(name="Calibri", size=10, italic=True, color="5B6676")
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 28

    head_row = 5
    for col, text in enumerate(headers, 1):
        c = ws.cell(row=head_row, column=col, value=text)
        c.font = Font(name="Calibri", bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F6FEB")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = box
    ws.row_dimensions[head_row].height = 24

    r = head_row
    for r, row in enumerate(rows, head_row + 1):
        for col, value in enumerate(row, 1):
            c = ws.cell(row=r, column=col)
            if isinstance(value, str):
                c.value = value
                c.data_type = "s"                       # never treated as a formula
            else:
                c.value = float(value) if isinstance(value, Decimal) else value
            c.font = Font(name="Calibri", size=11)
            c.border = box
            c.alignment = Alignment(vertical="center", wrap_text=isinstance(value, str),
                                    horizontal="right" if col - 1 in money or col - 1 in total_cols else "left")
            if col - 1 in money:
                c.number_format = '"₹"#,##0.00'
            if col - 1 in dates:
                c.number_format = "dd mmm yyyy, hh:mm"
            if (r - head_row) % 2 == 0:
                c.fill = PatternFill("solid", fgColor=SOFT)
    first, end = head_row + 1, r
    if rows and total_cols:
        t = end + 1
        ws.cell(row=t, column=1, value="Total").font = Font(name="Calibri", bold=True, color=NAVY)
        for col in range(1, last + 1):
            c = ws.cell(row=t, column=col)
            c.border = Border(top=Side(style="medium", color=NAVY), bottom=thin)
            c.fill = PatternFill("solid", fgColor="DCE6F5")
            if col - 1 in total_cols:
                letter = get_column_letter(col)
                c.value = f"=SUM({letter}{first}:{letter}{end})"
                c.font = Font(name="Calibri", bold=True, color=NAVY)
                c.number_format = '"₹"#,##0.00' if col - 1 in money else "#,##0"
                c.alignment = Alignment(horizontal="right")
    for col, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = ws.cell(row=head_row + 1, column=1)
    if rows:
        ws.auto_filter.ref = f"A{head_row}:{get_column_letter(last)}{end}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


DONATION_HEADERS = ["Date", "Campaign", "Donor", "Donor email", "Amount (INR)", "Test reference"]


@bp.route("/admin/donations.csv")
@role_required(*ADMIN_ROLES)
def donations_csv(user):
    rows = [[r["created_at"].strftime("%d %b %Y %H:%M"), csv_safe(r["title"]), csv_safe(r["donor_name"]),
             csv_safe(r["donor_email"]), f"{r['amount']:.2f}", r["transaction_ref"]]
            for r in donation_rows(user)]
    return csv_response("donation-records.csv", DONATION_HEADERS, rows)


@bp.route("/admin/donations.xlsx")
@role_required(*ADMIN_ROLES)
def donations_xlsx(user):
    rows = [[r["created_at"], r["title"], r["donor_name"], r["donor_email"], r["amount"], r["transaction_ref"]]
            for r in donation_rows(user)]
    return xlsx_response("donation-records.xlsx", "Donation Records", DONATION_HEADERS, rows,
                         widths=[22, 34, 24, 32, 16, 22], money=(4,), dates=(0,), total_cols=(4,))


# ---------- reports ----------

@bp.route("/admin/reports")
@role_required(*ADMIN_ROLES)
def reports(user):
    where, args = scope(user)
    rows = db.all_rows(
        "SELECT c.campaign_id, c.title, c.status, c.goal_amount, "
        "COALESCE((SELECT SUM(amount) FROM donations d WHERE d.campaign_id = c.campaign_id), 0) AS raised, "
        "(SELECT COUNT(*) FROM donations d WHERE d.campaign_id = c.campaign_id) AS donations, "
        "(SELECT COUNT(DISTINCT donor_id) FROM donations d WHERE d.campaign_id = c.campaign_id) AS donors, "
        "(SELECT COUNT(*) FROM tasks t WHERE t.campaign_id = c.campaign_id) AS tasks, "
        "(SELECT COUNT(*) FROM tasks t WHERE t.campaign_id = c.campaign_id AND t.status = 'completed') AS tasks_done "
        f"FROM campaigns c WHERE {where} ORDER BY c.created_at DESC, c.campaign_id DESC", args)
    totals = {"raised": sum((r["raised"] for r in rows), Decimal("0")),
              "donations": sum(r["donations"] for r in rows),
              "tasks": sum(r["tasks"] for r in rows),
              "tasks_done": sum(int(r["tasks_done"]) for r in rows)}
    return render_template("admin_reports.html", user=user, rows=rows, totals=totals, active_nav="reports")


REPORT_HEADERS = ["Campaign", "Status", "Goal (INR)", "Raised (INR, test)", "Donations", "Tasks", "Tasks completed"]


def report_rows(user):
    where, args = scope(user)
    return db.all_rows(
        "SELECT c.title, c.status, c.goal_amount, "
        "COALESCE((SELECT SUM(amount) FROM donations d WHERE d.campaign_id = c.campaign_id), 0) AS raised, "
        "(SELECT COUNT(*) FROM donations d WHERE d.campaign_id = c.campaign_id) AS donations, "
        "(SELECT COUNT(*) FROM tasks t WHERE t.campaign_id = c.campaign_id) AS tasks, "
        "(SELECT COUNT(*) FROM tasks t WHERE t.campaign_id = c.campaign_id AND t.status = 'completed') AS tasks_done "
        f"FROM campaigns c WHERE {where} ORDER BY c.title", args)


@bp.route("/admin/reports.csv")
@role_required(*ADMIN_ROLES)
def reports_csv(user):
    rows = [[csv_safe(r["title"]), r["status"].capitalize(), f"{r['goal_amount']:.2f}", f"{r['raised']:.2f}",
             r["donations"], r["tasks"], int(r["tasks_done"])] for r in report_rows(user)]
    return csv_response("campaign-report.csv", REPORT_HEADERS, rows)


@bp.route("/admin/reports.xlsx")
@role_required(*ADMIN_ROLES)
def reports_xlsx(user):
    rows = [[r["title"], r["status"].capitalize(), r["goal_amount"], r["raised"], r["donations"], r["tasks"],
             int(r["tasks_done"])] for r in report_rows(user)]
    return xlsx_response("campaign-report.xlsx", "Campaign Report", REPORT_HEADERS, rows,
                         widths=[36, 12, 16, 20, 12, 10, 16], money=(2, 3), total_cols=(2, 3, 4, 5, 6))


# ---------- platform admin: add a campaign admin ----------

@bp.route("/admin/users/new", methods=["GET", "POST"])
@role_required("platform_admin")
def new_campaign_admin(user):
    if request.method == "POST":
        name = " ".join(request.form.get("full_name", "").split())
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        errors = []
        if not NAME_RE.match(name):
            errors.append("Enter the full name (letters only, at least 2 characters).")
        if len(email) > 120 or not EMAIL_RE.match(email):
            errors.append("Enter a valid email address.")
        problem = password_problem(password, confirm)
        if problem:
            errors.append(problem)
        if not errors:
            try:
                db.execute("INSERT INTO users (full_name, email, password_hash, role) VALUES (%s, %s, %s, 'campaign_admin')",
                           (name, email, generate_password_hash(password, method=HASH_METHOD)))
            except pymysql.err.IntegrityError:
                errors.append("An account with this email already exists.")
            else:
                flash(f"Campaign admin account created for {name}. Share the email and password with them; "
                      f"they can change the password with Forgot password.", "success")
                return redirect(url_for("admin.users", role="campaign_admin"))
        for e in errors:
            flash(e, "error")
        return render_template("admin_user_form.html", user=user, form={"full_name": name, "email": email},
                               active_nav="users"), 400
    return render_template("admin_user_form.html", user=user, form={}, active_nav="users")


# ---------- platform admin: approve or reject campaigns and their edits ----------

EDIT_FIELDS = (("title", "Title"), ("category", "Category"), ("goal_amount", "Goal"),
               ("status", "Status"), ("description", "Description"), ("location", "Place"),
               ("city", "City"), ("contact_name", "Contact person"), ("contact_phone", "Contact phone"),
               ("registration_no", "Registration number"))


def edit_changes(campaign):
    """List of (label, current, proposed) for what the campaign admin wants to change."""
    proposal = json.loads(campaign["pending_edit"])
    rows = []
    for key, label in EDIT_FIELDS:
        old, new = campaign[key], proposal.get(key)
        if key == "goal_amount":
            old, new = Decimal(old), Decimal(new)
            same = old == new
            old, new = inr(old), inr(new)
        else:
            old, new = old or "", new or ""
            same = old == new
        if key == "category":
            old, new = config.CATEGORIES[old]["label"], config.CATEGORIES.get(new, {}).get("label", new)
        if not same:
            rows.append((label, old, new))
    image = proposal.get("image")
    if image == "remove" and campaign["image_filename"]:
        rows.append(("Photo", "Current photo", "Photo removed"))
    elif image and image != "remove":
        rows.append(("Photo", "Current photo" if campaign["image_filename"] else "No photo", "New photo"))
    return rows, proposal


@bp.route("/admin/reviews")
@role_required("platform_admin")
def reviews(user):
    state = request.args.get("state", "pending")
    if state not in ("pending", "edits", "approved", "rejected"):
        state = "pending"
    from campaigns import CAMPAIGN_SELECT
    if state == "edits":
        rows = db.all_rows(CAMPAIGN_SELECT + "WHERE c.pending_edit IS NOT NULL ORDER BY c.campaign_id DESC")
        for r in rows:
            r["changes"], r["proposal"] = edit_changes(r)
    else:
        rows = db.all_rows(CAMPAIGN_SELECT + "WHERE c.approval_status = %s ORDER BY c.created_at DESC, c.campaign_id DESC",
                           (state,))
    counts = {r["approval_status"]: r["n"] for r in db.all_rows(
        "SELECT approval_status, COUNT(*) AS n FROM campaigns GROUP BY approval_status")}
    counts["edits"] = db.query_one("SELECT COUNT(*) AS n FROM campaigns WHERE pending_edit IS NOT NULL")["n"]
    return render_template("admin_reviews.html", user=user, rows=rows, state=state, counts=counts,
                           active_nav="reviews")


def _review_target(campaign_id):
    from campaigns import get_campaign
    campaign = get_campaign(campaign_id)
    if campaign is None:
        abort(404)
    return campaign


@bp.route("/admin/campaigns/<int:campaign_id>/approve", methods=["POST"])
@role_required("platform_admin")
def approve(user, campaign_id):
    campaign = _review_target(campaign_id)
    back = redirect(url_for("admin.reviews", state=request.form.get("state", "pending")))
    if campaign["pending_edit"]:
        proposal = json.loads(campaign["pending_edit"])
        goal = Decimal(proposal["goal_amount"])
        if goal < campaign["raised"]:
            flash(f"Cannot approve: the new goal is below the {inr(campaign['raised'])} already collected. "
                  f"Reject the edit and ask the campaign admin to raise the goal.", "error")
            return back
        image = proposal.get("image")
        filename = None if image == "remove" else (image or campaign["image_filename"])
        keep_reason = proposal["status"] == "closed" and campaign["status"] == "closed"
        db.execute(
            "UPDATE campaigns SET title = %s, description = %s, category = %s, goal_amount = %s, status = %s, "
            "image_filename = %s, location = %s, city = %s, contact_name = %s, contact_phone = %s, "
            "registration_no = %s, pending_edit = NULL, review_note = NULL, "
            "closed_reason = IF(%s, closed_reason, NULL), reviewed_by = %s, reviewed_at = NOW() "
            "WHERE campaign_id = %s",
            (proposal["title"], proposal["description"], proposal["category"], goal, proposal["status"], filename,
             proposal["location"], proposal["city"], proposal["contact_name"], proposal["contact_phone"],
             proposal["registration_no"], keep_reason, user["user_id"], campaign_id))
        if filename != campaign["image_filename"]:
            images.delete_photo(campaign["image_filename"])
        flash(f"Edit approved: {campaign['title']} now shows the new details.", "success")
        return back
    db.execute("UPDATE campaigns SET approval_status = 'approved', review_note = NULL, reviewed_by = %s, "
               "reviewed_at = NOW() WHERE campaign_id = %s", (user["user_id"], campaign_id))
    flash(f"Approved: {campaign['title']}. It is now visible to everyone.", "success")
    return back


@bp.route("/admin/campaigns/<int:campaign_id>/reject", methods=["POST"])
@role_required("platform_admin")
def reject(user, campaign_id):
    campaign = _review_target(campaign_id)
    reason = " ".join(request.form.get("reason", "").split())
    if not 5 <= len(reason) <= 255:
        flash("Write the reason for rejecting (5 to 255 characters) so the campaign admin can fix it.", "error")
    elif campaign["pending_edit"]:
        proposal = json.loads(campaign["pending_edit"])
        if proposal.get("image") not in (None, "remove"):
            images.delete_photo(proposal["image"])
        db.execute("UPDATE campaigns SET pending_edit = NULL, review_note = %s, reviewed_by = %s, "
                   "reviewed_at = NOW() WHERE campaign_id = %s", (reason, user["user_id"], campaign_id))
        flash(f"Edit rejected: {campaign['title']} keeps its current details. The campaign admin can see your reason.",
              "success")
    else:
        db.execute("UPDATE campaigns SET approval_status = 'rejected', review_note = %s, reviewed_by = %s, "
                   "reviewed_at = NOW() WHERE campaign_id = %s", (reason, user["user_id"], campaign_id))
        flash(f"Rejected: {campaign['title']}. The campaign admin can see your reason.", "success")
    return redirect(url_for("admin.reviews", state=request.form.get("state", "pending")))


@bp.route("/admin/campaigns/<int:campaign_id>/close", methods=["POST"])
@role_required("platform_admin")
def close_campaign(user, campaign_id):
    """The platform admin closes a campaign and must give a reason; the campaign admin sees it in Manage Campaigns."""
    campaign = _review_target(campaign_id)
    reason = " ".join(request.form.get("reason", "").split())
    if campaign["status"] == "closed":
        flash("This campaign is already closed.", "error")
    elif not 5 <= len(reason) <= 255:
        flash("Write the reason for closing the campaign (5 to 255 characters). The campaign admin will see it.", "error")
    else:
        db.execute("UPDATE campaigns SET status = 'closed', closed_reason = %s WHERE campaign_id = %s",
                   (reason, campaign_id))
        flash(f"Closed: {campaign['title']}. {campaign['organiser']} can see your reason.", "success")
    return redirect(url_for("campaigns.manage"))
