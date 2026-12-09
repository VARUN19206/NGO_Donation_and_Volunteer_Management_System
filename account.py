"""Profile (optional photo, phone, city) and forgot-password with an email OTP."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from html import escape

from flask import (Blueprint, flash, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import generate_password_hash

import config
import db
import images
import mailer
from auth import (EMAIL_RE, HASH_METHOD, NAME_RE, current_user, login_required,
                  password_problem)
from validators import clean_city, clean_phone

bp = Blueprint("account", __name__)

GENERIC_SENT = "If an account exists for that email, a 6-digit code has been sent. It is valid for {m} minutes."
BAD_CODE = "That code is invalid or has expired. Check the code, or request a new one."


# ---------- profile ----------

@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile(user):
    if request.method == "POST":
        name = " ".join(request.form.get("full_name", "").split())
        phone_text = request.form.get("phone", "").strip()
        city_text = request.form.get("city", "").strip()
        phone = clean_phone(phone_text) if phone_text else None
        city = clean_city(city_text) if city_text else None
        errors = []
        if not NAME_RE.match(name):
            errors.append("Enter your full name (letters only, at least 2 characters).")
        if phone_text and phone is None:
            errors.append("Enter a valid phone number (10 digits) or leave it empty.")
        if city_text and city is None:
            errors.append("Enter your city or town (letters only) or leave it empty.")
        photo = None
        upload = request.files.get("photo")
        if upload and upload.filename:
            try:
                photo = images.process_photo(upload, square=400)
            except images.PhotoError as exc:
                errors.append(str(exc))
        if not errors:
            filename = user["photo_filename"]
            if photo:
                filename = images.save_bytes(photo)
            elif request.form.get("remove_photo"):
                filename = None
            db.execute("UPDATE users SET full_name = %s, phone = %s, city = %s, photo_filename = %s "
                       "WHERE user_id = %s", (name, phone, city, filename, user["user_id"]))
            if filename != user["photo_filename"]:
                images.delete_photo(user["photo_filename"])
            flash("Profile saved.", "success")
            return redirect(url_for("account.profile"))
        for e in errors:
            flash(e, "error")
        form = {"full_name": name, "phone": phone_text, "city": city_text}
        return render_template("profile.html", user=user, form=form, active_nav="profile"), 400
    form = {"full_name": user["full_name"], "phone": user["phone"] or "", "city": user["city"] or ""}
    return render_template("profile.html", user=user, form=form, active_nav="profile")


# ---------- forgot password (OTP by email) ----------

def _hash_otp(user_id, otp):
    key = config.SECRET_KEY.encode()
    return hmac.new(key, f"{user_id}:{otp}".encode(), hashlib.sha256).hexdigest()


def _send_otp(user):
    """Create and email a new code. Returns silently if the resend wait has not passed."""
    now = datetime.utcnow()
    last = db.query_one("SELECT expires_at FROM password_resets WHERE user_id = %s "
                        "ORDER BY reset_id DESC LIMIT 1", (user["user_id"],))
    if last and last["expires_at"] - timedelta(minutes=config.OTP_TTL_MINUTES) \
            > now - timedelta(seconds=config.OTP_RESEND_SECONDS):
        return
    otp = f"{secrets.randbelow(1_000_000):06d}"
    db.execute("UPDATE password_resets SET used = 1 WHERE user_id = %s AND used = 0", (user["user_id"],))
    db.execute("INSERT INTO password_resets (user_id, otp_hash, expires_at) VALUES (%s, %s, %s)",
               (user["user_id"], _hash_otp(user["user_id"], otp),
                now + timedelta(minutes=config.OTP_TTL_MINUTES)))
    minutes = config.OTP_TTL_MINUTES
    text = (f"Hello {user['full_name']},\n\nYour password reset code is: {otp}\n\n"
            f"It is valid for {minutes} minutes. If you did not ask for this, ignore this email; "
            f"your password has not been changed.\n\nCollege project demo.\n")
    html = (f"<div style='font-family:Arial,sans-serif;max-width:480px'><h2 style='color:#0f2a52'>Password reset code</h2>"
            f"<p>Hello {escape(user['full_name'])}, use this code to reset your password:</p>"
            f"<p style='font-size:32px;letter-spacing:8px;font-weight:bold;color:#0f2a52'>{otp}</p>"
            f"<p>It is valid for {minutes} minutes. If you did not ask for this, ignore this email.</p></div>")
    status, err = mailer.send_one(user["email"], "Your password reset code", text, html)
    db.execute("INSERT INTO email_log (user_id, status, error, kind) VALUES (%s, %s, %s, 'otp')",
               (user["user_id"], status, err))


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot():
    if current_user():
        return redirect(url_for("auth.dashboard_redirect"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if len(email) > 120 or not EMAIL_RE.match(email):
            flash("Enter a valid email address.", "error")
            return render_template("forgot_password.html", email=email), 400
        user = db.query_one("SELECT user_id, full_name, email FROM users WHERE email = %s AND is_active = 1",
                            (email,))
        if user:
            _send_otp(user)
        session["reset_email"] = email                 # same flow whether or not the account exists
        flash(GENERIC_SENT.format(m=config.OTP_TTL_MINUTES), "success")
        return redirect(url_for("account.reset"))
    return render_template("forgot_password.html", email=session.get("reset_email", ""))


@bp.route("/reset-password", methods=["GET", "POST"])
def reset():
    if current_user():
        return redirect(url_for("auth.dashboard_redirect"))
    email = session.get("reset_email")
    if not email:
        return redirect(url_for("account.forgot"))
    if request.method == "POST":
        otp = "".join(request.form.get("otp", "").split())
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        problem = password_problem(password, confirm)
        if problem:                                    # checked first so a typo does not use up an attempt
            flash(problem, "error")
            return render_template("reset_password.html", email=email), 400
        user = db.query_one("SELECT user_id FROM users WHERE email = %s AND is_active = 1", (email,))
        row = None
        if user:
            row = db.query_one("SELECT reset_id, otp_hash, attempts FROM password_resets WHERE user_id = %s "
                               "AND used = 0 AND expires_at > %s ORDER BY reset_id DESC LIMIT 1",
                               (user["user_id"], datetime.utcnow()))
        if row is None or row["attempts"] >= config.OTP_MAX_ATTEMPTS:
            flash(BAD_CODE, "error")
            return render_template("reset_password.html", email=email), 400
        db.execute("UPDATE password_resets SET attempts = attempts + 1 WHERE reset_id = %s", (row["reset_id"],))
        if not (otp.isdigit() and len(otp) == 6
                and hmac.compare_digest(row["otp_hash"], _hash_otp(user["user_id"], otp))):
            flash(BAD_CODE, "error")
            return render_template("reset_password.html", email=email), 400
        db.execute("UPDATE users SET password_hash = %s WHERE user_id = %s",
                   (generate_password_hash(password, method=HASH_METHOD), user["user_id"]))
        db.execute("UPDATE password_resets SET used = 1 WHERE user_id = %s", (user["user_id"],))
        session.clear()
        flash("Password changed. Please log in with your new password.", "success")
        return redirect(url_for("auth.login"))
    return render_template("reset_password.html", email=email)
