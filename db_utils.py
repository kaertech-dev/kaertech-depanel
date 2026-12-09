# db_utils.py
"""
Database access layer for SMT Auto Print.

Centralizes:
  - Connecting to MySQL using credentials from settings.ini [DB_CONFIG].
  - Loading active customers from projectsdb.projects.
  - Loading models (and their barcode model_code) for a customer from
    smt.panel_coding, keyed by product_name.
  - Inserting printed panel serials into smt.smt_print_records.

All SQL lives in settings.ini under [QUERIES] so it can be changed
without touching code. See encrypt_db_password.py for how DB_PASSWORD
is stored (NOT bcrypt -- bcrypt can't be reversed to log in with, so we
use reversible Fernet encryption with a key kept in a separate file).

Needs: pymysql, cryptography   (pip install pymysql cryptography --break-system-packages)
"""

import os
import sys
import configparser
from datetime import datetime

import pymysql
from cryptography.fernet import Fernet


# --------------------------------------------------------------------------
# Paths (mirrors the same convention used elsewhere in the app so this
# module works standalone regardless of which other module imports it)
# --------------------------------------------------------------------------
def exe_dir_path(filename: str) -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), filename)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


INI_FILE = exe_dir_path("settings.ini")
KEY_FILE = exe_dir_path("db_secret.key")

# interpolation=None is essential here: ConfigParser's default
# (Basic)Interpolation treats a bare "%" specially (it wants "%%" or
# "%(name)s"), so any query in [QUERIES] containing a plain "%s" MySQL
# placeholder would raise
#   InterpolationSyntaxError: '%' must be followed by '%' or '(', found: '%'
# the moment it's read. Turning interpolation off makes "%" just a
# character again, which is what SQL needs it to be.
_cfg = configparser.ConfigParser(interpolation=None)
_cfg.optionxform = str
if not _cfg.read(INI_FILE):
    print(f"[WARNING] settings.ini not found at {INI_FILE}. db_utils has no config.")


def reload_config() -> bool:
    """Re-reads settings.ini so edits to [QUERIES] / [DB_CONFIG] take effect
    immediately, without restarting the exe."""
    global _cfg
    fresh = configparser.ConfigParser(interpolation=None)
    fresh.optionxform = str
    if not fresh.read(INI_FILE):
        print(f"[WARNING] settings.ini not found at {INI_FILE} during reload.")
        return False
    _cfg = fresh
    return True


# --------------------------------------------------------------------------
# Credentials
# --------------------------------------------------------------------------
def _load_fernet() -> Fernet:
    try:
        with open(KEY_FILE, "rb") as f:
            key = f.read().strip()
    except FileNotFoundError:
        raise RuntimeError(
            f"Missing {KEY_FILE}. Run encrypt_db_password.py once to generate "
            "the key and store the encrypted DB password in settings.ini."
        )
    return Fernet(key)


def _get_db_password() -> str:
    enc = _cfg.get("DB_CONFIG", "DB_PASSWORD_ENC", fallback=None)
    if not enc:
        raise RuntimeError(
            "No [DB_CONFIG] DB_PASSWORD_ENC entry in settings.ini. "
            "Run encrypt_db_password.py to set it."
        )
    fernet = _load_fernet()
    return fernet.decrypt(enc.encode("utf-8")).decode("utf-8")


def _get_query(name: str) -> str:
    q = _cfg.get("QUERIES", name, fallback=None)
    if not q:
        raise RuntimeError(f"No [QUERIES] '{name}' entry configured in settings.ini.")
    return q.strip()


# --------------------------------------------------------------------------
# Connection
# --------------------------------------------------------------------------
def get_connection(database: str = None):
    reload_config()
    host = _cfg.get("DB_CONFIG", "DB_HOST", fallback=None)
    port = _cfg.getint("DB_CONFIG", "DB_PORT", fallback=3306)
    user = _cfg.get("DB_CONFIG", "DB_USER", fallback=None)
    if not host or not user:
        raise RuntimeError("Incomplete [DB_CONFIG] in settings.ini (need DB_HOST / DB_USER).")
    password = _get_db_password()
    return pymysql.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        connect_timeout=5,
        cursorclass=pymysql.cursors.DictCursor,
    )


# --------------------------------------------------------------------------
# Active customers
# --------------------------------------------------------------------------
def get_active_customers() -> list:
    """
    Returns schema names from projectsdb.projects where status='active'.
    Query text lives in settings.ini [QUERIES] active_customers, e.g.:
        SELECT schemadb FROM projectsdb.projects WHERE status = 'active'
    """
    query = _get_query("active_customers")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            rows = cur.fetchall()
        return [row["schemadb"] for row in rows if row.get("schemadb")]
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Models for a customer (from smt.panel_coding, keyed by product_name)
# --------------------------------------------------------------------------
def get_models_for_customer(customer: str) -> list:
    """
    Returns the model_name values in smt.panel_coding where
    product_name = `customer`. `customer` is whatever came out of
    projectsdb.projects.schemadb (get_active_customers) -- this assumes
    that value matches smt.panel_coding.product_name exactly.
    """
    query = _get_query("models_for_customer")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(query, (customer,))
            rows = cur.fetchall()
    finally:
        conn.close()

    return [row["model_name"] for row in rows if row.get("model_name")]


# --------------------------------------------------------------------------
# Recording a print job into <schema>.<model>_panel
# --------------------------------------------------------------------------
def get_model_code(customer: str, model: str):
    """
    Looks up the barcode model code for `model` under `customer`
    (product_name) from smt.panel_coding (column: model_code). This is the
    code baked into every barcode (K1 + code + year + julian day +
    counter) -- returns None if no row matches, so callers can show a
    clear error instead of printing a malformed barcode.
    """
    query = _get_query("model_code_lookup")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(query, (customer, model))
            row = cur.fetchone()
    finally:
        conn.close()

    if not row:
        return None
    return row.get("model_code") or next(iter(row.values()), None)


def insert_panel_rows(schema: str, model: str, model_code: str, barcodes: list,
                       po_num: str, operator_en: str, shift: str, remarks: str = "",
                       when: datetime = None) -> None:
    """
    Inserts one row per barcode into smt.smt_print_records.
    Columns: panel_sn, po_num, customer, model, model_code, operator_en,
    shift, date_time, remarks.
    """
    when = when or datetime.now()
    date_str = when.strftime("%Y-%m-%d %H:%M:%S")

    sql = _get_query("panel_insert")

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.executemany(
                sql,
                [
                    (barcode, po_num, schema, model, model_code, operator_en, shift, date_str, remarks)
                    for barcode in barcodes
                ],
            )
        conn.commit()
    finally:
        conn.close()