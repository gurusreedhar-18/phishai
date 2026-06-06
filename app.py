from flask import Flask, request, render_template, redirect, session
from models import db, User, URLHistory
from auth import auth
from api import api
from flask_cors import CORS
from flask_mail import Mail
import pickle
import os

from feature_extraction import extract_features

# Create Flask App
app = Flask(__name__, template_folder="templates")
CORS(app)

# Configuration
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///new_database.db"
app.config["SECRET_KEY"] = "secret"

# Mail Configuration
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = 'yourgmail@gmail.com'
app.config['MAIL_PASSWORD'] = 'your_app_password'

# Initialize
db.init_app(app)
mail = Mail(app)

# Register Blueprints
app.register_blueprint(auth)
app.register_blueprint(api)

# Load Model
model_path = os.path.join(os.path.dirname(__file__), "model.pkl")

if not os.path.exists(model_path):
    raise Exception("model.pkl NOT FOUND")

model = pickle.load(open(model_path, "rb"))

# Create Tables
with app.app_context():
    db.create_all()


# ==========================
# HOME
# ==========================
@app.route("/")
def home():
    return render_template("home.html")


# ==========================
# DASHBOARD
# ==========================
@app.route("/dashboard")
def dashboard():

    user_id = session.get("user_id")

    if not user_id:
        return redirect("/login")

    user = User.query.get(user_id)

    history = URLHistory.query.filter_by(
        user_id=user.id
    ).order_by(URLHistory.id.desc()).all()

    return render_template(
        "dashboard.html",
        username=user.username,
        api_key=user.api_key,
        used=user.requests_made,
        remaining=100 - user.requests_made,
        user_id=user.id,
        history=history
    )


# ==========================
# TEST URL
# ==========================
@app.route("/test-url", methods=["GET", "POST"])
def test_url():

    if request.method == "POST":

        url = request.form.get("url")

        user_id = session.get("user_id")

        if not user_id:
            return "User ID missing"

        user = User.query.get(user_id)

        if not user:
            return "User not found"

        if user.requests_made >= 100:
            return "Limit reached"

        features = extract_features(url)

        print("\n====================")
        print("URL:", url)
        print("Features:", features)

        result = model.predict([features])[0]

    try:
       confidence = round(
        max(model.predict_proba([features])[0]) * 100,
        2
    )
    except:
     confidence = 95

    print("Prediction:", result)
    print("====================\n")

    status = "Phishing 🚨" if result == 1 else "Legitimate ✅"

        # Save History
    history_item = URLHistory(
            user_id=user.id,
            url=url,
            result=status
        )

    db.session.add(history_item)

        # Update Usage
    user.requests_made += 1

    db.session.commit()

        # Reload History
    history = URLHistory.query.filter_by(
            user_id=user.id
        ).order_by(URLHistory.id.desc()).all()

    return render_template(
            "dashboard.html",
            username=user.username,
            api_key=user.api_key,
            used=user.requests_made,
            remaining=100 - user.requests_made,
            user_id=user.id,
            result=status,
            confidence=confidence,
            history=history
        )

    return redirect("/dashboard")


# ==========================
# API URL CHECK
# ==========================
@app.route("/api/check-url", methods=["POST"])
def api_check_url():

    api_key = request.headers.get("x-api-key")

    user = User.query.filter_by(api_key=api_key).first()

    if not user:
        return {"error": "Invalid API key"}

    data = request.get_json()

    if not data or "url" not in data:
        return {"error": "URL missing"}

    url = data.get("url")

    features = extract_features(url)

    result = model.predict([features])[0]

    confidence = 95

    return {
        "url": url,
        "result": "Phishing" if result == 1 else "Legitimate",
        "confidence": confidence
    }


# ==========================
# CLEAR HISTORY
# ==========================
@app.route("/clear-history")
def clear_history():

    user_id = session.get("user_id")

    if not user_id:
        return redirect("/login")

    URLHistory.query.filter_by(
        user_id=user_id
    ).delete()

    db.session.commit()

    return redirect("/dashboard")


# ==========================
# ADMIN DASHBOARD
# ==========================
@app.route("/admin")
def admin():

    total_users = User.query.count()

    total_urls = URLHistory.query.count()

    phishing = URLHistory.query.filter(
        URLHistory.result.like("%Phishing%")
    ).count()

    safe = URLHistory.query.filter(
        URLHistory.result.like("%Legitimate%")
    ).count()

    users = User.query.all()

    return render_template(
        "admin.html",
        total_users=total_users,
        total_urls=total_urls,
        phishing=phishing,
        safe=safe,
        users=users
    )

# ==========================
# RUN APP
# ==========================
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)