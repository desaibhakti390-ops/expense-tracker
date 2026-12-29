import math
import sqlite3
from contextlib import closing
from datetime import date

from flask import Flask, render_template, request, redirect, url_for, flash, abort

app = Flask(__name__)
app.secret_key = "dev-secret-key"  # change in production
DATABASE = "expenses.db"
PER_PAGE = 8
CATEGORIES = ["Food", "Travel", "Bills", "Shopping", "Health", "Other"]
MODES = ["Cash", "UPI", "Card", "Net Banking"]
SORTS = {"new": "date DESC, id DESC", "old": "date ASC, id ASC",
         "high": "amount DESC", "low": "amount ASC"}


def query(sql, params=()):
    with closing(sqlite3.connect(DATABASE)) as conn, conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(sql, params).fetchall()


def init_db():
    query("""CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
        amount REAL NOT NULL, category TEXT NOT NULL,
        date TEXT NOT NULL, mode TEXT NOT NULL)""")
    query("""CREATE TABLE IF NOT EXISTS income (
        id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
        amount REAL NOT NULL, date TEXT NOT NULL)""")
    query("""CREATE TABLE IF NOT EXISTS budgets (
        category TEXT PRIMARY KEY, amount REAL NOT NULL)""")


def positive(value):
    """Return a positive amount, or None if invalid."""
    try:
        number = round(float(value), 2)
    except ValueError:
        return None
    return number if math.isfinite(number) and number > 0 else None


def valid_date(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def read_expense():
    data = {f: request.form.get(f, "").strip()
            for f in ("title", "amount", "category", "date", "mode")}
    valid = bool(data["title"] and positive(data["amount"])
                 and data["category"] in CATEGORIES and data["mode"] in MODES
                 and valid_date(data["date"]))
    return data, valid


def form_page(template, expense):
    return render_template(template, expense=expense, categories=CATEGORIES,
                           modes=MODES, today=date.today().isoformat())


@app.route("/")
def index():
    filters = {k: request.args.get(k, "").strip()
               for k in ("q", "category", "month", "start", "end", "sort", "view")}
    conditions, params = [], []
    for key, sql in [("q", "instr(lower(title), lower(?))"),
                     ("category", "category = ?"),
                     ("month", "substr(date, 1, 7) = ?"),
                     ("start", "date >= ?"), ("end", "date <= ?")]:
        if filters[key]:
            conditions.append(sql)
            params.append(filters[key])
    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    count, filtered_total = query(
        f"SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM expenses {where}", params)[0]
    pages = max(1, math.ceil(count / PER_PAGE))
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    order = SORTS.get(filters["sort"], SORTS["new"])
    expenses = query(f"SELECT * FROM expenses {where} ORDER BY {order} LIMIT ? OFFSET ?",
                     params + [PER_PAGE, (page - 1) * PER_PAGE])

    # Dashboard for the selected month
    month = filters["view"] or date.today().strftime("%Y-%m")
    in_month = "substr(date, 1, 7) = ?"
    spent = query(f"SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE {in_month}", (month,))[0][0]
    earned = query(f"SELECT COALESCE(SUM(amount), 0) FROM income WHERE {in_month}", (month,))[0][0]
    balance = query("SELECT (SELECT COALESCE(SUM(amount), 0) FROM income) - "
                    "(SELECT COALESCE(SUM(amount), 0) FROM expenses)")[0][0]
    highest = query(f"SELECT title, amount FROM expenses WHERE {in_month} "
                    "ORDER BY amount DESC LIMIT 1", (month,))
    by_category = dict(query(f"SELECT category, SUM(amount) FROM expenses "
                             f"WHERE {in_month} GROUP BY category", (month,)))
    budgets = dict(query("SELECT category, amount FROM budgets"))

    summary, alerts = [], []
    for name in CATEGORIES:
        used, limit = by_category.get(name, 0), budgets.get(name, 0)
        percent = used / limit * 100 if limit else 0
        color = "danger" if percent >= 100 else "warning" if percent >= 80 else "success"
        if percent >= 80:
            state = "reached or crossed" if percent >= 100 else "nearing"
            alerts.append((color, f"{name}: {state} budget ({percent:.0f}% used)."))
        summary.append(dict(name=name, used=used, limit=limit, percent=percent,
                            color=color, share=used / spent * 100 if spent else 0))

    income = query(f"SELECT * FROM income WHERE {in_month} ORDER BY date DESC", (month,))
    return render_template(
        "index.html", expenses=expenses, filters=filters, page=page, pages=pages,
        filtered_total=filtered_total, month=month, spent=spent, earned=earned,
        balance=balance, highest=highest[0] if highest else None,
        summary=summary, alerts=alerts, income=income, categories=CATEGORIES)


@app.route("/add", methods=["GET", "POST"])
def add():
    expense = {}
    if request.method == "POST":
        if request.form.get("kind") == "income":
            source = request.form.get("source", "").strip()
            amount = positive(request.form.get("amount", ""))
            day = request.form.get("date", "")
            if source and amount and valid_date(day):
                query("INSERT INTO income (source, amount, date) VALUES (?, ?, ?)",
                      (source, amount, day))
                flash("Income recorded.", "success")
                return redirect(url_for("index"))
        else:
            expense, valid = read_expense()
            if valid:
                query("INSERT INTO expenses (title, amount, category, date, mode) "
                      "VALUES (?, ?, ?, ?, ?)",
                      (expense["title"], positive(expense["amount"]),
                       expense["category"], expense["date"], expense["mode"]))
                flash("Expense added.", "success")
                return redirect(url_for("index"))
        flash("Fill all fields correctly. Amount must be positive.", "danger")
    return form_page("add.html", expense)


@app.route("/edit/<int:item_id>", methods=["GET", "POST"])
def edit(item_id):
    rows = query("SELECT * FROM expenses WHERE id = ?", (item_id,))
    if not rows:
        abort(404)
    expense = rows[0]
    if request.method == "POST":
        expense, valid = read_expense()
        if valid:
            query("UPDATE expenses SET title=?, amount=?, category=?, date=?, mode=? "
                  "WHERE id=?",
                  (expense["title"], positive(expense["amount"]), expense["category"],
                   expense["date"], expense["mode"], item_id))
            flash("Expense updated.", "success")
            return redirect(url_for("index"))
        flash("Fill all fields correctly. Amount must be positive.", "danger")
    return form_page("edit.html", expense)


@app.route("/delete/<kind>/<int:item_id>", methods=["POST"])
def delete(kind, item_id):
    table = {"expense": "expenses", "income": "income"}.get(kind)
    if not table:
        abort(404)
    query(f"DELETE FROM {table} WHERE id = ?", (item_id,))
    flash("Record deleted.", "info")
    return redirect(url_for("index"))


@app.route("/budget", methods=["POST"])
def budget():
    category = request.form.get("category")
    amount = positive(request.form.get("amount", ""))
    if category in CATEGORIES and amount:
        query("INSERT OR REPLACE INTO budgets VALUES (?, ?)", (category, amount))
        flash("Monthly budget saved.", "success")
    else:
        flash("Enter a positive budget amount.", "danger")
    return redirect(url_for("index"))


init_db()

if __name__ == "__main__":
    app.run(debug=True)