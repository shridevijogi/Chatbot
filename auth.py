from functools import wraps
from flask import jsonify, request
import mysql.connector
import bcrypt
import secrets
import datetime
from datetime import timedelta
from dotenv import load_dotenv
import os
from database_config import db_config
from dotenv import load_dotenv

load_dotenv()

db_config = {
    'host': os.getenv('DB_HOST'),
    'user': os.getenv('DB_USER'),
    'password': os.getenv('DB_PASSWORD'),
    'database': os.getenv('DB_NAME'),
    'auth_plugin': 'mysql_native_password'
}

def get_db_connection():
    try:
        conn = mysql.connector.connect(
            host=db_config['host'],
            user=db_config['user'],
            password=db_config['password'],
            database=db_config['database'],
            auth_plugin=db_config['auth_plugin'],
            pool_name='miles_pool',
            pool_size=5,
            autocommit=True
        )
        # Verify connection
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.close()
        return conn
    except mysql.connector.Error as err:
        print(f"Database connection failed: {err}")
        print(f"Attempted connection to: {db_config['database']} on {db_config['host']}")
        raise

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception as e:
        print(f"Password verification error: {e}")
        return False

def create_session(user_id: int) -> str:
    max_retries = 3
    retry_delay = 0.1
    
    for attempt in range(max_retries):
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            
            # Generate random token
            token = secrets.token_urlsafe(64)
            expires_at = datetime.datetime.now() + timedelta(days=7)
            
            # Use a separate connection for session creation
            cursor.execute(
                "INSERT INTO sessions (user_id, session_token, expires_at) VALUES (%s, %s, %s)",
                (user_id, token, expires_at)
            )
            conn.commit()
            return token
            
        except mysql.connector.Error as err:
            print(f"Session creation error: {err}")
            if conn:
                conn.rollback()
            
            # Deadlock detected - retry
            if err.errno == 1213 and attempt < max_retries - 1:
                time.sleep(retry_delay * (attempt + 1))
                continue
                
            raise  # Re-raise the exception if we've exhausted retries
                
        finally:
            if conn:
                conn.close()
    
    return None

def verify_session(token: str) -> dict:
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        cursor.execute(
            "SELECT * FROM sessions WHERE session_token = %s AND expires_at > NOW()",
            (token,)
        )
        session = cursor.fetchone()
        
        if not session:
            return None
        
        cursor.execute(
            "SELECT id, username, email, plan FROM users WHERE id = %s",
            (session['user_id'],)
        )
        user = cursor.fetchone()
        
        return user
    except mysql.connector.Error as err:
        print(f"Session verification error: {err}")
        return None
    finally:
        if conn:
            conn.close()

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = request.headers.get('Authorization')
        if not token:
            return jsonify({'error': 'Authorization token missing'}), 401
        
        user = verify_session(token)
        if not user:
            return jsonify({'error': 'Invalid or expired token'}), 401
        
        return f(user, *args, **kwargs)
    return decorated_function
