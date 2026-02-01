# database_config.py
import os
from dotenv import load_dotenv

load_dotenv()

db_config = {
    'host': os.getenv('DB_HOST', '127.0.0.1'),
    'user': os.getenv('DB_USER', 'root'),
    'password': os.getenv('DB_PASSWORD', 'root'),
    'database': os.getenv('DB_NAME', 'miles'),
    'auth_plugin': 'mysql_native_password',
    'pool_name': 'miles_pool',
    'pool_size': 5,
    'autocommit': True
}
