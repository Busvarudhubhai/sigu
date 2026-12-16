import math
import os
import re
from datetime import datetime
from functools import wraps
import psycopg
from psycopg.rows import dict_row
from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "cptc-bus-tracker-demo-secret-key")

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not set. Point it at a PostgreSQL database.")

# Central Polytechnic College (CPTC), Taramani, Chennai
CPTC_CENTER = {
    "lat": 13.0000,
    "lng": 80.2469,
    "gate_lat": 13.0012,
    "gate_lng": 80.2465,
    "name": "Central Polytechnic College (CPTC), Taramani",
}


class Row(dict):
    """Dict row that also supports positional access, e.g. row[0]."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class Cursor:
    def __init__(self, cur):
        self._cur = cur
        self.lastrowid = None

    def execute(self, sql, params=()):
        sql = sql.replace("?", "%s")
        is_insert = sql.lstrip().upper().startswith("INSERT")
        if is_insert and "RETURNING" not in sql.upper():
            sql += " RETURNING id"
        self._cur.execute(sql, params)
        if is_insert:
            row = self._cur.fetchone()
            self.lastrowid = row["id"] if row else None
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


class Connection:
    """Small wrapper giving a PostgreSQL connection the sqlite3-style API used below."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return Cursor(self._conn.cursor())

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def get_db_connection():
    """Open a PostgreSQL connection with dictionary-like row access."""
    return Connection(
        psycopg.connect(
            DATABASE_URL,
            row_factory=lambda cur: (
                lambda values: Row(zip([c.name for c in cur.description], values))
            ),
        )
    )


def haversine_km(lat1, lng1, lat2, lng2):
    """Calculate great-circle distance in kilometers between two lat/lng points."""
    earth_radius_km = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return earth_radius_km * c


def init_db():
    """Create SQLite tables if they do not exist."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS routes (
            id SERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            color TEXT NOT NULL,
            description TEXT DEFAULT ''
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS stops (
            id SERIAL PRIMARY KEY,
            route_id INTEGER NOT NULL,
            stop_order INTEGER NOT NULL,
            name TEXT NOT NULL,
            lat DOUBLE PRECISION NOT NULL,
            lng DOUBLE PRECISION NOT NULL,
            FOREIGN KEY (route_id) REFERENCES routes (id)
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS buses (
            id SERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            route_id INTEGER NOT NULL,
            current_lat DOUBLE PRECISION NOT NULL,
            current_lng DOUBLE PRECISION NOT NULL,
            next_stop_index INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'On Time',
            crowd_level TEXT NOT NULL DEFAULT 'Seats Available',
            updated_at TEXT NOT NULL,
            FOREIGN KEY (route_id) REFERENCES routes (id)
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            display_name TEXT NOT NULL
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS students (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL UNIQUE,
            roll_number TEXT NOT NULL UNIQUE,
            department TEXT NOT NULL,
            year TEXT NOT NULL,
            phone TEXT NOT NULL,
            route_id INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id),
            FOREIGN KEY (route_id) REFERENCES routes (id)
        )
        """
    )

    conn.commit()
    conn.close()


def seed_users():
    """Populate default demo users if the users table is empty."""
    conn = get_db_connection()
    cursor = conn.cursor()
    existing_users = cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if existing_users == 0:
        demo_users = [
            ("student", "student123", "student", "CPTC Student"),
            ("driver", "driver123", "driver", "Bus Driver"),
            ("admin", "admin123", "admin", "Transport Admin"),
        ]
        for username, raw_pw, role, display_name in demo_users:
            cursor.execute(
                """
                INSERT INTO users (username, password_hash, role, display_name)
                VALUES (?, ?, ?, ?)
                """,
                (username, generate_password_hash(raw_pw), role, display_name),
            )
        conn.commit()
    conn.close()


def seed_data():
    """Populate initial routes, stops, and buses on first run."""
    seed_users()

    conn = get_db_connection()
    cursor = conn.cursor()

    routes_seed = [
        {
            "name": "Route 1: North OMR & Adyar Loop",
            "color": "#2563eb",  # Blue
            "description": "Closed loop from CPTC via V.H.S., Madhya Kailash, Kasturba Nagar & Indira Nagar",
            "bus_name": "CPTC Bus 1",
            "stops": [
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
                ("V.H.S. Stop", 13.0045, 80.2468),
                ("Madhya Kailash", 13.0064, 80.2484),
                ("Kasturba Nagar MRTS", 13.0061, 80.2510),
                ("Indira Nagar MRTS", 13.0020, 80.2496),
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
            ],
        },
        {
            "name": "Route 2: South OMR & Tidel Park Loop",
            "color": "#16a34a",  # Green
            "description": "Closed loop from CPTC via Kazhikundram, Tidel Park, Tiruvanmiyur & Taramani MRTS",
            "bus_name": "CPTC Bus 2",
            "stops": [
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
                ("Kazhikundram", 12.9985, 80.2475),
                ("Tidel Park", 12.9895, 80.2494),
                ("Tiruvanmiyur MRTS", 12.9894, 80.2514),
                ("Taramani MRTS", 12.9810, 80.2478),
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
            ],
        },
        {
            "name": "Route 3: Taramani & Velachery Link Loop",
            "color": "#ea580c",  # Orange
            "description": "Closed loop from CPTC via Taramani 100 Feet Road, Bus Terminus & Anbalagan Nagar",
            "bus_name": "CPTC Bus 3",
            "stops": [
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
                ("Taramani 100 Feet Road", 12.9830, 80.2360),
                ("Taramani Bus Terminus", 12.9785, 80.2435),
                ("Anbalagan Nagar", 12.9805, 80.2442),
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
            ],
        },
        {
            "name": "Route 4: Guindy & Anna University Loop",
            "color": "#9333ea",  # Purple
            "description": "Closed loop from CPTC via Kotturpuram, Anna University & Guindy Railway Station",
            "bus_name": "CPTC Bus 4",
            "stops": [
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
                ("Kotturpuram", 13.0215, 80.2410),
                ("Anna University", 13.0107, 80.2355),
                ("Guindy Railway Station", 13.0067, 80.2206),
                ("Adyar Gate Junction", 13.0095, 80.2420),
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
            ],
        },
        {
            "name": "Route 5: Adyar & Besant Nagar Loop",
            "color": "#dc2626",  # Red
            "description": "Closed loop from CPTC via Adyar Signal, Besant Nagar & Tiruvanmiyur MRTS",
            "bus_name": "CPTC Bus 5",
            "stops": [
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
                ("Adyar Signal", 13.0067, 80.2574),
                ("Besant Nagar", 13.0002, 80.2668),
                ("Elliot's Beach", 13.0006, 80.2720),
                ("Tiruvanmiyur MRTS", 12.9894, 80.2514),
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
            ],
        },
        {
            "name": "Route 6: Velachery & Madipakkam Loop",
            "color": "#0891b2",  # Cyan
            "description": "Closed loop from CPTC via Velachery MRTS, Phoenix Mall & Madipakkam",
            "bus_name": "CPTC Bus 6",
            "stops": [
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
                ("Velachery MRTS", 12.9815, 80.2180),
                ("Phoenix Marketcity", 12.9918, 80.2180),
                ("Madipakkam", 12.9626, 80.1986),
                ("Taramani Bus Terminus", 12.9785, 80.2435),
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
            ],
        },
        {
            "name": "Route 7: Perungudi & Sholinganallur OMR Loop",
            "color": "#ca8a04",  # Gold
            "description": "Closed loop from CPTC via Perungudi, Thoraipakkam & Sholinganallur on OMR",
            "bus_name": "CPTC Bus 7",
            "stops": [
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
                ("Perungudi", 12.9654, 80.2461),
                ("Thoraipakkam", 12.9396, 80.2354),
                ("Sholinganallur", 12.9010, 80.2279),
                ("Tidel Park", 12.9895, 80.2494),
                ("CPTC Main Gate / W.P.T.", 13.0012, 80.2465),
            ],
        },
    ]

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for route in routes_seed:
        if cursor.execute(
            "SELECT 1 FROM routes WHERE name = ?", (route["name"],)
        ).fetchone():
            continue
        cursor.execute(
            "INSERT INTO routes (name, color, description) VALUES (?, ?, ?)",
            (route["name"], route["color"], route["description"]),
        )
        route_id = cursor.lastrowid

        for idx, (stop_name, lat, lng) in enumerate(route["stops"]):
            cursor.execute(
                """
                INSERT INTO stops (route_id, stop_order, name, lat, lng)
                VALUES (?, ?, ?, ?, ?)
                """,
                (route_id, idx, stop_name, lat, lng),
            )

        first_stop = route["stops"][0]
        next_idx = 1 if len(route["stops"]) > 1 else 0
        cursor.execute(
            """
            INSERT INTO buses (
                name, route_id, current_lat, current_lng,
                next_stop_index, status, crowd_level, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                route["bus_name"],
                route_id,
                first_stop[1],
                first_stop[2],
                next_idx,
                "On Time",
                "Seats Available",
                now,
            ),
        )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            display_name TEXT NOT NULL
        )
        """
    )

    conn.commit()
    conn.close()


# Ensure database and seed data exist on startup
init_db()
seed_data()


def login_required(allowed_roles=None):
    """Protect page and API routes by session authentication and optional role check."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            user_role = session.get("role")
            if not session.get("user_id"):
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required"}), 401
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login", next=request.path))
            if allowed_roles and user_role not in allowed_roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Access denied for your role"}), 403
                flash("You do not have permission to access that page.", "danger")
                return redirect(url_for_role(user_role))
            return view_func(*args, **kwargs)
        return wrapped
    return decorator


def url_for_role(role):
    """Return the default landing page URL for a given user role."""
    if role == "driver":
        return url_for("driver")
    if role == "admin":
        return url_for("admin")
    return url_for("index")


# ---------------------------------------------------------------------------
# Auth Routes
# ---------------------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():
    """Login page for Student, Driver, and Admin."""
    if session.get("user_id") and request.method == "GET":
        return redirect(url_for_role(session.get("role")))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        selected_role = (request.form.get("role") or "").strip()

        conn = get_db_connection()
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        conn.close()

        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid username or password.", "danger")
            return render_template("login.html", selected_role=selected_role or "student")

        if selected_role and user["role"] != selected_role:
            flash(
                f"This account belongs to the '{user['role'].title()}' role, not '{selected_role.title()}'.",
                "danger",
            )
            return render_template("login.html", selected_role=selected_role)

        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["role"] = user["role"]
        session["display_name"] = user["display_name"]

        next_url = request.args.get("next")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect(url_for_role(user["role"]))

    role_hint = request.args.get("role", "student")
    return render_template("login.html", selected_role=role_hint)


@app.route("/signup", methods=["GET", "POST"])
def signup():
    """Self-service account creation for students."""
    if session.get("user_id"):
        return redirect(url_for_role(session.get("role")))

    conn = get_db_connection()
    routes = conn.execute("SELECT id, name FROM routes ORDER BY id").fetchall()

    if request.method == "POST":
        f = {k: (request.form.get(k) or "").strip() for k in
             ("full_name", "username", "roll_number", "department", "year", "phone", "route_id")}
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""

        error = None
        if not all(f[k] for k in ("full_name", "username", "roll_number", "department", "year", "phone")):
            error = "Please fill in all required fields."
        elif len(password) < 6:
            error = "Password must be at least 6 characters."
        elif password != confirm:
            error = "Passwords do not match."
        elif not re.fullmatch(r"[0-9+\- ]{7,15}", f["phone"]):
            error = "Enter a valid phone number."
        elif conn.execute("SELECT 1 FROM users WHERE username = ?", (f["username"],)).fetchone():
            error = "That username is already taken."
        elif conn.execute("SELECT 1 FROM students WHERE roll_number = ?", (f["roll_number"],)).fetchone():
            error = "An account with that roll number already exists."

        if error:
            conn.close()
            flash(error, "danger")
            return render_template("signup.html", routes=routes, form=f)

        route_id = int(f["route_id"]) if f["route_id"].isdigit() else None
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES (?, ?, 'student', ?)",
            (f["username"], generate_password_hash(password), f["full_name"]),
        )
        conn.execute(
            """
            INSERT INTO students (user_id, roll_number, department, year, phone, route_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (cur.lastrowid, f["roll_number"], f["department"], f["year"], f["phone"],
             route_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()
        conn.close()
        flash("Account created. Please sign in.", "success")
        return redirect(url_for("login", role="student"))

    conn.close()
    return render_template("signup.html", routes=routes, form={})


@app.route("/logout")
def logout():
    """Clear the user session and return to login."""
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Page Routes
# ---------------------------------------------------------------------------

@app.route("/")
@login_required(["student", "driver", "admin"])
def index():
    """Student Live Map Page."""
    return render_template("index.html", cptc=CPTC_CENTER)


@app.route("/driver")
@login_required(["driver", "admin"])
def driver():
    """Driver / Demo Simulator Page."""
    return render_template("driver.html")


@app.route("/students")
@login_required(["driver", "admin"])
def students():
    """Student details, visible to drivers and admins."""
    q = (request.args.get("q") or "").strip()
    sql = """
        SELECT students.*, users.username, users.display_name,
               routes.name AS route_name, routes.color AS route_color
        FROM students
        JOIN users ON students.user_id = users.id
        LEFT JOIN routes ON students.route_id = routes.id
    """
    params = []
    if q:
        sql += """ WHERE users.display_name ILIKE ? OR students.roll_number ILIKE ?
                   OR students.department ILIKE ? OR users.username ILIKE ?"""
        params = [f"%{q}%"] * 4
    sql += " ORDER BY users.display_name"
    conn = get_db_connection()
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return render_template("students.html", students=rows, q=q)


@app.route("/admin")
@login_required(["admin"])
def admin():
    """Simple Admin Page showing buses, stops, and reset/add controls."""
    conn = get_db_connection()
    buses = conn.execute(
        """
        SELECT buses.*, routes.name AS route_name, routes.color AS route_color
        FROM buses
        JOIN routes ON buses.route_id = routes.id
        ORDER BY buses.id
        """
    ).fetchall()
    routes = conn.execute("SELECT * FROM routes ORDER BY id").fetchall()
    stops = conn.execute(
        """
        SELECT stops.*, routes.name AS route_name, routes.color AS route_color
        FROM stops
        JOIN routes ON stops.route_id = routes.id
        ORDER BY stops.route_id, stops.stop_order
        """
    ).fetchall()
    conn.close()
    return render_template("admin.html", buses=buses, routes=routes, stops=stops)


# ---------------------------------------------------------------------------
# REST API Routes
# ---------------------------------------------------------------------------

@app.route("/api/routes", methods=["GET"])
def api_get_routes():
    """Return all bus routes with their ordered stops."""
    conn = get_db_connection()
    routes = conn.execute("SELECT * FROM routes ORDER BY id").fetchall()
    result = []
    for r in routes:
        stops = conn.execute(
            "SELECT * FROM stops WHERE route_id = ? ORDER BY stop_order",
            (r["id"],),
        ).fetchall()
        result.append(
            {
                "id": r["id"],
                "name": r["name"],
                "color": r["color"],
                "description": r["description"],
                "stops": [dict(s) for s in stops],
            }
        )
    conn.close()
    return jsonify(result)


@app.route("/api/buses", methods=["GET"])
def api_get_buses():
    """Return all active buses with live coordinates, next stop, and ETA."""
    route_id = request.args.get("route_id", type=int)
    conn = get_db_connection()

    query = """
        SELECT buses.*, routes.name AS route_name, routes.color AS route_color
        FROM buses
        JOIN routes ON buses.route_id = routes.id
    """
    params = []
    if route_id:
        query += " WHERE buses.route_id = ?"
        params.append(route_id)
    query += " ORDER BY buses.id"

    buses = conn.execute(query, params).fetchall()
    result = []

    for b in buses:
        stops = conn.execute(
            "SELECT * FROM stops WHERE route_id = ? ORDER BY stop_order",
            (b["route_id"],),
        ).fetchall()

        total_stops = len(stops)
        next_idx = b["next_stop_index"]
        if total_stops > 0:
            safe_idx = min(max(next_idx, 0), total_stops - 1)
            next_stop = stops[safe_idx]
            next_stop_name = next_stop["name"]
            next_stop_lat = next_stop["lat"]
            next_stop_lng = next_stop["lng"]
            dist_km = haversine_km(
                b["current_lat"], b["current_lng"], next_stop_lat, next_stop_lng
            )

            # Determine Outbound (leaving CPTC) vs Inbound (returning to CPTC)
            midpoint = (total_stops - 1) / 2.0
            direction = "Outbound" if safe_idx <= midpoint else "Inbound to CPTC"

            # Total remaining distance along the loop back to CPTC (final stop)
            cptc_dist_km = dist_km
            for i in range(safe_idx, total_stops - 1):
                cptc_dist_km += haversine_km(
                    stops[i]["lat"],
                    stops[i]["lng"],
                    stops[i + 1]["lat"],
                    stops[i + 1]["lng"],
                )
        else:
            next_stop_name = "N/A"
            next_stop_lat = b["current_lat"]
            next_stop_lng = b["current_lng"]
            dist_km = 0.0
            cptc_dist_km = 0.0
            direction = "Outbound"

        # Simple speed math: 25 km/h when On Time, 12 km/h during Traffic Delay
        speed_kmh = 12.0 if b["status"] == "Traffic Delay" else 25.0
        if dist_km < 0.05:
            eta_minutes = 0
            eta_text = "Arriving now"
        else:
            eta_minutes = max(1, round((dist_km / speed_kmh) * 60))
            eta_text = f"{eta_minutes} min"

        if cptc_dist_km < 0.05:
            cptc_eta_minutes = 0
            cptc_eta_text = "At CPTC"
        else:
            cptc_eta_minutes = max(1, round((cptc_dist_km / speed_kmh) * 60))
            cptc_eta_text = f"{cptc_eta_minutes} min"

        result.append(
            {
                "id": b["id"],
                "name": b["name"],
                "route_id": b["route_id"],
                "route_name": b["route_name"],
                "route_color": b["route_color"],
                "direction": direction,
                "current_lat": round(b["current_lat"], 6),
                "current_lng": round(b["current_lng"], 6),
                "next_stop_index": b["next_stop_index"],
                "next_stop_name": next_stop_name,
                "next_stop_lat": next_stop_lat,
                "next_stop_lng": next_stop_lng,
                "total_stops": total_stops,
                "distance_km": round(dist_km, 2),
                "eta_minutes": eta_minutes,
                "eta_text": eta_text,
                "cptc_distance_km": round(cptc_dist_km, 2),
                "cptc_eta_minutes": cptc_eta_minutes,
                "cptc_eta_text": cptc_eta_text,
                "status": b["status"],
                "crowd_level": b["crowd_level"],
                "updated_at": b["updated_at"],
            }
        )

    conn.close()
    return jsonify(result)


@app.route("/api/buses", methods=["POST"])
@login_required(["admin"])
def api_add_bus():
    """Add a new bus and place it at the starting stop of its route."""
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    route_id = data.get("route_id")
    status = data.get("status", "On Time")
    crowd_level = data.get("crowd_level", "Seats Available")

    if not name or not route_id:
        return jsonify({"error": "Bus name and route_id are required."}), 400

    conn = get_db_connection()
    first_stop = conn.execute(
        "SELECT * FROM stops WHERE route_id = ? ORDER BY stop_order LIMIT 1",
        (route_id,),
    ).fetchone()

    if not first_stop:
        conn.close()
        return jsonify({"error": "Selected route has no stops."}), 404

    stop_count = conn.execute(
        "SELECT COUNT(*) FROM stops WHERE route_id = ?", (route_id,)
    ).fetchone()[0]
    next_idx = 1 if stop_count > 1 else 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO buses (
            name, route_id, current_lat, current_lng,
            next_stop_index, status, crowd_level, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            name,
            route_id,
            first_stop["lat"],
            first_stop["lng"],
            next_idx,
            status,
            crowd_level,
            now,
        ),
    )
    new_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return jsonify({"message": "Bus added successfully", "id": new_id}), 201


@app.route("/api/buses/<int:bus_id>/update", methods=["POST"])
@login_required(["driver", "admin"])
def api_update_bus(bus_id):
    """Update live coordinates, next stop index, status, or crowd level for a bus."""
    data = request.get_json(silent=True) or {}
    conn = get_db_connection()
    bus = conn.execute("SELECT * FROM buses WHERE id = ?", (bus_id,)).fetchone()
    if not bus:
        conn.close()
        return jsonify({"error": "Bus not found"}), 404

    current_lat = data.get("current_lat", bus["current_lat"])
    current_lng = data.get("current_lng", bus["current_lng"])
    next_stop_index = data.get("next_stop_index", bus["next_stop_index"])
    status = data.get("status", bus["status"])
    crowd_level = data.get("crowd_level", bus["crowd_level"])
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn.execute(
        """
        UPDATE buses
        SET current_lat = ?, current_lng = ?, next_stop_index = ?,
            status = ?, crowd_level = ?, updated_at = ?
        WHERE id = ?
        """,
        (current_lat, current_lng, next_stop_index, status, crowd_level, now, bus_id),
    )
    conn.commit()
    conn.close()

    return jsonify({"message": "Bus updated", "id": bus_id, "updated_at": now})


@app.route("/api/admin/reset", methods=["POST"])
@login_required(["admin"])
def api_reset_buses():
    """Reset all buses to their route's first stop for a fresh demo."""
    conn = get_db_connection()
    buses = conn.execute("SELECT * FROM buses").fetchall()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for b in buses:
        stops = conn.execute(
            "SELECT * FROM stops WHERE route_id = ? ORDER BY stop_order",
            (b["route_id"],),
        ).fetchall()
        if stops:
            first_stop = stops[0]
            next_idx = 1 if len(stops) > 1 else 0
            conn.execute(
                """
                UPDATE buses
                SET current_lat = ?, current_lng = ?, next_stop_index = ?,
                    status = 'On Time', crowd_level = 'Seats Available', updated_at = ?
                WHERE id = ?
                """,
                (first_stop["lat"], first_stop["lng"], next_idx, now, b["id"]),
            )

    conn.commit()
    conn.close()
    return jsonify({"message": "All bus positions reset to starting stops."})


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
