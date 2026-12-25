from flask import Flask, render_template, request, redirect, session
from pymongo import MongoClient, DESCENDING
from pymongo.errors import OperationFailure, PyMongoError
from bson.objectid import ObjectId
from werkzeug.security import generate_password_hash, check_password_hash


import os
import secrets
import smtplib
import json
import math

try:
    from pywebpush import webpush, WebPushException
except ImportError:
    webpush = None
    WebPushException = Exception

from email.message import EmailMessage
from datetime import datetime, timedelta


# ==========================================
# LOAD ENVIRONMENT VARIABLES
# ==========================================

def load_local_env(env_path=".env"):
    try:
        from dotenv import load_dotenv
        load_dotenv(env_path)
        return
    except ImportError:
        pass

    if not os.path.exists(env_path):
        return

    with open(env_path, "r", encoding="utf-8") as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


load_local_env()




# ==========================================
# FLASK APPLICATION
# ==========================================

app = Flask(__name__)

app.secret_key = (
    os.getenv("SECRET_KEY")
    or os.getenv("SAFEPATH_SECRET_KEY")
    or "safepath-secret-key"
)


# ==========================================
# MONGODB CONNECTION
# ==========================================

MONGO_URI = os.getenv(
    "MONGO_URI",
    "mongodb+srv://23atharvapatil_db_user:eB0uFPLaZkBBPkh9@cluster0.pqe5jjq.mongodb.net/",
     tls="False"
)
MONGO_DB_NAME = os.getenv(
    "MONGO_DB_NAME",
    "safepath"
)

client = MongoClient(
    MONGO_URI,
    serverSelectionTimeoutMS=5000
)

db = client[MONGO_DB_NAME]

users = db["users"]
reports = db["reports"]
incidents = db["incidents"]
otp_verifications = db["otp_verifications"]
safety_notices = db["safety_notices"]
push_subscriptions = db["push_subscriptions"]


def init_mongodb():
    try:
        client.admin.command("ping")

        try:
            reports.drop_index("location_2dsphere")
        except OperationFailure:
            pass

        users.create_index("email", unique=True)
        otp_verifications.create_index(
            "expires_at",
            expireAfterSeconds=0
        )
        reports.create_index([("status", 1), ("created_at", DESCENDING)])
        incidents.create_index([("status", 1), ("created_at", DESCENDING)])
        safety_notices.create_index([("status", 1), ("created_at", DESCENDING)])
        push_subscriptions.create_index(
            [("email", 1), ("subscription.endpoint", 1)]
        )

        print(f"Connected to MongoDB database: {MONGO_DB_NAME}")
        return True
    except PyMongoError as error:
        print(f"MongoDB connection error: {error}")
        return False


if os.getenv("SAFEPATH_SKIP_DB_INIT") != "1":
    init_mongodb()


# ==========================================
# ADMIN LOGIN DETAILS
# ==========================================

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")


# ==========================================
# WEB PUSH NOTIFICATION SETTINGS
# ==========================================

VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "")
NOTIFICATION_DISTANCE_METERS = 500


def password_hash_text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return value


def verify_password_hash(value, password):
    if not value:
        return False
    hash_text = password_hash_text(value)
    try:
        return check_password_hash(hash_text, password)
    except ValueError:
        if hash_text.startswith(("$2a$", "$2b$", "$2y$")):
            try:
                import bcrypt
            except ImportError:
                return False
            return bcrypt.checkpw(
                password.encode("utf-8"),
                hash_text.encode("utf-8")
            )
        return False


# ==========================================
# NOTIFICATION SERVICE HELPERS
# ==========================================

def calculate_distance_meters(lat1, lon1, lat2, lon2):

    earth_radius = 6371000

    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)

    delta_lat = math.radians(lat2 - lat1)
    delta_lon = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1_rad)
        * math.cos(lat2_rad)
        * math.sin(delta_lon / 2) ** 2
    )

    c = 2 * math.atan2(
        math.sqrt(a),
        math.sqrt(1 - a)
    )

    return earth_radius * c


def send_nearby_push_notifications(
    latitude,
    longitude,
    category,
    location,
    source="Safety Hazard"
):

    if not webpush:
        print("Push notifications are unavailable. Install pywebpush first.")
        return

    if not VAPID_PUBLIC_KEY or not VAPID_PRIVATE_KEY or not VAPID_SUBJECT:
        print("VAPID configuration is missing. Push notification not sent.")
        return

    subscriptions = push_subscriptions.find({})

    for subscription_document in subscriptions:

        user_latitude = subscription_document.get("latitude")
        user_longitude = subscription_document.get("longitude")
        subscription = subscription_document.get("subscription")

        if (
            user_latitude is None
            or user_longitude is None
            or not subscription
        ):
            continue

        try:
            distance = calculate_distance_meters(
                float(user_latitude),
                float(user_longitude),
                float(latitude),
                float(longitude)
            )
        except (TypeError, ValueError):
            continue

        if distance > NOTIFICATION_DISTANCE_METERS:
            continue

        distance_text = (
            f"{round(distance)} m"
            if distance < 1000
            else f"{distance / 1000:.1f} km"
        )

        payload = json.dumps({
            "title": "SafePath Nearby Danger Alert",
            "body": (
                f"{category or source} reported at "
                f"{location or 'a nearby location'} — {distance_text} away."
            ),
            "url": "/map"
        })

        try:
            webpush(
                subscription_info=subscription,
                data=payload,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_SUBJECT},
                ttl=300
            )

        except WebPushException as error:

            response = getattr(error, "response", None)
            status_code = getattr(response, "status_code", None)

            if status_code in (404, 410):
                push_subscriptions.delete_one({
                    "_id": subscription_document["_id"]
                })

            print("Push notification error:", error)

        except Exception as error:
            print("Push notification error:", error)


# ==========================================
# SEND OTP EMAIL
# ==========================================

OTP_EXPIRY_MINUTES = 5
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 30


def mask_email(email):
    if not email or "@" not in email:
        return email or ""

    local_part, domain = email.split("@", 1)

    if len(local_part) <= 2:
        masked_local = local_part[0] + "*" * max(len(local_part) - 1, 1)
    else:
        masked_local = (
            local_part[0]
            + "*" * (len(local_part) - 2)
            + local_part[-1]
        )

    return f"{masked_local}@{domain}"


def get_resend_cooldown(sent_at):
    if not sent_at:
        return 0

    elapsed = (datetime.utcnow() - sent_at).total_seconds()
    remaining = int(math.ceil(OTP_RESEND_COOLDOWN_SECONDS - elapsed))
    return max(0, remaining)


def send_otp_email(receiver_email, otp, purpose="verification"):

    sender_email = os.getenv("EMAIL_ADDRESS")
    app_password = os.getenv("EMAIL_APP_PASSWORD")

    if not sender_email or not app_password:
        raise ValueError(
            "Email configuration is missing in the .env file."
        )

    message = EmailMessage()

    if purpose == "login":
        message["Subject"] = "SafePath Login Verification OTP"
        body_intro = "Your SafePath login verification OTP is:"
    else:
        message["Subject"] = "SafePath Email Verification OTP"
        body_intro = "Your SafePath email verification OTP is:"

    message["From"] = sender_email
    message["To"] = receiver_email

    message.set_content(
        "Hello,\n\n"
        f"{body_intro}\n\n"
        f"{otp}\n\n"
        f"This OTP is valid for {OTP_EXPIRY_MINUTES} minutes.\n\n"
        "If you did not request this verification, "
        "you can ignore this email.\n\n"
        "SafePath\n"
        "Making Every Journey Safer"
    )

    with smtplib.SMTP("smtp.gmail.com", 587) as server:

        server.starttls()

        server.login(
            sender_email,
            app_password
        )

        server.send_message(message)


# ==========================================
# USER LOGIN
# ==========================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get(
            "email",
            ""
        ).strip().lower()

        password = request.form.get(
            "password",
            ""
        )

        user = users.find_one({
            "email": email
        })

        if user is None:

            return render_template(
                "login.html",
                email=email,
                error="Email or password is incorrect."
            )

        if not verify_password_hash(
            user["password"],
            password
        ):

            return render_template(
                "login.html",
                email=email,
                error="Email or password is incorrect."
            )

        otp = str(
            secrets.randbelow(900000) + 100000
        )

        now = datetime.utcnow()

        otp_verifications.delete_many({
            "email": email,
            "purpose": "login"
        })

        otp_verifications.insert_one({
            "purpose": "login",
            "name": user["name"],
            "email": email,
            "otp": generate_password_hash(otp),
            "attempts": 0,
            "sent_at": now,
            "expires_at": now + timedelta(minutes=OTP_EXPIRY_MINUTES)
        })

        try:

            send_otp_email(
                email,
                otp,
                purpose="login"
            )

        except Exception as e:

            otp_verifications.delete_many({
                "email": email,
                "purpose": "login"
            })

            print("Login OTP email error:", e)

            return render_template(
                "login.html",
                email=email,
                error="Unable to send OTP to your email. Please check email settings and try again."
            )

        session.pop("user", None)
        session.pop("name", None)
        session.pop("admin_logged_in", None)
        session.pop("admin_username", None)
        session["login_otp_email"] = email

        return redirect("/login-otp")

    return render_template("login.html")


# ==========================================
# VERIFY LOGIN OTP
# ==========================================

@app.route("/login-otp", methods=["GET", "POST"])
def login_otp():

    email = session.get("login_otp_email")

    if not email:

        return redirect("/login")

    masked = mask_email(email)

    otp_data = otp_verifications.find_one({
        "email": email,
        "purpose": "login"
    })

    if request.method == "POST":

        entered_otp = request.form.get(
            "otp",
            ""
        ).strip()

        if otp_data is None:

            session.pop("login_otp_email", None)

            return render_template(
                "login.html",
                email=email,
                error="OTP not found. Please log in again."
            )

        cooldown = get_resend_cooldown(
            otp_data.get("sent_at")
        )

        if datetime.utcnow() > otp_data["expires_at"]:

            otp_verifications.delete_many({
                "email": email,
                "purpose": "login"
            })

            return render_template(
                "login_otp.html",
                email=masked,
                resend_cooldown=0,
                error="OTP has expired. Please click Resend OTP or log in again."
            )

        if (
            not entered_otp.isdigit()
            or len(entered_otp) != 6
        ):

            return render_template(
                "login_otp.html",
                email=masked,
                resend_cooldown=cooldown,
                error="Please enter a valid 6-digit OTP."
            )

        if not verify_password_hash(
            otp_data["otp"],
            entered_otp
        ):

            attempts = otp_data.get("attempts", 0) + 1

            if attempts >= OTP_MAX_ATTEMPTS:

                otp_verifications.delete_many({
                    "email": email,
                    "purpose": "login"
                })

                session.pop("login_otp_email", None)

                return render_template(
                    "login.html",
                    email=email,
                    error="Too many incorrect OTP attempts. Please log in again."
                )

            otp_verifications.update_one(
                {"_id": otp_data["_id"]},
                {"$set": {"attempts": attempts}}
            )

            remaining = OTP_MAX_ATTEMPTS - attempts

            return render_template(
                "login_otp.html",
                email=masked,
                resend_cooldown=cooldown,
                error=(
                    f"Incorrect OTP. {remaining} "
                    f"{'attempt' if remaining == 1 else 'attempts'} remaining."
                )
            )

        otp_verifications.delete_many({
            "email": email,
            "purpose": "login"
        })

        session["user"] = email
        session["name"] = otp_data["name"]

        session.pop("login_otp_email", None)
        session.pop("login_otp_message", None)
        session.pop("admin_logged_in", None)
        session.pop("admin_username", None)

        return redirect("/")

    message = session.pop("login_otp_message", None)
    cooldown = (
        get_resend_cooldown(otp_data.get("sent_at"))
        if otp_data
        else 0
    )

    return render_template(
        "login_otp.html",
        email=masked,
        message=message,
        resend_cooldown=cooldown
    )


# ==========================================
# RESEND LOGIN OTP
# ==========================================

@app.route("/resend-login-otp", methods=["POST"])
def resend_login_otp():

    email = session.get("login_otp_email")

    if not email:

        return redirect("/login")

    user = users.find_one({
        "email": email
    })

    if user is None:

        session.pop("login_otp_email", None)

        return redirect("/login")

    existing_otp = otp_verifications.find_one({
        "email": email,
        "purpose": "login"
    })

    if existing_otp:

        cooldown = get_resend_cooldown(
            existing_otp.get("sent_at")
        )

        if cooldown > 0:

            return render_template(
                "login_otp.html",
                email=mask_email(email),
                resend_cooldown=cooldown,
                error=f"Please wait {cooldown} seconds before requesting a new OTP."
            )

    otp = str(
        secrets.randbelow(900000) + 100000
    )

    now = datetime.utcnow()

    try:

        send_otp_email(
            email,
            otp,
            purpose="login"
        )

    except Exception as e:

        print("Resend login OTP email error:", e)

        return render_template(
            "login_otp.html",
            email=mask_email(email),
            resend_cooldown=0,
            error="Unable to resend OTP right now. Please try again."
        )

    otp_verifications.delete_many({
        "email": email,
        "purpose": "login"
    })

    otp_verifications.insert_one({
        "purpose": "login",
        "name": user["name"],
        "email": email,
        "otp": generate_password_hash(otp),
        "attempts": 0,
        "sent_at": now,
        "expires_at": now + timedelta(minutes=OTP_EXPIRY_MINUTES)
    })

    session["login_otp_message"] = "A new OTP has been sent to your email."

    return redirect("/login-otp")


# ==========================================
# USER SIGN UP
# ==========================================

@app.route("/signup", methods=["GET", "POST"])
def signup():

    if request.method == "POST":

        name = request.form.get(
            "name",
            ""
        ).strip()

        email = request.form.get(
            "email",
            ""
        ).strip().lower()

        password = request.form.get(
            "password",
            ""
        )

        confirm_password = request.form.get(
            "confirm_password",
            ""
        )

        if not name or not email or not password:

            return render_template(
                "signup.html",
                error="Please fill in all the fields."
            )

        if password != confirm_password:

            return render_template(
                "signup.html",
                error="Passwords do not match."
            )

        existing_user = users.find_one({
            "email": email
        })

        if existing_user:

            return render_template(
                "signup.html",
                error="An account with this email already exists."
            )

        otp = str(
            secrets.randbelow(900000) + 100000
        )

        hashed_password = generate_password_hash(
            password
        )

        otp_verifications.delete_many({
            "email": email,
            "purpose": {"$ne": "login"}
        })

        otp_data = {

            "purpose": "signup",

            "name": name,

            "email": email,

            "password": hashed_password,

            "otp": generate_password_hash(otp),

            "expires_at":
                datetime.utcnow()
                + timedelta(minutes=5)
        }

        otp_verifications.insert_one(
            otp_data
        )

        try:

            send_otp_email(
                email,
                otp
            )

        except Exception as e:

            otp_verifications.delete_many({
                "email": email,
                "purpose": {"$ne": "login"}
            })

            print("Email error:", e)

            return render_template(
                "signup.html",
                error="Unable to send OTP. Please try again."
            )

        session["otp_email"] = email

        return redirect("/verify-otp")

    return render_template("signup.html")


# ==========================================
# VERIFY OTP
# ==========================================

@app.route("/verify-otp", methods=["GET", "POST"])
def verify_otp():

    email = session.get("otp_email")

    if not email:

        return redirect("/signup")

    if request.method == "POST":

        entered_otp = request.form.get(
            "otp",
            ""
        ).strip()

        otp_data = otp_verifications.find_one({
            "email": email,
            "purpose": {"$ne": "login"}
        })

        if otp_data is None:

            return render_template(
                "otp.html",
                error="OTP not found. Please sign up again."
            )

        if datetime.utcnow() > otp_data["expires_at"]:

            otp_verifications.delete_many({
                "email": email,
                "purpose": {"$ne": "login"}
            })

            return render_template(
                "otp.html",
                error="OTP has expired. Please sign up again."
            )

        if not verify_password_hash(
            otp_data["otp"],
            entered_otp
        ):

            return render_template(
                "otp.html",
                error="Incorrect OTP. Please try again."
            )

        user = {

            "name": otp_data["name"],

            "email": otp_data["email"],

            "password": otp_data["password"]
        }

        users.insert_one(user)

        otp_verifications.delete_many({
            "email": email,
            "purpose": {"$ne": "login"}
        })

        session["user"] = email

        session["name"] = otp_data["name"]

        session.pop(
            "otp_email",
            None
        )

        return redirect("/")

    return render_template(
        "otp.html"
    )


# ==========================================
# DATABASE HEALTH CHECK
# ==========================================

@app.route("/api/health")
def health_check():

    try:
        client.admin.command("ping")
        return {
            "status": "ok",
            "database": "connected",
            "db_name": MONGO_DB_NAME
        }
    except PyMongoError as error:
        return {
            "status": "error",
            "database": "disconnected",
            "error": str(error)
        }, 503


# ==========================================
# HOME
# ==========================================

@app.route("/")
def home():

    if "user" not in session:

        return render_template("index_guest.html")

    return render_template(
        "index.html",
        name=session.get("name")
    )


# ==========================================
# USER SAFETY MAP
# ==========================================

@app.route("/map")
def safety_map():

    if "user" not in session:

        return redirect("/login")

    return render_template(
        "map.html",
        name=session.get("name")
    )


# ==========================================
# USER SAFE ROUTE
# ==========================================

@app.route("/route")
def safe_route():

    if "user" not in session:

        return redirect("/login")

    return render_template(
        "route.html",
        name=session.get("name")
    )


# ==========================================
# USER SAFETY NOTICE
# ==========================================

@app.route("/safety-notice")
def safety_notice():

    if "user" not in session:

        return redirect("/login")

    notice_documents = list(
        safety_notices.find({
            "status": "Active"
        }).sort(
            "created_at",
            -1
        )
    )

    return render_template(
        "safety_notice.html",
        name=session.get("name"),
        notices=notice_documents
    )


# ==========================================
# USER REPORT INCIDENT
# ==========================================

@app.route("/report", methods=["GET", "POST"])
def report():

    if "user" not in session:

        return redirect("/login")

    if request.method == "POST":

        category = request.form.get(
            "category",
            ""
        ).strip()

        location = request.form.get(
            "location",
            ""
        ).strip()

        description = request.form.get(
            "description",
            ""
        ).strip()

        latitude = request.form.get(
            "latitude",
            ""
        ).strip()

        longitude = request.form.get(
            "longitude",
            ""
        ).strip()

        if not category or not location or not description:

            return render_template(
                "report.html",
                name=session.get("name"),
                error="Please fill in all the required fields."
            )

        if not latitude or not longitude:

            return render_template(
                "report.html",
                name=session.get("name"),
                error="Please select the incident location on the map."
            )

        try:

            latitude = float(latitude)

            longitude = float(longitude)

        except ValueError:

            return render_template(
                "report.html",
                name=session.get("name"),
                error="Invalid map coordinates."
            )

        if not (-90 <= latitude <= 90):

            return render_template(
                "report.html",
                name=session.get("name"),
                error="Invalid latitude."
            )

        if not (-180 <= longitude <= 180):

            return render_template(
                "report.html",
                name=session.get("name"),
                error="Invalid longitude."
            )

        report_data = {

            "name": session.get("name"),

            "email": session.get("user"),

            "category": category,

            "location": location,

            "latitude": latitude,

            "longitude": longitude,

            "description": description,

            "status": "Pending",

            "created_at": datetime.now(),

            "created_by": "user"
        }

        reports.insert_one(
            report_data
        )

        session["report_success"] = (
            "Report submitted successfully! "
            "It will appear on the Safety Map after admin approval."
        )

        return redirect("/report")

    message = session.pop(
        "report_success",
        None
    )

    return render_template(
        "report.html",
        name=session.get("name"),
        message=message
    )


# ==========================================
# WEB PUSH NOTIFICATION API
# ==========================================

@app.route("/api/notification-public-key")
def notification_public_key():

    if "user" not in session:
        return {"error": "Unauthorized"}, 401

    if not VAPID_PUBLIC_KEY:
        return {
            "error": "Notification service is not configured."
        }, 503

    return {
        "publicKey": VAPID_PUBLIC_KEY
    }


@app.route("/api/notification-subscribe", methods=["POST"])
def notification_subscribe():

    if "user" not in session:
        return {"error": "Unauthorized"}, 401

    data = request.get_json(silent=True) or {}
    subscription = data.get("subscription")
    latitude = data.get("latitude")
    longitude = data.get("longitude")

    if not subscription or latitude is None or longitude is None:
        return {
            "error": "Notification subscription and location are required."
        }, 400

    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError):
        return {"error": "Invalid location."}, 400

    if not (-90 <= latitude <= 90):
        return {"error": "Invalid latitude."}, 400

    if not (-180 <= longitude <= 180):
        return {"error": "Invalid longitude."}, 400

    endpoint = subscription.get("endpoint")

    if not endpoint:
        return {"error": "Invalid push subscription."}, 400

    push_subscriptions.update_one(
        {
            "email": session.get("user"),
            "subscription.endpoint": endpoint
        },
        {
            "$set": {
                "email": session.get("user"),
                "subscription": subscription,
                "latitude": latitude,
                "longitude": longitude,
                "updated_at": datetime.now()
            }
        },
        upsert=True
    )

    return {"success": True}


# ==========================================
# ADMIN LOGIN
# ==========================================

@app.route("/admin-login", methods=["GET", "POST"])
def admin_login():

    if session.get("admin_logged_in"):

        return redirect("/admin-map")

    if request.method == "POST":

        username = request.form.get(
            "username",
            ""
        ).strip()

        password = request.form.get(
            "password",
            ""
        )

        if (
            username == ADMIN_USERNAME
            and password == ADMIN_PASSWORD
        ):

            session.clear()

            session["admin_logged_in"] = True

            session["admin_username"] = username

            return redirect("/admin-map")

        return render_template(
            "admin_login.html",
            error="Invalid admin username or password."
        )

    return render_template(
        "admin_login.html"
    )


# ==========================================
# ADMIN DASHBOARD
# ==========================================

@app.route("/admin")
def admin():

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    total_reports = reports.count_documents({})

    pending_reports = reports.count_documents({
        "status": "Pending"
    })

    approved_reports = reports.count_documents({
        "status": "Approved"
    })

    rejected_reports = reports.count_documents({
        "status": "Rejected"
    })

    total_notices = safety_notices.count_documents({})

    return render_template(
        "admin.html",

        admin_username=session.get(
            "admin_username"
        ),

        total_reports=total_reports,

        pending_reports=pending_reports,

        approved_reports=approved_reports,

        rejected_reports=rejected_reports,

        total_notices=total_notices
    )


# ==========================================
# ADMIN SAFETY NOTICE MANAGEMENT PAGE
# ==========================================

@app.route("/admin-safety-notices")
def admin_safety_notices_page():

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    notice_documents = list(
        safety_notices.find({}).sort(
            "created_at",
            -1
        )
    )

    return render_template(
        "admin_safety_notices.html",

        admin_username=session.get(
            "admin_username"
        ),

        notices=notice_documents
    )


# ==========================================
# ADD SAFETY NOTICE
# ==========================================

@app.route("/admin-safety-notice/add", methods=["POST"])
def add_safety_notice():

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    title = request.form.get(
        "title", ""
    ).strip()

    icon = request.form.get(
        "icon", "⚠️"
    ).strip()

    description = request.form.get(
        "description", ""
    ).strip()

    if not title or not description:

        return redirect("/admin-safety-notices")

    safety_notices.insert_one({
        "title": title,
        "icon": icon or "⚠️",
        "description": description,
        "status": "Active",
        "created_at": datetime.now(),
        "created_by": session.get(
            "admin_username"
        )
    })

    return redirect("/admin-safety-notices")


# ==========================================
# EDIT SAFETY NOTICE
# ==========================================

@app.route(
    "/admin-safety-notice/<notice_id>/edit",
    methods=["POST"]
)
def edit_safety_notice(notice_id):

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    try:

        notice_object_id = ObjectId(
            notice_id
        )

    except Exception:

        return redirect("/admin-safety-notices")

    title = request.form.get(
        "title", ""
    ).strip()

    icon = request.form.get(
        "icon", "⚠️"
    ).strip()

    description = request.form.get(
        "description", ""
    ).strip()

    if not title or not description:

        return redirect("/admin-safety-notices")

    safety_notices.update_one(
        {
            "_id": notice_object_id
        },
        {
            "$set": {
                "title": title,
                "icon": icon or "⚠️",
                "description": description,
                "updated_at": datetime.now(),
                "updated_by": session.get(
                    "admin_username"
                )
            }
        }
    )

    return redirect("/admin-safety-notices")


# ==========================================
# DELETE SAFETY NOTICE
# ==========================================

@app.route(
    "/admin-safety-notice/<notice_id>/delete",
    methods=["POST"]
)
def delete_safety_notice(notice_id):

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    try:

        notice_object_id = ObjectId(
            notice_id
        )

    except Exception:

        return redirect("/admin-safety-notices")

    safety_notices.delete_one({
        "_id": notice_object_id
    })

    return redirect("/admin-safety-notices")


# ==========================================
# ADMIN REPORT MANAGEMENT
# ==========================================

@app.route("/admin-reports")
def admin_reports_page():

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    report_documents = list(
        reports.find({}).sort(
            "created_at",
            -1
        )
    )

    return render_template(
        "admin_reports.html",

        admin_username=session.get(
            "admin_username"
        ),

        reports=report_documents
    )


# ==========================================
# APPROVE REPORT
# ==========================================

@app.route(
    "/admin-report/<report_id>/approve",
    methods=["POST"]
)
def approve_report(report_id):

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    try:

        report_object_id = ObjectId(
            report_id
        )

    except Exception:

        return redirect("/admin-reports")

    reports.update_one(
        {
            "_id": report_object_id
        },
        {
            "$set": {
                "status": "Approved",
                "reviewed_at": datetime.now(),
                "reviewed_by":
                    session.get(
                        "admin_username"
                    )
            }
        }
    )

    approved_report = reports.find_one({
        "_id": report_object_id
    })

    if approved_report:
        send_nearby_push_notifications(
            approved_report.get("latitude"),
            approved_report.get("longitude"),
            approved_report.get("category", "Safety Hazard"),
            approved_report.get("location", "Nearby location"),
            "User Report"
        )

    return redirect("/admin-reports")


# ==========================================
# REJECT REPORT
# ==========================================

@app.route(
    "/admin-report/<report_id>/reject",
    methods=["POST"]
)
def reject_report(report_id):

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    try:

        report_object_id = ObjectId(
            report_id
        )

    except Exception:

        return redirect("/admin-reports")

    reports.update_one(
        {
            "_id": report_object_id
        },
        {
            "$set": {
                "status": "Rejected",
                "reviewed_at": datetime.now(),
                "reviewed_by":
                    session.get(
                        "admin_username"
                    )
            }
        }
    )

    return redirect("/admin-reports")


# ==========================================
# REMOVE USER REPORT FROM SAFETY MAP
# ==========================================

@app.route(
    "/admin-report/<report_id>/remove",
    methods=["POST"]
)
def remove_report(report_id):

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    try:

        report_object_id = ObjectId(
            report_id
        )

    except Exception:

        return redirect("/admin-reports")

    reports.update_one(
        {
            "_id": report_object_id,
            "status": "Approved"
        },
        {
            "$set": {
                "status": "Removed",
                "removed_at": datetime.now(),
                "removed_by":
                    session.get(
                        "admin_username"
                    )
            }
        }
    )

    return redirect("/admin-reports")


# ==========================================
# ADMIN INCIDENT MANAGEMENT PAGE
# ==========================================

@app.route("/admin-incidents")
def admin_incidents_page():

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    incident_documents = list(
        incidents.find({}).sort(
            "created_at",
            -1
        )
    )

    return render_template(
        "admin_incidents.html",

        admin_username=session.get(
            "admin_username"
        ),

        incidents=incident_documents
    )


# ==========================================
# ADD ADMIN INCIDENT
# ==========================================

@app.route(
    "/admin-incident/add",
    methods=["POST"]
)
def add_incident():

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    category = request.form.get(
        "category",
        ""
    ).strip()

    location = request.form.get(
        "location",
        ""
    ).strip()

    description = request.form.get(
        "description",
        ""
    ).strip()

    latitude = request.form.get(
        "latitude",
        ""
    ).strip()

    longitude = request.form.get(
        "longitude",
        ""
    ).strip()

    if not category or not location or not description:

        return redirect("/admin-incidents")

    try:

        latitude = float(latitude)

        longitude = float(longitude)

    except ValueError:

        return redirect("/admin-incidents")

    if not (-90 <= latitude <= 90):

        return redirect("/admin-incidents")

    if not (-180 <= longitude <= 180):

        return redirect("/admin-incidents")

    incident_data = {

        "category": category,

        "location": location,

        "latitude": latitude,

        "longitude": longitude,

        "description": description,

        "status": "Active",

        "created_at": datetime.now(),

        "created_by": "admin",

        "admin_username":
            session.get("admin_username")
    }

    incidents.insert_one(
        incident_data
    )

    send_nearby_push_notifications(
        latitude,
        longitude,
        category,
        location,
        "Admin Incident"
    )

    return redirect("/admin-incidents")


# ==========================================
# EDIT ADMIN INCIDENT
# ==========================================

@app.route(
    "/admin-incident/<incident_id>/edit",
    methods=["POST"]
)
def edit_incident(incident_id):

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    try:

        incident_object_id = ObjectId(
            incident_id
        )

    except Exception:

        return redirect("/admin-incidents")

    category = request.form.get(
        "category",
        ""
    ).strip()

    location = request.form.get(
        "location",
        ""
    ).strip()

    description = request.form.get(
        "description",
        ""
    ).strip()

    latitude = request.form.get(
        "latitude",
        ""
    ).strip()

    longitude = request.form.get(
        "longitude",
        ""
    ).strip()

    if not category or not location or not description:

        return redirect("/admin-incidents")

    try:

        latitude = float(latitude)

        longitude = float(longitude)

    except ValueError:

        return redirect("/admin-incidents")

    if not (-90 <= latitude <= 90):

        return redirect("/admin-incidents")

    if not (-180 <= longitude <= 180):

        return redirect("/admin-incidents")

    incidents.update_one(
        {
            "_id": incident_object_id
        },
        {
            "$set": {

                "category": category,

                "location": location,

                "latitude": latitude,

                "longitude": longitude,

                "description": description,

                "updated_at": datetime.now(),

                "updated_by":
                    session.get(
                        "admin_username"
                    )
            }
        }
    )

    return redirect("/admin-incidents")


# ==========================================
# DELETE ADMIN INCIDENT
# ==========================================

@app.route(
    "/admin-incident/<incident_id>/delete",
    methods=["POST"]
)
def delete_incident(incident_id):

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    try:

        incident_object_id = ObjectId(
            incident_id
        )

    except Exception:

        return redirect("/admin-incidents")

    incidents.delete_one({
        "_id": incident_object_id
    })

    return redirect("/admin-incidents")


# ==========================================
# ADMIN SAFETY MAP
# ==========================================

@app.route("/admin-map")
def admin_map():

    if not session.get("admin_logged_in"):

        return redirect("/admin-login")

    return render_template(
        "admin_map.html",

        admin_username=session.get(
            "admin_username"
        )
    )


# ==========================================
# ADMIN MAP REPORTS API
# ==========================================

@app.route("/api/admin-reports")
def admin_reports():

    if not session.get("admin_logged_in"):

        return {
            "error": "Unauthorized"
        }, 401

    approved_reports = reports.find({
        "status": "Approved"
    })

    report_list = []

    for report in approved_reports:

        report_list.append({

            "category": report.get(
                "category",
                ""
            ),

            "location": report.get(
                "location",
                ""
            ),

            "latitude": report.get(
                "latitude"
            ),

            "longitude": report.get(
                "longitude"
            ),

            "description": report.get(
                "description",
                ""
            ),

            "status": report.get(
                "status",
                ""
            )

        })

    return {
        "reports": report_list
    }


# ==========================================
# ADMIN INCIDENTS API
# ==========================================

@app.route("/api/admin-incidents")
def admin_incidents_api():

    if not session.get("admin_logged_in"):

        return {
            "error": "Unauthorized"
        }, 401

    incident_documents = incidents.find({
        "status": "Active"
    })

    incident_list = []

    for incident in incident_documents:

        incident_list.append({

            "category": incident.get(
                "category",
                ""
            ),

            "location": incident.get(
                "location",
                ""
            ),

            "latitude": incident.get(
                "latitude"
            ),

            "longitude": incident.get(
                "longitude"
            ),

            "description": incident.get(
                "description",
                ""
            ),

            "status": incident.get(
                "status",
                "Active"
            )

        })

    return {
        "incidents": incident_list
    }


# ==========================================
# USER MAP REPORTS API
# ==========================================

@app.route("/api/user-reports")
def user_reports():

    if "user" not in session:

        return {
            "error": "Unauthorized"
        }, 401

    approved_reports = reports.find({
        "status": "Approved"
    })

    report_list = []

    for report in approved_reports:

        report_list.append({

            "category": report.get(
                "category",
                ""
            ),

            "location": report.get(
                "location",
                ""
            ),

            "latitude": report.get(
                "latitude"
            ),

            "longitude": report.get(
                "longitude"
            ),

            "description": report.get(
                "description",
                ""
            ),

            "status": report.get(
                "status",
                ""
            )

        })

    return {
        "reports": report_list
    }


# ==========================================
# USER MAP ADMIN INCIDENTS API
# ==========================================

@app.route("/api/user-incidents")
def user_incidents():

    if "user" not in session:

        return {
            "error": "Unauthorized"
        }, 401

    incident_documents = incidents.find({
        "status": "Active"
    })

    incident_list = []

    for incident in incident_documents:

        incident_list.append({

            "category": incident.get(
                "category",
                ""
            ),

            "location": incident.get(
                "location",
                ""
            ),

            "latitude": incident.get(
                "latitude"
            ),

            "longitude": incident.get(
                "longitude"
            ),

            "description": incident.get(
                "description",
                ""
            ),

            "status": incident.get(
                "status",
                "Active"
            )

        })

    return {
        "incidents": incident_list
    }


# ==========================================
# ADMIN LOGOUT
# ==========================================

@app.route("/admin-logout")
def admin_logout():

    session.pop(
        "admin_logged_in",
        None
    )

    session.pop(
        "admin_username",
        None
    )

    return redirect("/admin-login")


# ==========================================
# USER LOGOUT
# ==========================================

@app.route("/logout")
def logout():

    session.clear()

    return redirect("/login")


# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
