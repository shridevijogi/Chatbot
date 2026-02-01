import mysql.connector
import groq
import os
import time
import re
from database_config import db_config
from typing import Optional, List, Any, Dict
from datetime import datetime

# Configure Groq API key
GROQ_API_KEY = "your_api_key"
client = .Client(api_key=GROQ_API_KEY)

# Database configuration - updated to use miles_chat_history
db_config = {
    'host': os.getenv('DB_HOST', '127.0.0.1'),
    'user': os.getenv('DB_USER', 'root'),
    'password': os.getenv('DB_PASSWORD', 'root'),
    'database': os.getenv('DB_NAME', 'miles'),
    'auth_plugin': 'mysql_native_password'
}

def connect_to_database() -> Optional[mysql.connector.MySQLConnection]:
    try:
        connection = mysql.connector.connect(**db_config)
        print(f"{datetime.now()} - ✅ Database connection successful")
        return connection
    except mysql.connector.Error as err:
        print(f"{datetime.now()} - ❌ Database Connection Error: {err}")
        return None

def is_database_related(user_question: str) -> bool:
    keywords = [
        "table", "tables", "column", "database", "schema", 
        "fetch", "retrieve", "select", "show tables", 
        "list tables", "show all tables", "miles database",
        "what tables", "which tables", "tables in miles",
        "query", "sql", "data in", "records", "entries"
    ]
    question = user_question.lower()
    return any(keyword in question for keyword in keywords)

def generate_sql_query(user_question: str) -> str:
    question = user_question.lower()
    
    if any(phrase in question for phrase in ["show tables", "list tables", "show all tables", "tables in miles"]):
        return "SHOW TABLES;"
    
    try:
        prompt = f"""
        The user asked: "{user_question}"
        Generate a valid MySQL query to answer this question.
        Return ONLY the SQL query with no additional text or explanations.
        The database name is 'miles_chat_history'.
        """
        
        for attempt in range(3):
            try:
                response = client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1
                )
                sql_query = response.choices[0].message.content.strip()
                sql_query = re.sub(r"```sql|```", "", sql_query).strip()
                
                if not sql_query.upper().startswith(("SELECT", "SHOW", "DESCRIBE")):
                    raise ValueError("Invalid SQL query generated")
                    
                return sql_query
            except Exception as e:
                print(f"{datetime.now()} - Attempt {attempt + 1} failed: {str(e)}")
                time.sleep(1)
                
        return "ERROR: Could not generate valid SQL query."
    except Exception as e:
        print(f"{datetime.now()} - SQL generation failed: {str(e)}")
        return f"ERROR: {str(e)}"

def fetch_data_from_database(sql_query: str) -> Optional[List[Any]]:
    print(f"{datetime.now()} - 🔹 Executing SQL: {sql_query}")
    
    try:
        connection = connect_to_database()
        if not connection:
            return None

        cursor = connection.cursor(dictionary=True)
        cursor.execute(sql_query)
        
        if sql_query.strip().upper().startswith("SHOW TABLES"):
            result = [table[f"Tables_in_{db_config['database']}"] for table in cursor.fetchall()]
        else:
            result = cursor.fetchall()
            
        print(f"{datetime.now()} - 🔹 Query result: {result}")
        return result
    except mysql.connector.Error as err:
        print(f"{datetime.now()} - ❌ SQL Error ({err.errno}): {err.msg}")
        print(f"{datetime.now()} - ❌ SQL State: {err.sqlstate}")
        return None
    finally:
        if 'connection' in locals() and connection:
            connection.close()

def generate_response(user_question: str, data: Optional[List[Any]] = None) -> str:
    try:
        if data is None:
            prompt = f"The user asked: \"{user_question}\"\nProvide a helpful answer."
        else:
            if not data:
                prompt = f"The user asked: \"{user_question}\"\nThe query returned no results."
            else:
                if isinstance(data[0], str) or "SHOW TABLES" in user_question.upper():
                    tables_list = "\n".join([f"- {table}" for table in data])
                    prompt = f"The user asked: \"{user_question}\"\nDatabase tables:\n{tables_list}"
                else:
                    prompt = f"The user asked: \"{user_question}\"\nQuery results: {data}"
        
        for attempt in range(3):
            try:
                response = client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.3
                )
                return response.choices[0].message.content.strip()
            except Exception as e:
                print(f"{datetime.now()} - Response generation attempt {attempt + 1} failed: {e}")
                time.sleep(1)
                
        return "I couldn't generate a response. Please try again."
    except Exception as e:
        print(f"{datetime.now()} - ❌ Response generation failed: {e}")
        return "Sorry, I encountered an error processing your request."

if __name__ == "__main__":
    # Test database connection
    conn = connect_to_database()
    if conn:
        conn.close()
