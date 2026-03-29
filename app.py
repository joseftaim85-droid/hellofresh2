from flask import Flask, render_template, request, redirect, url_for, flash
import sqlite3
from datetime import datetime

app = Flask(__name__)
app.secret_key = "supersecretkey"  # for flash messages

DB_PATH = "hellofresh_wms_v5.db"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS palettes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            palette_id TEXT,
            type TEXT,
            quantity INTEGER,
            day_code TEXT,
            location TEXT,
            created_at TIMESTAMP,
            UNIQUE(palette_id, type, day_code, location)
        );
        CREATE TABLE IF NOT EXISTS expeditions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camion TEXT,
            transporteur TEXT,
            conducteur TEXT,
            heure_depart TEXT,
            heure_arrivee TEXT,
            plaque TEXT,
            date_envoi TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS expedition_items (
            expedition_id INTEGER,
            palette_id TEXT,
            type_palette TEXT,
            quantite_envoyee INTEGER,
            FOREIGN KEY(expedition_id) REFERENCES expeditions(id)
        );
    """)
    conn.commit()
    conn.close()


# ===================== ROUTES ==============================

@app.route("/")
def home():
    return redirect(url_for("stock"))


# ---------- STOCK -----------------------------------------

@app.route("/stock", methods=["GET", "POST"])
def stock():
    conn = get_db()
    cur = conn.cursor()

    if request.method == "POST":
        pid = request.form.get("pid", "").strip()
        qty_str = request.form.get("qty", "").strip()
        day = request.form.get("day", "").strip()
        loc = request.form.get("loc", "").strip()
        type_p = request.form.get("type", "").strip()

        if not pid or not qty_str.isdigit():
            flash("ID palette et quantité valides requis", "error")
        else:
            qty = int(qty_str)
            # check if exists
            cur.execute(
                "SELECT quantity FROM palettes WHERE palette_id=? AND type=? AND day_code=? AND location=?",
                (pid, type_p, day, loc)
            )
            exist = cur.fetchone()
            now = datetime.now().strftime("%Y-%m-%d %H:%M")
            if exist:
                cur.execute(
                    "UPDATE palettes SET quantity = quantity + ?, created_at=? WHERE palette_id=? AND type=? AND day_code=? AND location=?",
                    (qty, now, pid, type_p, day, loc)
                )
            else:
                cur.execute(
                    "INSERT INTO palettes (palette_id,type,quantity,day_code,location,created_at) VALUES (?,?,?,?,?,?)",
                    (pid, type_p, qty, day, loc, now)
                )
            conn.commit()
            flash("Palette ajoutée au stock", "success")

    # list stock
    rows = cur.execute(
        "SELECT palette_id, type, quantity, day_code, location, created_at FROM palettes"
    ).fetchall()
    conn.close()
    return render_template("stock.html", palettes=rows)


@app.route("/stock/delete", methods=["POST"])
def delete_stock():
    pid = request.form.get("pid")
    type_p = request.form.get("type")
    day = request.form.get("day")
    loc = request.form.get("loc")

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "DELETE FROM palettes WHERE palette_id=? AND type=? AND day_code=? AND location=?",
        (pid, type_p, day, loc)
    )
    conn.commit()
    conn.close()
    flash("Palette supprimée du stock", "success")
    return redirect(url_for("stock"))


# ---------- EXPÉDITION ------------------------------------

@app.route("/expedition", methods=["GET", "POST"])
def expedition():
    conn = get_db()
    cur = conn.cursor()

    # staged palettes are kept in a temp table in DB or we can simulate via POST
    # For simplicity, we handle everything in one POST "finalize" with selected items.

    # Load stock for expedition view
    stock_rows = cur.execute(
        "SELECT palette_id, quantity, type, day_code FROM palettes"
    ).fetchall()

    if request.method == "POST":
        # finalize shipment
        camion = request.form.get("camion")
        transporteur = request.form.get("transporteur")
        conducteur = request.form.get("conducteur")
        plaque = request.form.get("plaque")
        depart = request.form.get("depart")
        arrivee = request.form.get("arrivee")

        # palettes sent: arrays
        p_ids = request.form.getlist("palette_id")
        p_types = request.form.getlist("type_palette")
        p_days = request.form.getlist("day_code")
        p_qtys = request.form.getlist("qty_env")

        staged = []
        for pid, tp, day, q in zip(p_ids, p_types, p_days, p_qtys):
            if q.strip().isdigit() and int(q) > 0:
                staged.append((pid, tp, day, int(q)))

        if not staged:
            flash("Aucune palette sélectionnée pour l'expédition", "error")
            conn.close()
            return redirect(url_for("expedition"))

        # check stock
        for pid, tp, day, q in staged:
            cur.execute(
                "SELECT quantity FROM palettes WHERE palette_id=? AND type=? AND day_code=?",
                (pid, tp, day)
            )
            row = cur.fetchone()
            if not row or row["quantity"] < q:
                flash(f"Pas assez de stock pour {pid} ({tp}, {day})", "error")
                conn.close()
                return redirect(url_for("expedition"))

        # insert expedition
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        cur.execute(
            "INSERT INTO expeditions (camion, transporteur, conducteur, plaque, heure_depart, heure_arrivee, date_envoi) VALUES (?,?,?,?,?,?,?)",
            (camion, transporteur, conducteur, plaque, depart, arrivee, now)
        )
        exp_id = cur.lastrowid

        # insert items + update stock
        for pid, tp, day, q in staged:
            cur.execute(
                "INSERT INTO expedition_items (expedition_id, palette_id, type_palette, quantite_envoyee) VALUES (?,?,?,?)",
                (exp_id, pid, tp, q)
            )
            cur.execute(
                "UPDATE palettes SET quantity = quantity - ? WHERE palette_id=? AND type=? AND day_code=?",
                (q, pid, tp, day)
            )

        cur.execute("DELETE FROM palettes WHERE quantity <= 0")
        conn.commit()
        conn.close()
        flash("Camion expédié avec succès", "success")
        return redirect(url_for("expedition"))

    conn.close()
    return render_template("expedition.html", stock=stock_rows)


# ---------- HISTORIQUE ------------------------------------

@app.route("/history")
def history():
    conn = get_db()
    cur = conn.cursor()
    rows = cur.execute("""
        SELECT e.id, e.camion, e.transporteur, e.date_envoi, COUNT(i.palette_id) AS nb_palettes
        FROM expeditions e
        LEFT JOIN expedition_items i ON e.id = i.expedition_id
        GROUP BY e.id
        ORDER BY e.id DESC
    """).fetchall()
    conn.close()
    return render_template("history.html", expeditions=rows)


@app.route("/history/delete", methods=["POST"])
def delete_expedition():
    exp_id = request.form.get("exp_id")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM expedition_items WHERE expedition_id=?", (exp_id,))
    cur.execute("DELETE FROM expeditions WHERE id=?", (exp_id,))
    conn.commit()
    conn.close()
    flash("Expédition supprimée", "success")
    return redirect(url_for("history"))


@app.route("/history/<int:exp_id>")
def expedition_details(exp_id):
    conn = get_db()
    cur = conn.cursor()

    info = cur.execute(
        "SELECT camion, transporteur, conducteur, plaque, heure_depart, heure_arrivee, date_envoi FROM expeditions WHERE id=?",
        (exp_id,)
    ).fetchone()

    items = cur.execute("""
        SELECT ei.palette_id, ei.type_palette, ei.quantite_envoyee, p.day_code, p.location, p.created_at
        FROM expedition_items ei
        LEFT JOIN palettes p ON ei.palette_id = p.palette_id AND ei.type_palette = p.type
        WHERE ei.expedition_id=?
    """, (exp_id,)).fetchall()

    conn.close()
    return render_template("expedition_details.html", exp_id=exp_id, info=info, items=items)


# ===================== MAIN ===============================

if __name__ == "__main__":
    init_db()
    app.run(debug=True)