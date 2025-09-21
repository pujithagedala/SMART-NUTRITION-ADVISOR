from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from flask_mysqldb import MySQL
from werkzeug.security import generate_password_hash, check_password_hash
from decimal import Decimal
import datetime
from functools import wraps

app = Flask(__name__)
app.secret_key = 'your_secret_key_here'

# MySQL Configuration
app.config['MYSQL_HOST'] = 'localhost'
app.config['MYSQL_USER'] = 'root'
app.config['MYSQL_PASSWORD'] = 'Naveen@22'
app.config['MYSQL_DB'] = 'nutrition_advisor'
app.config['MYSQL_CURSORCLASS'] = 'DictCursor'

mysql = MySQL(app)

@app.context_processor
def inject_datetime():
    return {'datetime': datetime}

from decimal import Decimal, InvalidOperation
import re

def safe_decimal_conversion(value):
    """Extract numeric part from string and convert safely to Decimal."""
    if isinstance(value, (int, float, Decimal)):
        return Decimal(value)
    match = re.search(r'[\d.]+', str(value))
    if match:
        try:
            return Decimal(match.group())
        except InvalidOperation:
            return Decimal(0)
    return Decimal(0)

# Login required decorator
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('index.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']

        cur = mysql.connection.cursor()
        cur.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cur.fetchone()
        cur.close()

        if user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['user_id']
            session['username'] = user['username']
            return redirect(url_for('dashboard'))
        else:
            return render_template('login.html', error='Invalid email or password')

    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        password = generate_password_hash(request.form['password'])
        first_name = request.form.get('first_name')
        last_name = request.form.get('last_name')

        cur = mysql.connection.cursor()
        try:
            cur.execute("""
                INSERT INTO users (username, email, password_hash, first_name, last_name)
                VALUES (%s, %s, %s, %s, %s)
            """, (username, email, password, first_name, last_name))
            mysql.connection.commit()
            cur.close()
            return redirect(url_for('login'))
        except Exception as e:
            mysql.connection.rollback()
            cur.close()
            return render_template('register.html', error=str(e))

    return render_template('register.html')

from datetime import date

def calculate_target_nutrition(profile, user_id=None):
    """
    Calculate TDEE and macronutrient targets.
    If user_id is provided, fetch medical_info and apply conservative adjustments
    for certain chronic conditions (diabetes, hypertension, heart disease, anemia, asthma).
    """

    # Ensure required fields exist
    required_fields = ['date_of_birth', 'gender', 'weight_kg', 'height_cm', 'activity_level', 'dietary_goals']
    if not all(field in profile and profile[field] is not None for field in required_fields):
        return None

    # Calculate age
    dob = profile['date_of_birth']
    if isinstance(dob, str):
        dob = date.fromisoformat(dob)
    today = date.today()
    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))

    # Extract profile values
    weight_kg = float(profile['weight_kg'])
    height_cm = float(profile['height_cm'])
    gender = profile['gender'].lower()
    activity_level = profile['activity_level'].lower()
    goal = profile['dietary_goals'].lower()

    # BMR calculation (Mifflin-St Jeor)
    if gender == 'male':
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + 5
    elif gender == 'female':
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age - 161
    else:
        return None

    # Activity multiplier
    activity_factors = {
        'sedentary': 1.2,
        'lightly_active': 1.375,
        'moderately_active': 1.55,
        'very_active': 1.725,
        'extra_active': 1.9
    }
    tdee = bmr * activity_factors.get(activity_level, 1.2)

    # Adjust for goal
    if 'gain' in goal:
        target_calories = tdee + 400
    elif 'loss' in goal:
        target_calories = tdee - 400
    else:
        target_calories = tdee

    # Protein factor
    if 'gain' in goal:
        protein_factor = 2.0
    elif 'loss' in goal:
        protein_factor = 1.5
    else:
        protein_factor = 1.6

    activity_protein_bonus = {
        'sedentary': 0,
        'lightly_active': 0.2,
        'moderately_active': 0.4,
        'very_active': 0.6,
        'extra_active': 0.8
    }
    protein_factor += activity_protein_bonus.get(activity_level, 0)

    protein_g = round(protein_factor * weight_kg)
    protein_cal = protein_g * 4
    fat_g = round((0.3 * target_calories) / 9)
    fat_cal = fat_g * 9
    carbs_g = round((target_calories - (protein_cal + fat_cal)) / 4)

    # Fetch medical_info and adjust targets conservatively
    if user_id:
        cur = mysql.connection.cursor()
        cur.execute("SELECT * FROM medical_info WHERE user_id = %s", (user_id,))
        medical_info = cur.fetchone()
        cur.close()

        if medical_info:
            conditions = (medical_info.get('chronic_conditions') or '').lower()

            # Diabetes -> lower carbs (~15%) and slightly increase protein
            if 'diabetes' in conditions:
                carbs_g = max(0, round(carbs_g * 0.85))
                protein_g = round(protein_g * 1.08)

            # Hypertension -> lower fat and (in app UIs) we'd also recommend low-sodium guidance
            if 'hypertension' in conditions:
                fat_g = max(0, round(fat_g * 0.88))

            # Heart disease -> reduce fat (especially saturated fat)
            if 'heart disease' in conditions:
                fat_g = max(0, round(fat_g * 0.82))

            # Anemia -> encourage iron-rich protein sources; small protein bump
            if 'anemia' in conditions:
                protein_g = round(protein_g * 1.05)

            # Asthma -> encourage omega-3 (increase healthy fats slightly if needed)
            if 'asthma' in conditions:
                # slightly increase healthy fat target to encourage fatty fish/flax
                fat_g = round(fat_g * 1.05)

            
            # Extra adjustments based on numeric health indicators
            if medical_info.get('blood_sugar') is not None:
                try:
                    blood_sugar = float(medical_info['blood_sugar'])
                    if blood_sugar > 140:  # High blood sugar
                        carbs_g = round(carbs_g * 0.85)  # Reduce carbs
                        protein_g += 5
                        target_calories = round(target_calories * 0.95)  # Slight calorie reduction
                    elif blood_sugar < 70:  # Low blood sugar
                        carbs_g = round(carbs_g * 1.10)  # Increase carbs
                        target_calories = round(target_calories * 1.05)  # Slight calorie increase
                except ValueError:
                   pass

            if medical_info.get('cholesterol') is not None:
                try:
                    cholesterol_val = float(medical_info['cholesterol'])
                    if cholesterol_val > 200:  # High cholesterol
                        fat_g = round(fat_g * 0.80)  # Reduce fat
                        target_calories = round(target_calories * 0.95)  # Slight calorie reduction
                    elif cholesterol_val < 125:  # Low cholesterol
                        fat_g = round(fat_g * 1.10)  # Slightly increase fat
                        target_calories = round(target_calories * 1.05)  # Slight calorie increase
                except ValueError:
                 pass


    return {
        'calories': round(target_calories),
        'protein': protein_g,
        'fat': fat_g,
        'carbs': carbs_g
    }

@app.route('/dashboard')
@login_required
def dashboard():
    user_id = session['user_id']
    cur = mysql.connection.cursor()

    # Get today's nutrition
    today = datetime.date.today().isoformat()
    cur.execute("""
        SELECT SUM(f.calories * fl.servings) as total_calories,
               SUM(f.protein_g * fl.servings) as total_protein,
               SUM(f.carbs_g * fl.servings) as total_carbs,
               SUM(f.fat_g * fl.servings) as total_fat
        FROM food_log fl
        JOIN food_items f ON fl.food_id = f.food_id
        WHERE fl.user_id = %s AND fl.log_date = %s
    """, (user_id, today))
    nutrition_summary = cur.fetchone()

    # Get recent logs
    cur.execute("""
        SELECT fl.*, f.name, f.calories, f.protein_g, f.carbs_g, f.fat_g
        FROM food_log fl
        JOIN food_items f ON fl.food_id = f.food_id
        WHERE fl.user_id = %s
        ORDER BY fl.log_date DESC, fl.log_time DESC
        LIMIT 5
    """, (user_id,))
    recent_entries = cur.fetchall()
    for entry in recent_entries:
        entry['servings'] = safe_decimal_conversion(entry['servings'])

    # Get user profile and calculate target nutrition (pass user_id for medical adjustments)
    cur.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
    user_profile = cur.fetchone()
    target_nutrition = calculate_target_nutrition(user_profile, user_id)

    # Recommendations (latest 3)
    cur.execute("""
        SELECT * FROM recommendations
        WHERE user_id = %s
        ORDER BY generated_at DESC
        LIMIT 3
    """, (user_id,))
    recommendations = cur.fetchall()
    cur.close()

    return render_template('dashboard.html',
                           nutrition_summary=nutrition_summary,
                           recent_entries=recent_entries,
                           recommendations=recommendations,
                           target_nutrition=target_nutrition)

@app.route('/food_log', methods=['GET', 'POST'])
@login_required
def food_log():
    user_id = session['user_id']
    cur = mysql.connection.cursor()

    if request.method == 'POST':
        food_id = request.form['food_id']
        servings = request.form['servings']
        meal_type = request.form['meal_type']
        log_date = request.form.get('log_date', datetime.date.today().isoformat())
        log_time = request.form.get('log_time', datetime.datetime.now().time().isoformat())

        cur.execute("""
            INSERT INTO food_log (user_id, food_id, servings, meal_type, log_date, log_time)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (user_id, food_id, servings, meal_type, log_date, log_time))
        mysql.connection.commit()

        generate_recommendations(user_id)

        return redirect(url_for('food_log'))

    # Filter by selected date
    date_filter = request.args.get('date', datetime.date.today().isoformat())

    # Get food log entries
    cur.execute("""
        SELECT fl.*, f.name, f.calories, f.protein_g, f.carbs_g, f.fat_g
        FROM food_log fl
        JOIN food_items f ON fl.food_id = f.food_id
        WHERE fl.user_id = %s AND fl.log_date = %s
        ORDER BY fl.log_time DESC
    """, (user_id, date_filter))
    log_entries = cur.fetchall()

    # Convert servings to Decimal
    from decimal import Decimal
    for entry in log_entries:
        entry['servings'] = Decimal(entry['servings'])

    # Build chart data for each food item
    food_chart_data = []
    for entry in log_entries:
        food_chart_data.append({
            'name': entry['name'],
            'calories': float(entry['calories'] * entry['servings']),
            'protein': float(entry['protein_g'] * entry['servings']),
            'carbs': float(entry['carbs_g'] * entry['servings']),
            'fat': float(entry['fat_g'] * entry['servings'])
        })

    # Calculate daily totals for pie chart
    daily_totals = {
        'calories': sum(float(entry['calories'] * entry['servings']) for entry in log_entries),
        'protein': sum(float(entry['protein_g'] * entry['servings']) for entry in log_entries),
        'carbs': sum(float(entry['carbs_g'] * entry['servings']) for entry in log_entries),
        'fat': sum(float(entry['fat_g'] * entry['servings']) for entry in log_entries)
    }

    # Get list of available food items
    cur.execute("SELECT * FROM food_items ORDER BY name")
    food_items = cur.fetchall()
    cur.close()

    return render_template('food_log.html',
                           log_entries=log_entries,
                           food_items=food_items,
                           selected_date=date_filter,
                           datetime=datetime,
                           food_chart_data=food_chart_data,
                           daily_totals=daily_totals)

@app.route('/delete_food_log/<int:log_id>', methods=['POST'])
@login_required
def delete_food_log(log_id):
    user_id = session['user_id']
    cur = mysql.connection.cursor()
    cur.execute("DELETE FROM food_log WHERE log_id = %s AND user_id = %s", (log_id, user_id))
    mysql.connection.commit()
    cur.close()

    generate_recommendations(user_id)

    return redirect(url_for('food_log'))

@app.route('/recommendations')
@login_required
def recommendations():
    user_id = session['user_id']

    cur = mysql.connection.cursor()
    cur.execute("""
        SELECT * FROM recommendations
        WHERE user_id = %s
        ORDER BY generated_at DESC
    """, (user_id,))
    recommendations = cur.fetchall()

    # Fetch medical info
    cur.execute("SELECT * FROM medical_info WHERE user_id = %s", (user_id,))
    medical_info = cur.fetchone() or {}

    cur.close()

    return render_template('recommendations.html', recommendations=recommendations, medical_info=medical_info)


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    user_id = session['user_id']
    if request.method == 'POST':
        first_name = request.form.get('first_name')
        last_name = request.form.get('last_name')
        date_of_birth = request.form.get('date_of_birth')
        gender = request.form.get('gender')
        height_cm = request.form.get('height_cm')
        weight_kg = request.form.get('weight_kg')
        activity_level = request.form.get('activity_level')
        dietary_goals = request.form.get('dietary_goals')

        # Medical info fields
        conditions = request.form.getlist('conditions[]')
        allergies = request.form.get('allergies')
        blood_sugar = request.form.get('blood_sugar') or None
        cholesterol = request.form.get('cholesterol') or None
        medications = request.form.get('medications')

        cur = mysql.connection.cursor()
        cur.execute("""
            UPDATE users 
            SET first_name = %s, last_name = %s, date_of_birth = %s, 
                gender = %s, height_cm = %s, weight_kg = %s, 
                activity_level = %s, dietary_goals = %s
            WHERE user_id = %s
        """, (first_name, last_name, date_of_birth, gender, height_cm,
              weight_kg, activity_level, dietary_goals, user_id))

        # Insert or update medical_info
        # NOTE: ensure medical_info.user_id is UNIQUE in DB to make ON DUPLICATE KEY work.
        cur.execute("""
            INSERT INTO medical_info (user_id, chronic_conditions, allergies, blood_sugar, cholesterol, medications)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                chronic_conditions = VALUES(chronic_conditions),
                allergies = VALUES(allergies),
                blood_sugar = VALUES(blood_sugar),
                cholesterol = VALUES(cholesterol),
                medications = VALUES(medications)
        """, (user_id, ','.join(conditions), allergies, blood_sugar, cholesterol, medications))

        mysql.connection.commit()
        cur.close()

        # Re-generate recommendations after profile update
        generate_recommendations(user_id)

        return redirect(url_for('profile'))

    # Run recommendation routine to keep suggestions fresh
    generate_recommendations(user_id)

    cur = mysql.connection.cursor()
    cur.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
    user = cur.fetchone()

    # Fetch medical_info
    cur.execute("SELECT * FROM medical_info WHERE user_id = %s", (user_id,))
    medical_info = cur.fetchone() or {}

    cur.close()

    return render_template('profile.html', user=user, medical_info=medical_info)


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

# Recommendation engine integration & condition-aware filtering/prioritization
from ml_recommender import recommend_food_for_user

def generate_recommendations(user_id):
    """
    Build personalized recommendations while respecting medical_info:
    - Fetch user profile and medical_info
    - Ask ML recommender for candidate foods
    - Filter out allergy-conflicting foods
    - Prioritize condition-beneficial foods and add condition-specific advice
    - Store in recommendations table
    """
    cur = mysql.connection.cursor()

    # Fetch user profile
    cur.execute("""
        SELECT date_of_birth, gender, weight_kg, height_cm, activity_level, dietary_goals
        FROM users
        WHERE user_id = %s
    """, (user_id,))
    user_profile = cur.fetchone()

    # Fetch medical info
    cur.execute("SELECT * FROM medical_info WHERE user_id = %s", (user_id,))
    medical_info = cur.fetchone()
    cur.close()

    if not user_profile or None in user_profile.values():
        print("User profile incomplete. Skipping recommendations.")
        return

    # Build profile dict for recommender
    profile_dict = {
        'date_of_birth': user_profile['date_of_birth'],
        'gender': user_profile['gender'],
        'weight_kg': float(user_profile['weight_kg']),
        'height_cm': float(user_profile['height_cm']),
        'activity_level': user_profile['activity_level'],
        'dietary_goals': user_profile['dietary_goals']
    }

    # Get candidate recommendations from your ML module (ask for more candidates so we can filter)
    try:
        candidates = recommend_food_for_user(profile_dict, top_k=10)
    except Exception as e:
        print("Error calling recommender:", e)
        candidates = []

    # Normalize allergy list and conditions
    allergies_list = []
    conditions_text = ""
    if medical_info:
        if medical_info.get('allergies'):
            allergies_list = [a.strip().lower() for a in medical_info['allergies'].split(',') if a.strip()]
        conditions_text = (medical_info.get('chronic_conditions') or '').lower()

    # Helper to check if a food name matches an allergy (simple substring check)
    def conflicts_allergy(food_name):
        if not allergies_list:
            return False
        name = str(food_name).lower()
        for a in allergies_list:
            if a and a in name:
                return True
        return False

    # Build final recommendations (avoid allergies)
    final_foods = []
    seen_names = set()
    for c in candidates:
        name = c.get('food_name') if isinstance(c, dict) else str(c)
        if not name:
            continue
        if conflicts_allergy(name):
            continue
        if name.lower() in seen_names:
            continue
        final_foods.append({'food_name': name, 'source': 'model'})
        seen_names.add(name.lower())
        if len(final_foods) >= 5:
            break

    # Condition-specific additions / prioritization
    condition_messages = []

    if 'diabetes' in conditions_text:
        # Add low-GI & fiber-rich suggestions (these names may or may not be in candidates)
        condition_messages.append("Prefer low-GI choices (e.g., idli made with mixed grains, oats, dals) and increase fiber — avoid sugary drinks and refined flours.")
    if 'hypertension' in conditions_text:
        condition_messages.append("Reduce high-sodium foods; favor fresh vegetables and potassium-rich foods (bananas, spinach). Avoid fried and processed snacks.")
    if 'heart disease' in conditions_text:
        condition_messages.append("Choose healthy fats (fish, flaxseed), increase soluble fiber (oats, beans), and reduce saturated fats and fried foods.")
    if 'anemia' in conditions_text:
        condition_messages.append("Increase iron-rich foods (spinach, lentils, red meat in moderation, jaggery) and pair with vitamin-C rich foods for better absorption.")
    if 'asthma' in conditions_text:
        condition_messages.append("Include anti-inflammatory omega-3 sources (fatty fish, flaxseed) and antioxidants (fruits & vegetables). Avoid known food triggers if any.")

    # If final_foods is empty (due to heavy filtering), fallback to first candidates (non-allergy) or generic healthy choices
    if not final_foods:
        for c in candidates:
            name = c.get('food_name') if isinstance(c, dict) else str(c)
            if not name:
                continue
            if not conflicts_allergy(name) and name.lower() not in seen_names:
                final_foods.append({'food_name': name, 'source': 'model_fallback'})
            if len(final_foods) >= 3:
                break

    # If still empty, add safe generic suggestions
    if not final_foods:
        final_foods = [
            {'food_name': 'Cooked lentils (dal)', 'source': 'generic'},
            {'food_name': 'Steamed vegetables', 'source': 'generic'},
            {'food_name': 'Grilled fish / Paneer (depending on preference)', 'source': 'generic'}
        ]

    # Persist recommendations: clear old and insert new entries
    cur = mysql.connection.cursor()
    cur.execute("DELETE FROM recommendations WHERE user_id = %s", (user_id,))

    # Insert food suggestions
    for f in final_foods[:5]:
        text = f"{f['food_name']}"
        # Add short reason based on conditions (if relevant)
        reason = ""
        if 'diabetes' in conditions_text:
            reason = " (low-GI / fiber-friendly)"
        elif 'anemia' in conditions_text:
            reason = " (iron-rich)"
        elif 'heart disease' in conditions_text:
            reason = " (heart-healthy)"
        elif 'hypertension' in conditions_text:
            reason = " (low-sodium choice)"
        rec_text = text + (reason if reason else "")

        cur.execute("""
            INSERT INTO recommendations (user_id, recommendation_text, generated_at)
            VALUES (%s, %s, NOW())
        """, (user_id, rec_text))

    # Insert condition-level guidance as separate recommendation entries (shortened)
    for msg in condition_messages:
        cur.execute("""
            INSERT INTO recommendations (user_id, recommendation_text, generated_at)
            VALUES (%s, %s, NOW())
        """, (user_id, msg))

    mysql.connection.commit()
    cur.close()


if __name__ == '__main__':
    app.run(debug=True)
