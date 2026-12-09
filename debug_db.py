# debug_db.py
import functions
try:
    rows = functions.fetch_active_customers()
    print(f"Got {len(rows)} row(s): {rows}")
except Exception as e:
    print("FAILED:", repr(e))