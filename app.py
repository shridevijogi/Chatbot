from functools import wraps 
from flask import Flask, render_template, request, jsonify
from auth import hash_password, verify_password, create_session, verify_session, login_required
from chatbot import is_database_related, generate_sql_query, fetch_data_from_database, generate_response
import mysql.connector
import logging
from database_config import db_config
from flask_cors import CORS
# config.py
import os
from dotenv import load_dotenv

load_dotenv()

db_config = {
    'host': os.getenv('DB_HOST', '127.0.0.1'),
    'user': os.getenv('DB_USER', 'root'),
    'password': os.getenv('DB_PASSWORD', 'root'),
    'database': os.getenv('DB_NAME', 'miles'),
    'auth_plugin': 'mysql_native_password'
}

import time
from datetime import datetime

# Load environment variables
load_dotenv()

app = Flask(__name__)
CORS(app)

# Configure logging
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('chatbot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

def get_db_connection():
    try:
        conn = mysql.connector.connect(**db_config)
        return conn
    except mysql.connector.Error as err:
        print(f"Database connection error: {err}")
        raise
    
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/ask", methods=["POST"])
def ask():
    start_time = time.time()
    try:
        data = request.get_json()
        if not data or 'question' not in data:
            return jsonify({"response": "Invalid request format. Please provide a 'question' field."}), 400
            
        user_question = data.get("question", "").strip()
        
        if not user_question:
            return jsonify({"response": "Please enter a question."}), 400
        
        logger.info(f"Processing question: '{user_question}'")
        
        if is_database_related(user_question):
            logger.debug("Question is database-related")
            
            sql_query = generate_sql_query(user_question)
            logger.debug(f"Generated SQL: {sql_query}")
            
            if "ERROR" in sql_query:
                return jsonify({"response": sql_query}), 400
            
            data = None
            last_error = None
            for attempt in range(3):
                try:
                    data = fetch_data_from_database(sql_query)
                    break
                except Exception as e:
                    last_error = str(e)
                    logger.error(f"Attempt {attempt + 1} failed: {last_error}")
                    if attempt == 2:
                        return jsonify({
                            "response": "I couldn't connect to the database after multiple attempts",
                            "details": last_error
                        }), 500
                    time.sleep(1)
            
            response = generate_response(user_question, data)
        else:
            logger.debug("Question is not database-related")
            response = generate_response(user_question)
        
        processing_time = time.time() - start_time
        logger.info(f"Response generated in {processing_time:.2f} seconds")
        return jsonify({"response": response})
    
    except Exception as e:
        logger.error(f"Error in /ask endpoint: {str(e)}", exc_info=True)
        return jsonify({
            "response": "Sorry, I encountered an error processing your request. Please try again.",
            "error": str(e)
        }), 500

@app.route("/register", methods=["POST"])
def register():
    start_time = time.time()
    try:
        data = request.get_json()
        if not data or 'username' not in data or 'email' not in data or 'password' not in data:
            return jsonify({"error": "Missing required fields"}), 400

        # First verify user doesn't exist in a separate connection
        check_conn = get_db_connection()
        with check_conn.cursor(dictionary=True) as check_cursor:
            check_cursor.execute(
                "SELECT id FROM users WHERE email = %s OR username = %s", 
                (data['email'], data['username'])
            )
            if check_cursor.fetchone():
                return jsonify({"error": "User already exists"}), 409
        check_conn.close()

        # Create user in a new connection
        user_conn = get_db_connection()
        with user_conn.cursor(dictionary=True) as user_cursor:
            hashed_pw = hash_password(data['password'])
            user_cursor.execute(
                "INSERT INTO users (username, email, password_hash) VALUES (%s, %s, %s)",
                (data['username'], data['email'], hashed_pw)
            )
            user_id = user_cursor.lastrowid
            user_conn.commit()
        user_conn.close()

        # Create session in yet another connection
        token = create_session(user_id)
        if not token:
            raise Exception("Failed to create session")

        # Get user details
        user_conn = get_db_connection()
        with user_conn.cursor(dictionary=True) as user_cursor:
            user_cursor.execute(
                "SELECT id, username, email FROM users WHERE id = %s", 
                (user_id,)
            )
            new_user = user_cursor.fetchone()
        user_conn.close()

        return jsonify({
            "message": "Registration successful",
            "token": token,
            "user": {
                "id": new_user['id'],
                "username": new_user['username'],
                "email": new_user['email'],
                "plan": "free"
            }
        })
        
    except Exception as e:
        logger.error(f"Registration error: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500

@app.route("/health")
def health_check():
    """Endpoint for service health monitoring."""
    try:
        # Test database connection
        connection = get_db_connection()  # Use the existing connection function
        connection.close()
        return jsonify({
            "status": "healthy",
            "database": "connected",
            "timestamp": datetime.now().isoformat()
        })
    except Exception as e:
        return jsonify({
            "status": "degraded",
            "database": "disconnected",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }), 500

    


@app.route("/login", methods=["POST"])
def login():
    data = request.get_json()
    if not data or 'email' not in data or 'password' not in data:
        return jsonify({"error": "Missing email or password"}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        # Debug: Print the actual query being executed
        query = "SELECT id, username, email, password_hash, plan FROM users WHERE email = %s"
        print(f"Executing query: {query} with email: {data['email']}")
        
        cursor.execute(query, (data['email'],))
        user = cursor.fetchone()
        
        if not user:
            return jsonify({"error": "User not found"}), 404
            
        if 'password_hash' not in user:
            return jsonify({
                "error": "Database schema mismatch",
                "details": "password_hash column not found in user record"
            }), 500
            
        if not verify_password(data['password'], user['password_hash']):
            return jsonify({"error": "Invalid password"}), 401
            
        token = create_session(user['id'])
        if not token:
            return jsonify({"error": "Failed to create session"}), 500
        
        return jsonify({
            "message": "Login successful",
            "token": token,
            "user": {
                "id": user['id'],
                "username": user.get('username', ''),
                "email": user['email'],
                "plan": user.get('plan', 'free')
            }
        })
        
    except mysql.connector.Error as err:
        error_details = {
            "error": "Database error",
            "errno": err.errno,
            "sqlstate": err.sqlstate,
            "message": str(err),
            "connection_info": {
                "host": db_config['host'],
                "database": db_config['database'],
                "user": db_config['user']
            }
        }
        return jsonify(error_details), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()
        
            
@app.route("/profile", methods=["GET"])
@login_required
def get_profile(user):
    return jsonify({
        "user": {
            "id": user['id'],
            "username": user['username'],
            "email": user['email'],
            "plan": user['plan']
        }
    })

@app.route("/logout", methods=["POST"])
@login_required
def logout(user):
    token = request.headers.get('Authorization')
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute(
            "DELETE FROM sessions WHERE session_token = %s",
            (token,)
        )
        conn.commit()
        
        return jsonify({"message": "Logged out successfully"})
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if 'conn' in locals():
            conn.close()

@app.route("/db-schema", methods=["GET"])
def check_db_schema():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        # Check tables exist
        cursor.execute("SHOW TABLES")
        tables = [t['Tables_in_miles'] for t in cursor.fetchall()]
        
        schema = {}
        for table in ['users', 'sessions']:
            if table not in tables:
                schema[table] = "MISSING"
                continue
                
            cursor.execute(f"SHOW CREATE TABLE {table}")
            create_table = cursor.fetchone()['Create Table']
            cursor.execute(f"SHOW COLUMNS FROM {table}")
            columns = {col['Field']: col for col in cursor.fetchall()}
            
            schema[table] = {
                "exists": True,
                "columns": list(columns.keys()),
                "create_statement": create_table
            }
        
        return jsonify({
            "status": "success",
            "schema": schema,
            "required_columns": {
                "users": ['id', 'username', 'email', 'password_hash'],
                "sessions": ['id', 'user_id', 'session_token']
            }
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if 'conn' in locals():
            conn.close()

@app.route("/db-status", methods=["GET"])
def db_status():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # Check tables exist
        cursor.execute("SHOW TABLES")
        tables = [t[f"Tables_in_{os.getenv('DB_NAME', 'miles')}"] for t in cursor.fetchall()]

        # Check users table structure
        users_columns = []
        if 'users' in tables:
            cursor.execute("SHOW COLUMNS FROM users")
            users_columns = [col['Field'] for col in cursor.fetchall()]

        # Check sessions table structure
        sessions_columns = []
        if 'sessions' in tables:
            cursor.execute("SHOW COLUMNS FROM sessions")
            sessions_columns = [col['Field'] for col in cursor.fetchall()]

        return jsonify({
            "status": "success",
            "tables": tables,
            "users_columns": users_columns,
            "sessions_columns": sessions_columns,
            "required_columns": {
                "users": ['id', 'username', 'email', 'password_hash'],
                "sessions": ['id', 'user_id', 'session_token']
            }
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if 'conn' in locals():
            conn.close()

@app.route("/debug/db-check")
def debug_db_check():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        # Check current database
        cursor.execute("SELECT DATABASE()")
        db_name = cursor.fetchone()['DATABASE()']
        
        # Check users table exists
        cursor.execute("SHOW TABLES LIKE 'users'")
        users_exists = cursor.fetchone() is not None
        
        # Check username column
        cursor.execute("SHOW COLUMNS FROM users LIKE 'username'")
        username_col = cursor.fetchone()
        
        # Test query
        cursor.execute("SELECT id, username FROM users LIMIT 1")
        test_query = cursor.fetchone()
        
        return jsonify({
            "status": "success",
            "connected_database": db_name,
            "users_table_exists": users_exists,
            "username_column": username_col,
            "test_query": test_query
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if 'conn' in locals():
            conn.close()

@app.route("/debug/db-status", methods=["GET"])
def debug_db_status():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # 1. Check connection
        cursor.execute("SELECT 1 AS test")
        connection_test = cursor.fetchone()

        # 2. Check tables exist
        cursor.execute("SHOW TABLES")
        tables = [t[f"Tables_in_{os.getenv('DB_NAME', 'miles')}"] for t in cursor.fetchall()]

        # 3. Check users table structure
        users_columns = []
        if 'users' in tables:
            cursor.execute("DESCRIBE users")
            users_columns = cursor.fetchall()

        # 4. Check sessions table structure
        sessions_columns = []
        if 'sessions' in tables:
            cursor.execute("DESCRIBE sessions")
            sessions_columns = cursor.fetchall()

        # 5. Check foreign keys
        cursor.execute("""
            SELECT TABLE_NAME, COLUMN_NAME, 
                   CONSTRAINT_NAME, REFERENCED_TABLE_NAME
            FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
        """)
        foreign_keys = cursor.fetchall()

        return jsonify({
            "status": "success",
            "connection_test": connection_test,
            "tables": tables,
            "users_columns": users_columns,
            "sessions_columns": sessions_columns,
            "foreign_keys": foreign_keys,
            "required_columns": {
                "users": ['id', 'username', 'email', 'password_hash'],
                "sessions": ['id', 'user_id', 'session_token']
            }
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if 'conn' in locals():
            conn.close()

@app.route("/test-connection")
def test_connection():
    try:
        # Test app.py connection
        conn_app = get_db_connection()
        cursor_app = conn_app.cursor()
        cursor_app.execute("SELECT DATABASE()")
        db_app = cursor_app.fetchone()
        conn_app.close()

        # Test chatbot.py connection
        from chatbot import connect_to_database
        conn_chatbot = connect_to_database()
        cursor_chatbot = conn_chatbot.cursor()
        cursor_chatbot.execute("SELECT DATABASE()")
        db_chatbot = cursor_chatbot.fetchone()
        conn_chatbot.close()

        return jsonify({
            "app.py_connection": db_app[0],
            "chatbot.py_connection": db_chatbot[0],
            "status": "success" if db_app[0] == db_chatbot[0] == "miles" else "mismatch"
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/user/stats", methods=["GET"])
@login_required
def get_user_stats(user):
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        # Get join date
        cursor.execute("SELECT created_at FROM users WHERE id = %s", (user['id'],))
        user_data = cursor.fetchone()
        
        # Count conversations (you might want to store this in database)
        # For now using the local storage count from frontend
        
        return jsonify({
            "status": "success",
            "stats": {
                "join_date": user_data['created_at'].strftime("%B %d, %Y") if user_data.get('created_at') else "Recently",
                "conversation_count": 0  # You can implement proper counting
            }
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if 'conn' in locals():
            conn.close()

@app.route("/user/upgrade", methods=["POST"])
@login_required
def upgrade_plan(user):
    try:
        # In a real app, you would integrate with a payment processor
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute(
            "UPDATE users SET plan = 'pro' WHERE id = %s",
            (user['id'],)
        )
        conn.commit()
        
        return jsonify({
            "message": "Plan upgraded successfully",
            "plan": "pro"
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if 'conn' in locals():
            conn.close()

@app.route("/debug/columns", methods=["GET"])
def debug_columns():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        # Test 1: Direct column access
        cursor.execute("SELECT username FROM users LIMIT 1")
        test1 = cursor.fetchone()
        
        # Test 2: Backtick-quoted column
        cursor.execute("SELECT `username` FROM users LIMIT 1")
        test2 = cursor.fetchone()
        
        # Test 3: Show columns
        cursor.execute("SHOW COLUMNS FROM users LIKE 'username'")
        col_def = cursor.fetchone()
        
        return jsonify({
            "direct_access": test1,
            "quoted_access": test2,
            "column_definition": col_def
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route("/debug/schema-verify")
def debug_schema_verify():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        # Check users table
        cursor.execute("DESCRIBE users")
        users_columns = {col['Field']: col for col in cursor.fetchall()}
        
        # Check sessions table
        cursor.execute("DESCRIBE sessions")
        sessions_columns = {col['Field']: col for col in cursor.fetchall()}
        
        # Verify foreign key relationship
        cursor.execute("""
            SELECT TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
            FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
            AND REFERENCED_TABLE_NAME IS NOT NULL
        """)
        foreign_keys = cursor.fetchall()
        
        return jsonify({
            "users_columns": users_columns,
            "sessions_columns": sessions_columns,
            "foreign_keys": foreign_keys,
            "required_columns": {
                "users": ['id', 'username', 'email', 'password_hash'],
                "sessions": ['id', 'user_id', 'session_token', 'expires_at']
            }
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            conn.close()


if __name__ == "__main__":
    app.run(debug=True, port=5000, host='0.0.0.0')
