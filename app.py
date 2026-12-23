from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, g
from werkzeug.security import generate_password_hash, check_password_hash
from models.database import init_db, get_db_connection
from datetime import datetime, timedelta
import sqlite3
import uuid
import hashlib
import hmac
import re
from functools import wraps
import logging
import os

# Custom application configuration
class ParkingSystemConfig:
    def __init__(self):
        self.app_signature = self._generate_app_signature()
        self.session_duration = timedelta(hours=3)
        self.max_login_attempts = 5
        
    def _generate_app_signature(self):
        return hashlib.sha256(f"VehicleParkingMaster_{datetime.now().strftime('%Y%m%d')}".encode()).hexdigest()[:16]

# Initialize Flask with custom configuration
parking_config = ParkingSystemConfig()
app = Flask(__name__)
app.config.update({
    # Without SECRET_KEY everyone is signed out when the app restarts
    'SECRET_KEY': os.environ.get('SECRET_KEY') or os.urandom(32),
    'PERMANENT_SESSION_LIFETIME': parking_config.session_duration,
    # Turned off below when this file is run directly, which is plain http
    'SESSION_COOKIE_SECURE': True,
    'SESSION_COOKIE_HTTPONLY': True,
    'SESSION_COOKIE_SAMESITE': 'Lax'
})

@app.template_filter('when')
def format_timestamp(value):
    """SQLite returns timestamps as text"""
    return datetime.fromisoformat(str(value)).strftime('%d %b %Y, %H:%M') if value else 'N/A'

def parking_cost(since, until, hourly_price):
    """Hours parked and what they cost. The least you pay for is 15 minutes."""
    hours = max((until - since).total_seconds() / 3600, 0.25)
    return hours, round(hours * hourly_price, 2)

# Custom logging setup
logging.basicConfig(level=logging.INFO, format='%(asctime)s - ParkingSystem - %(levelname)s - %(message)s')
system_logger = logging.getLogger('ParkingSystem')

# Initialize database with enhanced error handling
try:
    init_db()
    system_logger.info("Database initialization completed successfully")
except Exception as db_error:
    system_logger.error(f"Database initialization failed: {db_error}")
    raise

# Advanced Authentication & Authorization Decorators
class SecurityManager:
    @staticmethod
    def validate_session_integrity(session_data):
        """Validate session data integrity"""
        required_fields = ['user_identity', 'access_level', 'session_token']
        return all(field in session_data for field in required_fields)
    
    @staticmethod
    def generate_session_token():
        """Generate unique session token"""
        return str(uuid.uuid4()) + parking_config.app_signature

def admin_key():
    """Changes with ADMIN_PASSWORD and is None without one, so an admin session only lasts as long as the password"""
    password = os.environ.get('ADMIN_PASSWORD')
    secret = app.config['SECRET_KEY']
    if isinstance(secret, str):
        secret = secret.encode()
    return hmac.new(secret, password.encode(), 'sha256').hexdigest() if password else None

def require_authentication(access_level=None):
    """Enhanced authentication decorator with role-based access"""
    def authentication_wrapper(route_function):
        @wraps(route_function)
        def decorated_function(*args, **kwargs):
            if not SecurityManager.validate_session_integrity(session):
                flash('🔐 Authentication required. Please sign in to continue.', 'warning')
                return redirect(url_for('user_authentication_portal'))
            
            # Changing the admin password, or turning the portal off, ends the sessions that are still open
            if session['access_level'] == 'administrative' and (not admin_key() or session.get('admin_key') != admin_key()):
                session.clear()
                flash('Please sign in to the admin portal again.', 'warning')
                return redirect(url_for('administrative_login_portal'))

            if access_level and session.get('access_level') != access_level:
                flash('⛔ Access denied. Insufficient privileges for this operation.', 'danger')
                system_logger.warning(f"Unauthorized access attempt by user {session.get('user_identity')}")
                return redirect(url_for('application_homepage'))
            
            # Update last activity timestamp
            session['last_activity'] = datetime.now().isoformat()
            return route_function(*args, **kwargs)
        
        return decorated_function
    return authentication_wrapper

def track_user_activity(activity_description):
    """Decorator to track user activities"""
    def activity_wrapper(route_function):
        @wraps(route_function)
        def decorated_function(*args, **kwargs):
            user_id = session.get('user_identity', 'anonymous')
            system_logger.info(f"User Activity: {user_id} - {activity_description}")
            
            # Store activity in database if user is authenticated
            if 'user_identity' in session:
                try:
                    connection = get_db_connection()
                    connection.execute(
                        'INSERT INTO user_activities (user_id, activity, timestamp) VALUES (?, ?, ?)',
                        (session['user_identity'], activity_description, datetime.now())
                    )
                    connection.commit()
                    connection.close()
                except:
                    pass  # Non-critical operation
            
            return route_function(*args, **kwargs)
        return decorated_function
    return activity_wrapper

# Custom Data Validation Classes
class InputValidator:
    @staticmethod
    def validate_email_format(email_address):
        """Advanced email validation with domain checking"""
        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        return re.match(email_pattern, email_address) is not None
    
    @staticmethod
    def validate_password_strength(password):
        """Comprehensive password strength validation"""
        if len(password) < 8:
            return False, "Password must be at least 8 characters long"
        if not re.search(r'[A-Z]', password):
            return False, "Password must contain at least one uppercase letter"
        if not re.search(r'[a-z]', password):
            return False, "Password must contain at least one lowercase letter"
        if not re.search(r'\d', password):
            return False, "Password must contain at least one number"
        return True, "Password meets security requirements"
    
    @staticmethod
    def sanitize_input_data(input_text):
        """Advanced input sanitization"""
        if not input_text:
            return ""
        # Remove potentially harmful characters
        sanitized = re.sub(r'[<>"\']', '', str(input_text))
        return sanitized.strip()

# Enhanced Routes with Custom Logic
@app.route('/')
@track_user_activity("Visited application homepage")
def application_homepage():
    """Enhanced homepage with dynamic content"""
    try:
        connection = get_db_connection()
        
        # Get system statistics for homepage
        parking_metrics = {
            'total_facilities': connection.execute('SELECT COUNT(*) as count FROM parking_lots').fetchone()['count'],
            'available_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots WHERE status = "A"').fetchone()['count'],
            'active_users': connection.execute('SELECT COUNT(DISTINCT user_id) as count FROM reservations WHERE leaving_timestamp IS NULL').fetchone()['count']
        }
        
        connection.close()
        
        return render_template('index.html', 
                            system_metrics=parking_metrics,
                            app_version="2.1.0",
                            current_timestamp=datetime.now())
    
    except Exception as homepage_error:
        system_logger.error(f"Homepage loading error: {homepage_error}")
        return render_template('index.html', error_mode=True)

@app.route('/auth/administrative-portal', methods=['GET', 'POST'])
@track_user_activity("Administrative login attempt")
def administrative_login_portal():
    """Sophisticated admin authentication with enhanced security"""
    if request.method == 'POST':
        provided_credentials = {
            'username': request.form.get('username', '').strip(),
            'password': request.form.get('password', '')
        }
        
        # The admin account comes from the environment, so no password is kept in the code
        admin_username = os.environ.get('ADMIN_USERNAME', 'admin')
        admin_password = os.environ.get('ADMIN_PASSWORD')

        if not admin_password:
            flash('The admin portal is off. Set ADMIN_PASSWORD and start the app again.', 'warning')
        elif (provided_credentials['username'] == admin_username and
              hmac.compare_digest(provided_credentials['password'].encode(), admin_password.encode())):
            
            # Create enhanced admin session
            session.permanent = True
            session.update({
                'user_identity': provided_credentials['username'],
                'access_level': 'administrative',
                'admin_key': admin_key(),
                'session_token': SecurityManager.generate_session_token(),
                'login_timestamp': datetime.now().isoformat(),
                'user_type': 'system_administrator'
            })
            
            system_logger.info(f"Administrative access granted to: {provided_credentials['username']}")
            flash(f'🎯 Welcome back, {provided_credentials["username"]}! Administrative access activated.', 'success')
            return redirect(url_for('administrative_control_center'))
        else:
            system_logger.warning(f"Failed administrative login attempt: {provided_credentials['username']}")
            flash('🚫 Authentication failed. Invalid administrative credentials provided.', 'danger')
    
    return render_template('admin_login.html', 
                         security_notice="Administrative access requires valid credentials")

@app.route('/auth/user-portal', methods=['GET', 'POST'])
@track_user_activity("User authentication attempt")
def user_authentication_portal():
    """Enhanced user authentication with security features"""
    if request.method == 'POST':
        user_credentials = {
            'username': InputValidator.sanitize_input_data(request.form.get('username')),
            'password': request.form.get('password', '')
        }
        
        if not all(user_credentials.values()):
            flash('⚠️ Please provide both username and password.', 'warning')
            return render_template('user_login.html')
        
        try:
            connection = get_db_connection()
            user_record = connection.execute(
                'SELECT * FROM users WHERE username = ?',
                (user_credentials['username'],)
            ).fetchone()
            
            if user_record and check_password_hash(user_record['password'], user_credentials['password']):
                # Create secure user session
                session.permanent = True
                session.update({
                    'user_identity': user_record['id'],
                    'access_level': 'standard_user',
                    'session_token': SecurityManager.generate_session_token(),
                    'username_display': user_record['username'],
                    'login_timestamp': datetime.now().isoformat()
                })
                
                # Update user's last login timestamp
                connection.execute(
                    'UPDATE users SET last_login = ? WHERE id = ?',
                    (datetime.now(), user_record['id'])
                )
                connection.commit()
                
                system_logger.info(f"User authentication successful: {user_credentials['username']}")
                flash(f'🎉 Welcome back, {user_record["username"]}! You are now signed in.', 'success')
                
                connection.close()
                return redirect(url_for('user_control_dashboard'))
            else:
                system_logger.warning(f"Failed user login attempt: {user_credentials['username']}")
                flash('🔒 Authentication failed. Please check your credentials and try again.', 'danger')
                connection.close()
        
        except Exception as auth_error:
            system_logger.error(f"Authentication error: {auth_error}")
            flash('⚠️ System error during authentication. Please try again.', 'danger')
    
    return render_template('user_login.html')

@app.route('/registration/new-user-account', methods=['GET', 'POST'])
@track_user_activity("New user registration attempt")
def user_registration_portal():
    """Advanced user registration with comprehensive validation"""
    if request.method == 'POST':
        registration_data = {
            'username': InputValidator.sanitize_input_data(request.form.get('username')),
            'password': request.form.get('password', ''),
            'password_confirm': request.form.get('password_confirm', ''),
            'email': InputValidator.sanitize_input_data(request.form.get('email')),
            'phone': InputValidator.sanitize_input_data(request.form.get('phone')),
            'address': InputValidator.sanitize_input_data(request.form.get('address'))
        }
        
        # Comprehensive validation
        validation_errors = []
        
        if not registration_data['username'] or len(registration_data['username']) < 3:
            validation_errors.append("Username must be at least 3 characters long")
        
        if registration_data['password'] != registration_data['password_confirm']:
            validation_errors.append("Password confirmation does not match")
        
        password_valid, password_message = InputValidator.validate_password_strength(registration_data['password'])
        if not password_valid:
            validation_errors.append(password_message)
        
        if not InputValidator.validate_email_format(registration_data['email']):
            validation_errors.append("Please provide a valid email address")
        
        if validation_errors:
            for error in validation_errors:
                flash(f'❌ {error}', 'danger')
            return render_template('user_register.html')
        
        try:
            connection = get_db_connection()
            
            # Check for existing username/email
            existing_user = connection.execute(
                'SELECT id FROM users WHERE username = ? OR email = ?',
                (registration_data['username'], registration_data['email'])
            ).fetchone()
            
            if existing_user:
                flash('🚫 Username or email already registered. Please choose different credentials.', 'warning')
                connection.close()
                return render_template('user_register.html')
            
            # Create new user account with enhanced security
            hashed_password = generate_password_hash(registration_data['password'])
            user_uuid = str(uuid.uuid4())
            
            connection.execute('''
                INSERT INTO users (username, password, email, phone, address, user_uuid, created_at, last_login) 
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                registration_data['username'],
                hashed_password,
                registration_data['email'],
                registration_data['phone'],
                registration_data['address'],
                user_uuid,
                datetime.now(),
                None
            ))
            
            connection.commit()
            connection.close()
            
            system_logger.info(f"New user registered successfully: {registration_data['username']}")
            flash('🎊 Registration completed successfully! You can now sign in with your credentials.', 'success')
            return redirect(url_for('user_authentication_portal'))
            
        except sqlite3.IntegrityError as integrity_error:
            system_logger.error(f"Registration integrity error: {integrity_error}")
            flash('❌ Registration failed due to data conflict. Please try different credentials.', 'danger')
        except Exception as registration_error:
            system_logger.error(f"Registration system error: {registration_error}")
            flash('⚠️ System error during registration. Please try again later.', 'danger')
    
    return render_template('user_register.html', 
                         password_requirements="Minimum 8 characters, uppercase, lowercase, and number required")

@app.route('/dashboard/administrative-control-center')
@require_authentication('administrative')
@track_user_activity("Accessed administrative control center")
def administrative_control_center():
    """Sophisticated administrative dashboard with advanced analytics"""
    try:
        connection = get_db_connection()
        
        # Comprehensive system metrics calculation
        system_analytics = {
            'facility_metrics': {
                'total_parking_facilities': connection.execute('SELECT COUNT(*) as count FROM parking_lots').fetchone()['count'],
                'operational_facilities': connection.execute('SELECT COUNT(*) as count FROM parking_lots WHERE status = "operational"').fetchone()['count']
            },
            'space_utilization': {
                'total_parking_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots').fetchone()['count'],
                'currently_occupied': connection.execute('SELECT COUNT(*) as count FROM parking_spots WHERE status = "O"').fetchone()['count'],
                'maintenance_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots WHERE status = "M"').fetchone()['count']
            },
            'user_statistics': {
                'registered_users': connection.execute('SELECT COUNT(*) as count FROM users').fetchone()['count'],
                'active_sessions': connection.execute('SELECT COUNT(*) as count FROM reservations WHERE leaving_timestamp IS NULL').fetchone()['count']
            }
        }
        
        # Calculate advanced metrics
        total_spaces = system_analytics['space_utilization']['total_parking_spaces']
        occupied_spaces = system_analytics['space_utilization']['currently_occupied']
        
        system_analytics['performance_indicators'] = {
            'occupancy_rate': round((occupied_spaces / total_spaces * 100), 2) if total_spaces > 0 else 0,
            'available_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots WHERE status = "A"').fetchone()['count'],
            'system_efficiency': round(((total_spaces - occupied_spaces) / total_spaces * 100), 2) if total_spaces > 0 else 100
        }
        
        # Recent activity analysis
        recent_system_activities = connection.execute('''
            SELECT r.*, u.username as user_identifier, pl.prime_location_name as facility_name, 
                   ps.space_identifier, r.parking_timestamp as activity_time
            FROM reservations r
            JOIN users u ON r.user_id = u.id
            JOIN parking_spots ps ON r.spot_id = ps.id
            JOIN parking_lots pl ON ps.lot_id = pl.id
            ORDER BY r.parking_timestamp DESC
            LIMIT 8
        ''').fetchall()
        
        connection.close()
        
        return render_template('admin_dashboard.html',
                             analytics=system_analytics,
                             recent_activities=recent_system_activities,
                             dashboard_timestamp=datetime.now(),
                             admin_user=session.get('user_identity'))
    
    except Exception as dashboard_error:
        system_logger.error(f"Administrative dashboard error: {dashboard_error}")
        flash('⚠️ Dashboard loading encountered an issue. Some data may be unavailable.', 'warning')
        return render_template('admin_dashboard.html', error_mode=True)

@app.route('/management/parking-facilities-overview')
@require_authentication('administrative')
@track_user_activity("Viewed parking facilities management")
def parking_facilities_management():
    """Enhanced parking facilities management with detailed analytics"""
    try:
        connection = get_db_connection()
        
        # Advanced facilities query with comprehensive data
        facilities_data = connection.execute('''
            SELECT pl.*, 
                   COUNT(ps.id) as total_spaces,
                   SUM(CASE WHEN ps.status = "O" THEN 1 ELSE 0 END) as occupied_spaces,
                   SUM(CASE WHEN ps.status = "A" THEN 1 ELSE 0 END) as available_spaces,
                   SUM(CASE WHEN ps.status = "M" THEN 1 ELSE 0 END) as maintenance_spaces,
                   ROUND(AVG(CASE WHEN ps.status = "O" THEN 1.0 ELSE 0.0 END) * 100, 2) as occupancy_percentage
            FROM parking_lots pl
            LEFT JOIN parking_spots ps ON pl.id = ps.lot_id
            GROUP BY pl.id
            ORDER BY pl.prime_location_name
        ''').fetchall()
        
        connection.close()
        
        return render_template('admin_parking_lots.html', 
                             facilities=facilities_data,
                             management_timestamp=datetime.now(),
                             total_facilities=len(facilities_data))
    
    except Exception as facilities_error:
        system_logger.error(f"Facilities management error: {facilities_error}")
        flash('⚠️ Error loading facilities data. Please try again.', 'danger')
        return render_template('admin_parking_lots.html', facilities=[], error_mode=True)

@app.route('/management/create-parking-facility', methods=['GET', 'POST'])
@require_authentication('administrative')
@track_user_activity("Accessed facility creation form")
def create_new_parking_facility():
    """Advanced facility creation with enhanced validation"""
    if request.method == 'POST':
        facility_information = {
            'location_name': InputValidator.sanitize_input_data(request.form.get('prime_location_name')),
            'hourly_rate': request.form.get('price', '0'),
            'facility_address': InputValidator.sanitize_input_data(request.form.get('address')),
            'postal_code': InputValidator.sanitize_input_data(request.form.get('pin_code')),
            'capacity_limit': request.form.get('maximum_number_of_spots', '0')
        }
        
        # Advanced validation
        validation_issues = []
        
        if not facility_information['location_name'] or len(facility_information['location_name']) < 3:
            validation_issues.append("Facility name must be at least 3 characters")
        
        try:
            hourly_rate = float(facility_information['hourly_rate'])
            if hourly_rate <= 0:
                validation_issues.append("Hourly rate must be greater than zero")
        except ValueError:
            validation_issues.append("Invalid hourly rate format")
        
        try:
            capacity = int(facility_information['capacity_limit'])
            if capacity < 1 or capacity > 1000:
                validation_issues.append("Capacity must be between 1 and 1000 spaces")
        except ValueError:
            validation_issues.append("Invalid capacity format")
        
        if not facility_information['facility_address']:
            validation_issues.append("Facility address is required")
        
        if validation_issues:
            for issue in validation_issues:
                flash(f'❌ {issue}', 'danger')
            return render_template('add_parking_lot.html')
        
        try:
            connection = get_db_connection()
            
            # Create facility with unique identifier
            facility_uuid = str(uuid.uuid4())
            cursor = connection.execute('''
                INSERT INTO parking_lots (prime_location_name, price, address, pin_code, 
                                        maximum_number_of_spots, facility_uuid, created_at, status) 
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                facility_information['location_name'],
                float(facility_information['hourly_rate']),
                facility_information['facility_address'],
                facility_information['postal_code'],
                int(facility_information['capacity_limit']),
                facility_uuid,
                datetime.now(),
                'operational'
            ))
            
            facility_id = cursor.lastrowid
            
            # Generate parking spaces with enhanced naming
            for space_number in range(1, int(facility_information['capacity_limit']) + 1):
                space_identifier = f"PS-{facility_id:03d}-{space_number:03d}"
                connection.execute('''
                    INSERT INTO parking_spots (lot_id, status, space_identifier, created_at) 
                    VALUES (?, ?, ?, ?)
                ''', (facility_id, 'A', space_identifier, datetime.now()))
            
            connection.commit()
            connection.close()
            
            system_logger.info(f"New parking facility created: {facility_information['location_name']} with {facility_information['capacity_limit']} spaces")
            flash(f'🎉 Parking facility "{facility_information["location_name"]}" created successfully with {facility_information["capacity_limit"]} spaces!', 'success')
            return redirect(url_for('parking_facilities_management'))
            
        except Exception as creation_error:
            system_logger.error(f"Facility creation error: {creation_error}")
            flash('❌ Failed to create parking facility. Please try again.', 'danger')
    
    return render_template('add_parking_lot.html', 
                         form_title="Create New Parking Facility",
                         submit_text="Create Facility")

# User Dashboard and Booking Routes
@app.route('/dashboard/user-control-panel')
@require_authentication('standard_user')
@track_user_activity("Accessed user dashboard")
def user_control_dashboard():
    """Enhanced user dashboard with comprehensive information"""
    try:
        user_id = session['user_identity']
        connection = get_db_connection()
        
        # Get user's active parking session
        active_parking_session = connection.execute('''
            SELECT r.*, pl.prime_location_name, pl.price, ps.id as space_number,
                   ps.space_identifier, r.parking_timestamp as check_in_time
            FROM reservations r
            JOIN parking_spots ps ON r.spot_id = ps.id
            JOIN parking_lots pl ON ps.lot_id = pl.id
            WHERE r.user_id = ? AND r.leaving_timestamp IS NULL
        ''', (user_id,)).fetchone()
        
        # Calculate parking duration and cost if session is active
        if active_parking_session:
            check_in_time = datetime.fromisoformat(active_parking_session['check_in_time'])
            _, estimated_cost = parking_cost(check_in_time, datetime.now(), active_parking_session['price'])
        else:
            estimated_cost = 0
        
        # Get user's parking history with enhanced details
        parking_history = connection.execute('''
            SELECT r.*, pl.prime_location_name, pl.price, ps.space_identifier,
                   r.parking_timestamp as session_start, r.leaving_timestamp as session_end,
                   r.parking_cost as final_cost
            FROM reservations r
            JOIN parking_spots ps ON r.spot_id = ps.id
            JOIN parking_lots pl ON ps.lot_id = pl.id
            WHERE r.user_id = ?
            ORDER BY r.parking_timestamp DESC
            LIMIT 15
        ''', (user_id,)).fetchall()
        
        # User statistics
        user_statistics = {
            'total_sessions': len(parking_history),
            'total_spent': sum(float(session['final_cost'] or 0) for session in parking_history),
            'favorite_location': connection.execute('''
                SELECT pl.prime_location_name, COUNT(*) as visit_count
                FROM reservations r
                JOIN parking_spots ps ON r.spot_id = ps.id
                JOIN parking_lots pl ON ps.lot_id = pl.id
                WHERE r.user_id = ?
                GROUP BY pl.id
                ORDER BY visit_count DESC
                LIMIT 1
            ''', (user_id,)).fetchone()
        }
        
        connection.close()
        
        return render_template('user_dashboard.html',
                             active_session=active_parking_session,
                             estimated_cost=estimated_cost,
                             parking_history=parking_history,
                             user_stats=user_statistics,
                             dashboard_timestamp=datetime.now())
    
    except Exception as dashboard_error:
        system_logger.error(f"User dashboard error: {dashboard_error}")
        flash('⚠️ Dashboard loading issue. Some information may be unavailable.', 'warning')
        return render_template('user_dashboard.html', error_mode=True)

@app.route('/booking/reserve-parking-space', methods=['GET', 'POST'])
@require_authentication('standard_user')
@track_user_activity("Accessed parking booking system")
def parking_space_reservation():
    """Advanced parking space booking with intelligent selection"""
    user_id = session['user_identity']
    connection = get_db_connection()
    
    try:
        if request.method == 'POST':
            # Take the write lock first, so two people can't be given the same space
            connection.execute('BEGIN IMMEDIATE')
        
        # Check for existing active reservation
        existing_reservation = connection.execute(
            'SELECT id FROM reservations WHERE user_id = ? AND leaving_timestamp IS NULL',
            (user_id,)
        ).fetchone()
        
        if existing_reservation:
            flash('🚗 You already have an active parking session. Please end your current session before booking a new space.', 'info')
            return redirect(url_for('user_control_dashboard'))
        
        if request.method == 'POST':
            selected_facility_id = request.form.get('facility_selection', type=int)
            vehicle_information = InputValidator.sanitize_input_data(request.form.get('vehicle_details', ''))
            
            # Find optimal available space
            available_space = connection.execute('''
                SELECT ps.*, pl.prime_location_name, pl.price
                FROM parking_spots ps
                JOIN parking_lots pl ON ps.lot_id = pl.id
                WHERE ps.lot_id = ? AND ps.status = "A"
                ORDER BY ps.id
                LIMIT 1
            ''', (selected_facility_id,)).fetchone()
            
            if available_space:
                # Create reservation with enhanced tracking
                reservation_uuid = str(uuid.uuid4())
                
                connection.execute('''
                    UPDATE parking_spots SET status = "O", last_updated = ? 
                    WHERE id = ?
                ''', (datetime.now(), available_space['id']))
                
                connection.execute('''
                    INSERT INTO reservations (spot_id, user_id, parking_timestamp, 
                                            reservation_uuid, vehicle_info, status) 
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (
                    available_space['id'],
                    user_id,
                    datetime.now(),
                    reservation_uuid,
                    vehicle_information,
                    'active'
                ))
                
                connection.commit()
                
                system_logger.info(f"Parking space reserved: User {user_id} - Space {available_space['space_identifier']}")
                flash(f'🎯 Parking space successfully reserved at {available_space["prime_location_name"]}! Space: {available_space["space_identifier"]}', 'success')
                
                return redirect(url_for('user_control_dashboard'))
            else:
                connection.rollback()  # nothing to save, so let others write again
                flash('😔 No available spaces at the selected facility. Please try another location.', 'warning')
        
        # Get facilities with available spaces
        available_facilities = connection.execute('''
            SELECT pl.*, COUNT(ps.id) as available_count,
                   AVG(pl.price) as average_rate
            FROM parking_lots pl
            JOIN parking_spots ps ON pl.id = ps.lot_id
            WHERE ps.status = "A" AND pl.status = "operational"
            GROUP BY pl.id
            HAVING available_count > 0
            ORDER BY pl.prime_location_name
        ''').fetchall()
        
        return render_template('book_parking.html',
                             facilities=available_facilities,
                             booking_timestamp=datetime.now(),
                             user_id=user_id)
    
    except Exception as booking_error:
        system_logger.error(f"Booking system error: {booking_error}")
        flash('❌ Booking system temporarily unavailable. Please try again later.', 'danger')
        return redirect(url_for('user_control_dashboard'))
    finally:
        # Also undoes a half-made booking and gives the write lock back
        connection.close()

@app.route('/session/end-parking-session', methods=['POST'])
@require_authentication('standard_user')
@track_user_activity("Ended parking session")
def terminate_parking_session():
    """Enhanced parking session termination with cost calculation"""
    user_id = session['user_identity']
    connection = get_db_connection()
    
    try:
        # Lock first, so pressing the button twice can't free a space someone else has taken since
        connection.execute('BEGIN IMMEDIATE')
        
        # Find active reservation with facility details
        active_reservation = connection.execute('''
            SELECT r.*, pl.price, ps.id as space_id, pl.prime_location_name
            FROM reservations r
            JOIN parking_spots ps ON r.spot_id = ps.id
            JOIN parking_lots pl ON ps.lot_id = pl.id
            WHERE r.user_id = ? AND r.id = ? AND r.leaving_timestamp IS NULL
        ''', (user_id, request.form.get('reservation', type=int))).fetchone()
        
        if active_reservation:
            # Calculate parking cost
            check_in_time = datetime.fromisoformat(active_reservation['parking_timestamp'])
            check_out_time = datetime.now()
            hours_parked, total_cost = parking_cost(check_in_time, check_out_time, active_reservation['price'])
            
            # Update reservation
            connection.execute('''
                UPDATE reservations 
                SET leaving_timestamp = ?, parking_cost = ?, status = "completed"
                WHERE id = ?
            ''', (check_out_time, total_cost, active_reservation['id']))
            
            # Mark space as available
            connection.execute('''
                UPDATE parking_spots 
                SET status = "A", last_updated = ? 
                WHERE id = ?
            ''', (check_out_time, active_reservation['space_id']))
            
            connection.commit()
            
            system_logger.info(f"Parking session ended: User {user_id} - Cost: ₹{total_cost}")
            flash(f'✅ Parking session ended successfully! Duration: {round(hours_parked, 2)} hours. Total cost: ₹{total_cost}', 'success')
        else:
            flash('ℹ️ No active parking session found to terminate.', 'info')
    
    except Exception as termination_error:
        system_logger.error(f"Session termination error: {termination_error}")
        flash('❌ Error ending parking session. Please contact support.', 'danger')
    finally:
        connection.close()
    
    return redirect(url_for('user_control_dashboard'))

@app.route('/auth/logout')
@track_user_activity("User logged out")
def secure_logout():
    """Enhanced logout with session cleanup"""
    user_identity = session.get('user_identity', 'unknown')
    session.clear()
    
    system_logger.info(f"User logged out: {user_identity}")
    flash('👋 You have been successfully logged out. Thank you for using our parking system!', 'info')
    return redirect(url_for('application_homepage'))

# Advanced API Endpoints
@app.route('/api/v2/system-analytics')
@require_authentication('administrative')
def api_comprehensive_analytics():
    """Advanced API for system analytics"""
    try:
        connection = get_db_connection()
        
        analytics_data = {
            'system_overview': {
                'total_facilities': connection.execute('SELECT COUNT(*) as count FROM parking_lots').fetchone()['count'],
                'total_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots').fetchone()['count'],
                'occupied_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots WHERE status = "O"').fetchone()['count'],
                'available_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots WHERE status = "A"').fetchone()['count'],
                'maintenance_spaces': connection.execute('SELECT COUNT(*) as count FROM parking_spots WHERE status = "M"').fetchone()['count']
            },
            'user_metrics': {
                'total_users': connection.execute('SELECT COUNT(*) as count FROM users').fetchone()['count'],
                'active_sessions': connection.execute('SELECT COUNT(*) as count FROM reservations WHERE leaving_timestamp IS NULL').fetchone()['count']
            },
            'timestamp': datetime.now().isoformat(),
            'system_version': '2.1.0'
        }
        
        # Calculate occupancy rate
        total_spaces = analytics_data['system_overview']['total_spaces']
        occupied_spaces = analytics_data['system_overview']['occupied_spaces']
        
        analytics_data['performance_metrics'] = {
            'occupancy_rate': round((occupied_spaces / total_spaces * 100), 2) if total_spaces > 0 else 0,
            'availability_rate': round(((total_spaces - occupied_spaces) / total_spaces * 100), 2) if total_spaces > 0 else 100
        }
        
        connection.close()
        return jsonify(analytics_data)
    
    except Exception as api_error:
        system_logger.error(f"API analytics error: {api_error}")
        return jsonify({'error': 'Analytics temporarily unavailable', 'timestamp': datetime.now().isoformat()}), 500

if __name__ == '__main__':
    system_logger.info("🚀 Advanced Parking Management System starting...")
    app.config['SESSION_COOKIE_SECURE'] = False
    app.run(debug=os.environ.get('FLASK_DEBUG') == '1', host='127.0.0.1', port=5001, threaded=True)
