from flask import Flask, render_template, request, redirect, url_for, session, flash, send_file, make_response
import MySQLdb
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from fpdf import FPDF
import io

app = Flask(__name__)
app.secret_key = "bce_secret_2026"

# Database connection
db = MySQLdb.connect(host="localhost", user="root", passwd="", db="bce_events")
cursor = db.cursor()

# ====================== HELPER FUNCTIONS ======================
def calculate_advance_discount(days):
    if 50 <= days <= 60: return 20
    elif 35 <= days < 50: return 15
    elif 25 <= days < 35: return 10
    elif 15 <= days < 25: return 5
    return 0

def get_event_capacity(event_id):
    cursor.execute("SELECT capacity FROM events e JOIN venues v ON e.venue_id = v.venue_id WHERE e.event_id = %s", (event_id,))
    result = cursor.fetchone()
    return result[0] if result else 0

def get_booked_count(event_id):
    cursor.execute("SELECT COUNT(*) FROM bookings WHERE event_id = %s AND status = 'confirmed'", (event_id,))
    return cursor.fetchone()[0]

# ====================== ROUTES ======================
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        password = generate_password_hash(request.form['password'])
        is_student = 'student' in request.form
        try:
            cursor.execute("INSERT INTO users (name, email, password, is_student) VALUES (%s, %s, %s, %s)", 
                           (name, email, password, is_student))
            db.commit()
            flash("Registration successful! Please login.", "success")
            return redirect(url_for('login'))
        except MySQLdb.IntegrityError:
            flash("Email already registered!", "danger")
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        if user and check_password_hash(user[3], password):
            session['user_id'] = user[0]
            session['role'] = user[4]
            session['is_student'] = user[5]
            flash("Login successful!", "success")
            if user[4] == 'admin':
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('events'))
        flash("Invalid email or password!", "danger")
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for('index'))

@app.route('/events')
def events():
    category = request.args.get('category')
    from_date = request.args.get('from_date')
    to_date = request.args.get('to_date')
    free = request.args.get('free')

    sql = "SELECT e.*, v.name as venue_name FROM events e JOIN venues v ON e.venue_id = v.venue_id WHERE 1=1"
    params = []
    if category:
        sql += " AND e.category = %s"
        params.append(category)
    if from_date:
        sql += " AND e.start_date >= %s"
        params.append(from_date)
    if to_date:
        sql += " AND e.start_date <= %s"
        params.append(to_date)
    if free:
        sql += " AND e.total_price = 0"
    
    cursor.execute(sql, params)
    event_list = cursor.fetchall()
    return render_template('events.html', events=event_list)

@app.route('/event/<int:event_id>')
def event_detail(event_id):
    cursor.execute("SELECT e.*, v.name as venue_name, v.capacity FROM events e JOIN venues v ON e.venue_id = v.venue_id WHERE e.event_id = %s", (event_id,))
    event = cursor.fetchone()
    if not event:
        flash("Event not found.", "danger")
        return redirect(url_for('events'))
    
    booked = get_booked_count(event_id)
    remaining = event[10] - booked  # capacity is index 10 after join
    return render_template('event_detail.html', event=event, remaining=remaining)

@app.route('/book/<int:event_id>', methods=['POST'])
def book(event_id):
    if 'user_id' not in session:
        flash("Please log in to book an event.", "warning")
        return redirect(url_for('login'))
    
    num_days = int(request.form.get('num_days', 1))
    student_discount = 10 if session.get('is_student') else 0
    
    # Get event details
    cursor.execute("SELECT start_date, total_price, end_date FROM events WHERE event_id = %s", (event_id,))
    event_data = cursor.fetchone()
    if not event_data:
        flash("Event not found.", "danger")
        return redirect(url_for('events'))
    
    start_date = event_data[0]
    price = event_data[1]
    
    days_in_advance = (start_date - datetime.today().date()).days
    advance_discount = calculate_advance_discount(days_in_advance)
    
    final_price = price * num_days * (1 - advance_discount / 100) * (1 - student_discount / 100)
    
    capacity = get_event_capacity(event_id)
    booked = get_booked_count(event_id)
    
    if booked >= capacity:
        cursor.execute("INSERT INTO waiting_list (user_id, event_id) VALUES (%s, %s)", 
                       (session['user_id'], event_id))
        db.commit()
        flash("Event is currently full. You've been added to the waiting list.", "info")
        return redirect(url_for('events'))
    
    # Create confirmed booking
    cursor.execute("""INSERT INTO bookings (user_id, event_id, booking_date, num_days, price_paid, discount_percent)
                      VALUES (%s, %s, %s, %s, %s, %s)""",
                   (session['user_id'], event_id, datetime.today().date(), num_days, final_price, advance_discount + student_discount))
    db.commit()
    
    booking_id = cursor.lastrowid
    flash("Booking successful! Receipt ready for download.", "success")
    return redirect(url_for('receipt', booking_id=booking_id))

@app.route('/receipt/<int:booking_id>')
def receipt(booking_id):
    cursor.execute("""SELECT b.*, e.name as event_name, e.start_date 
                      FROM bookings b 
                      JOIN events e ON b.event_id = e.event_id 
                      WHERE b.booking_id = %s AND b.user_id = %s""", 
                   (booking_id, session.get('user_id')))
    booking = cursor.fetchone()
    if not booking:
        flash("Receipt not found or access denied.", "danger")
        return redirect(url_for('my_bookings'))
    
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Arial", 'B', 16)
    pdf.cell(0, 10, "Bristol Community Events - Receipt", ln=True, align='C')
    pdf.ln(10)
    pdf.set_font("Arial", '', 12)
    pdf.cell(0, 10, f"Booking ID: {booking[0]}", ln=True)
    pdf.cell(0, 10, f"Event: {booking[8]}", ln=True)  # event_name
    pdf.cell(0, 10, f"Date: {booking[9]}", ln=True)   # start_date
    pdf.cell(0, 10, f"Number of days: {booking[4]}", ln=True)
    pdf.cell(0, 10, f"Price Paid: £{booking[5]:.2f}", ln=True)
    pdf.cell(0, 10, f"Discount Applied: {booking[6]}%", ln=True)
    pdf.ln(10)
    pdf.cell(0, 10, "Thank you for booking with BCE!", ln=True, align='C')
    
    output = pdf.output(dest='S').encode('latin1')
    response = make_response(output)
    response.headers["Content-Type"] = "application/pdf"
    response.headers["Content-Disposition"] = f"attachment; filename=receipt_{booking_id}.pdf"
    return response

@app.route('/my_bookings')
def my_bookings():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    cursor.execute("""SELECT b.*, e.name, e.start_date 
                      FROM bookings b 
                      JOIN events e ON b.event_id = e.event_id 
                      WHERE b.user_id = %s""", (session['user_id'],))
    bookings = cursor.fetchall()
    return render_template('my_bookings.html', bookings=bookings)

@app.route('/cancel/<int:booking_id>')
def cancel(booking_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    cursor.execute("SELECT event_id, price_paid, booking_date FROM bookings WHERE booking_id = %s AND user_id = %s", 
                   (booking_id, session['user_id']))
    booking = cursor.fetchone()
    if not booking:
        flash("Booking not found or not yours.", "danger")
        return redirect(url_for('my_bookings'))
    
    event_id = booking[0]
    price_paid = booking[1]
    
    cursor.execute("SELECT start_date FROM events WHERE event_id = %s", (event_id,))
    event_start = cursor.fetchone()[0]
    
    days_to_event = (event_start - datetime.today().date()).days
    
    if days_to_event > 40:
        refund = price_paid
    elif 25 <= days_to_event <= 40:
        refund = price_paid * 0.6
    else:
        refund = 0
    
    cursor.execute("UPDATE bookings SET status = 'cancelled' WHERE booking_id = %s", (booking_id,))
    
    # Promote first person from waiting list if any
    cursor.execute("SELECT wait_id, user_id FROM waiting_list WHERE event_id = %s ORDER BY joined_at ASC LIMIT 1", (event_id,))
    waiter = cursor.fetchone()
    if waiter:
        cursor.execute("""INSERT INTO bookings (user_id, event_id, booking_date, num_days, price_paid, discount_percent, status)
                          VALUES (%s, %s, %s, 1, %s, 0, 'confirmed')""",
                       (waiter[1], event_id, datetime.today().date(), price_paid))
        cursor.execute("DELETE FROM waiting_list WHERE wait_id = %s", (waiter[0],))
    
    db.commit()
    flash(f"Booking cancelled. Refund amount: £{refund:.2f}", "info")
    return redirect(url_for('my_bookings'))

# ====================== ADMIN SECTION ======================
@app.route('/admin')
def admin_dashboard():
    if session.get('role') != 'admin':
        flash("Admin access only.", "danger")
        return redirect(url_for('login'))
    
    cursor.execute("SELECT * FROM events ORDER BY start_date")
    events = cursor.fetchall()
    return render_template('admin_dashboard.html', events=events)

@app.route('/admin/reports')
def admin_reports():
    if session.get('role') != 'admin':
        flash("Admin access only.", "danger")
        return redirect(url_for('login'))
    
    cursor.execute("""SELECT e.name, COUNT(b.booking_id) as total_bookings, 
                             SUM(b.price_paid) as total_revenue 
                      FROM events e 
                      LEFT JOIN bookings b ON e.event_id = b.event_id AND b.status = 'confirmed'
                      GROUP BY e.event_id""")
    reports = cursor.fetchall()
    return render_template('admin_reports.html', reports=reports)

if __name__ == '__main__':
    app.run(debug=True)