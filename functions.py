# functions.py
import win32print
import sys
import os
import configparser
from PyQt5.QtWidgets import QMessageBox
import time
from datetime import datetime
import pymysql
import pymysql.cursors
from cryptography.fernet import Fernet

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
def resource_path(filename: str) -> str:
    if hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, filename)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)

def exe_dir_path(filename: str) -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), filename)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)

INI_FILE = exe_dir_path("settings.ini")

# NOTE: interpolation=None is required because [QUERIES] values contain raw
# SQL "%s" placeholders. ConfigParser's default BasicInterpolation treats
# "%" specially and will raise InterpolationSyntaxError on a bare "%s".
# If your existing settings.ini already has "%%s" anywhere to work around
# that, change it back to a single "%s" now that interpolation is off.
_cfg = configparser.ConfigParser(interpolation=None)
_cfg.optionxform = str
KEY_FILE = exe_dir_path("db_secret.key")

if not _cfg.read(INI_FILE):
    print(f"[WARNING] settings.ini not found at {INI_FILE}. Using built-in defaults.")


def save_ini() -> None:
    with open(INI_FILE, "w", encoding="utf-8") as f:
        _cfg.write(f)

def reload_config() -> bool:
    """
    Re-reads settings.ini fresh from disk so edits made to it while the exe
    is running (e.g. tweaking the ZPL barcode template or a [QUERIES] entry)
    take effect immediately, without restarting the exe.
    """
    global _cfg
    fresh = configparser.ConfigParser(interpolation=None)
    fresh.optionxform = str
    if not fresh.read(INI_FILE):
        print(f"[WARNING] settings.ini not found at {INI_FILE} during reload.")
        return False
    _cfg = fresh
    return True

# Depanel no longer relies on CSV lookups. Product/model authoring and
# validation are resolved from the live database table smt.panel_coding.

# --------------------------------------------------------------------------
# Barcode logic (PANEL barcode, printed at the panel/board stage)
#   K1 + model_code_name(3) + year(last digit, 1) + julian_day(3) + incr(4)
#   Example: K1 VVJ 6 054 0001  ->  K1VVJ6054000
# --------------------------------------------------------------------------
BARCODE_LEN = 13  # "K1"(2) + code(3) + year(1) + jday(3) + incr(4)

def make_barcode(model_code: str, year_digit: str, jday_str: str, incr: int) -> str:
    return f"K1{model_code}{year_digit}{jday_str}{incr:04d}"

def compute_next_increment(year_digit: str, jday_str: str) -> int:
    ensure_csv_files()
    max_incr = 0
    with open(MAIN_CSV, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            for col in ("First Barcode", "Last Barcode"):
                bc = (row.get(col) or "").strip()
                if len(bc) != BARCODE_LEN or not bc.startswith("K1"):
                    continue
                bc_year = bc[5:6]
                bc_jday = bc[6:9]
                bc_incr = bc[9:13]
                if bc_year == year_digit and bc_jday == jday_str:
                    try:
                        max_incr = max(max_incr, int(bc_incr))
                    except ValueError:
                        pass
    return max_incr + 1

def generate_barcodes(model_code: str, qty: int):
    now = datetime.now()
    year_digit = str(now.year)[-1]
    jday_str = f"{now.timetuple().tm_yday:03d}"
    start = compute_next_increment(year_digit, jday_str)
    barcodes = [make_barcode(model_code, year_digit, jday_str, start + i) for i in range(qty)]
    return barcodes, now

# ─────────────────────────────────────────────
# PRINTER
# ─────────────────────────────────────────────

def load_zpl(path: str) -> str:
    if not os.path.exists(path):
        raise FileNotFoundError(f"ZPL file not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()

def printer_exists(name: str) -> bool:
    printers = win32print.EnumPrinters(
        win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    )
    return name in {p[2] for p in printers}

def send_to_printer(zpl: str, printer_name: str) -> None:
    hp = win32print.OpenPrinter(printer_name)
    try:
        win32print.StartDocPrinter(hp, 1, ("ZPL Label", None, "RAW"))
        win32print.StartPagePrinter(hp)
        win32print.WritePrinter(hp, zpl.encode("utf-8"))
        win32print.EndPagePrinter(hp)
        win32print.EndDocPrinter(hp)
    finally:
        win32print.ClosePrinter(hp)

# --------------------------------------------------------------------------
# ZPL barcode printing (qty-driven)
# --------------------------------------------------------------------------
def get_zpl_template(label_type: str = None) -> str:
    reload_config()
    dpi = _cfg.get("BARCODE_ZPL_CODE", "barcode_type", fallback="").strip().lower()
    linear_barcode = (label_type or "").strip().lower() == "barcode"
    if dpi == "300 dpi":
        template_key = "300_dpi_linear_barcode" if linear_barcode else "300_dpi_barcode"
    elif dpi == "600 dpi":
        template_key = "600_dpi_linear_barcode" if linear_barcode else "600_dpi_barcode"
    else:
        template_key = None
    template = _cfg.get("BARCODE_ZPL_CODE", template_key, fallback=None) if template_key else None
    if not template:
        raise ValueError(f"No [BARCODE_ZPL_CODE] '{template_key or 'barcode_type'}' entry found in settings.ini.")
    return template.strip()

def build_zpl_for_barcode(barcode: str, label_type: str = None) -> str:
    return get_zpl_template(label_type).replace("{make_barcode}", barcode)

def get_configured_printer_name() -> str:
    printer_name = _cfg.get("PRINTER", "printer_name", fallback=None)
    if not printer_name:
        raise ValueError("No [PRINTER] printer_name configured in settings.ini.")
    return printer_name

def print_barcodes(barcodes: list, printer_name: str = None, copies: int = 1,
                   label_type: str = None) -> None:
    printer_name = printer_name or get_configured_printer_name()

    if not printer_exists(printer_name):
        raise RuntimeError(f"Printer '{printer_name}' not found.")

    for barcode in barcodes:
        zpl = build_zpl_for_barcode(barcode, label_type=label_type)
        for i in range(copies):
            send_to_printer(zpl, printer_name)

def reprint_barcodes(barcodes: list, printer_name: str = None, copies: int = 1,
                     label_type: str = None) -> None:
    """
    Resends already-generated barcodes to the printer -- no series_num
    generation, no duplicate-panel check, no DB inserts. Meant for the
    "Reprint" button, which just reprints whatever was last printed in
    this session.
    """
    if not barcodes:
        raise ValueError("Nothing to reprint yet.")
    print_barcodes(barcodes, printer_name=printer_name, copies=copies, label_type=label_type)

def get_fernet_key() -> bytes:
    """
    DB_PASSWORD_ENC in settings.ini is a Fernet token, so a matching key is
    required to decrypt it. Put it under [DB_CONFIG] fernet_key = ... in
    settings.ini, or set the DEPANEL_FERNET_KEY environment variable.
    NOTE: the actual key isn't included here — it must be supplied by whoever
    originally encrypted DB_PASSWORD_ENC.
    """
    key = _cfg.get("DB_CONFIG", "fernet_key", fallback=None) or os.environ.get("DEPANEL_FERNET_KEY")
    if not key:
        raise ValueError(
            "No Fernet key found. Add 'fernet_key' under [DB_CONFIG] in settings.ini, "
            "or set the DEPANEL_FERNET_KEY environment variable."
        )
    return key.encode() if isinstance(key, str) else key

def decrypt_db_password() -> str:
    enc = _cfg.get("DB_CONFIG", "DB_PASSWORD_ENC", fallback=None)
    if not enc:
        raise ValueError("No DB_PASSWORD_ENC configured in settings.ini.")
    f = Fernet(get_fernet_key())
    return f.decrypt(enc.encode()).decode()

def get_db_connection(schema: str = None):
    return pymysql.connect(
        host=_cfg.get("DB_CONFIG", "DB_HOST"),
        port=int(_cfg.get("DB_CONFIG", "DB_PORT", fallback="3306")),
        user=_cfg.get("DB_CONFIG", "DB_USER"),
        password=decrypt_db_password(),   # was decrypt_db_password()
        database=schema,
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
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
    """
    Central lookup for every SQL string used by this module. All queries
    live in settings.ini under [QUERIES] so they can be tweaked without
    touching/rebuilding the exe. Templates that need a dynamic table name
    (per-customer, per-model tables) use a "{table}" placeholder that
    callers fill in with str.format(table=...) — this is separate from the
    "%s" placeholders pymysql substitutes, so the two don't collide.
    """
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

def get_operator_en(operator_en: str) -> str:
    """
    Confirms `operator_en` is a real, registered operator in
    operators.main and returns it back if so, or "" if not found / not
    provided. Used to verify the operator typed into Test Details is
    actually registered before letting them run the station.
    """
    if not operator_en:
        return ""
    query = _get_query("operator_lookup")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(query, (operator_en,))
            result = cur.fetchone()
            return result["operator_en"] if result else ""
    finally:
        conn.close()

# --------------------------------------------------------------------------
# Models for a customer (from smt.panel_coding, keyed by product_name)
# --------------------------------------------------------------------------
def get_models_for_customer(customer: str) -> list:
    """
    Returns the model_name values in smt.panel_coding where
    Customer = `customer`. `customer` is whatever came out of
    projectsdb.projects.schemadb (get_active_customers) -- this assumes
    that value matches smt.panel_coding.Customer exactly.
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

def fetch_active_customers() -> list:
    """Active projects/customers, straight from projectsdb.projects."""
    query = _get_query("active_customers")
    conn = get_db_connection("projectsdb")
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            return cur.fetchall()
    finally:
        conn.close()

def fetch_customer_schema(customer_row: dict) -> str:
    """
    Resolves the actual MySQL schema to connect to for a customer row.
    Prefers a `schema_name` column; falls back to `customer` if the
    `projects` table doesn't have a separate schema_name column.
    """
    return customer_row.get("schema_name") or customer_row.get("customer")

def fetch_schema_models(schema_name: str) -> list:
    """
    Lists depanel-able models in a customer's schema by reading
    INFORMATION_SCHEMA.TABLES for tables ending in '_depanel'.
    Returns [{"model_name": "mainboard", "depanel_table": "mainboard_depanel"}, ...]
    """
    query = _get_query("schema_models")
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(query, (schema_name, "%_depanel"))
            rows = cur.fetchall()
        models = []
        for r in rows:
            table_name = r["TABLE_NAME"]
            model_name = table_name[: -len("_depanel")] if table_name.endswith("_depanel") else table_name
            models.append({"model_name": model_name, "depanel_table": table_name})
        return models
    finally:
        conn.close()

def get_panel_coding(customer_code: str, model_code: str) -> dict:
    """
    Looks up piece-per-panel, depanel mode, and the owning Schema/Table from
    smt.panel_coding by the (Customer Code, Model Code) pair embedded in the
    scanned barcode (e.g. 'EN' + 'E' in K1ENE62090001). The Schema/Table
    columns are what let us verify the scanned panel actually belongs to the
    product/model the operator selected in Test Details (see
    validate_panel_matches_selection).
    """
    query = _get_query("panel_coding")
    conn = get_db_connection("smt")
    try:
        with conn.cursor() as cur:
            cur.execute(query, (customer_code, model_code))
            row = cur.fetchone()
        if not row:
            raise ValueError(
                f"No smt.panel_coding entry for Customer Code '{customer_code}' / Model Code '{model_code}'."
            )
        piece_per_panel = row.get("Piece Per Panel")
        depanel_mode = row.get("Depanel")
        if piece_per_panel is None or depanel_mode is None:
            raise ValueError(
                f"smt.panel_coding row for '{customer_code}/{model_code}' is missing "
                f"'Piece Per Panel' and/or 'Depanel' columns: {row}"
            )
        return {
            "piece_per_panel": int(piece_per_panel),
            "depanel_mode": str(depanel_mode),
            "print_copies": int(row.get("Print Copy") or 1),
            "label_type": str(row.get("label_type") or "").strip().lower(),
            "schema": row.get("Schema"),
            "table": row.get("Table"),
        }
    finally:
        conn.close()

def validate_panel_matches_selection(coding: dict, product_schema: str, depanel_table: str,
                                      panel_serial: str) -> None:
    """
    Counter check: the Customer Code / Model Code embedded in the scanned
    barcode (already resolved to `coding` via panel_coding) must point to
    the same Schema/Table as what the operator picked in Test Details.
    This catches an operator scanning a panel that belongs to a different
    product/model than what's currently selected on screen.
    """
    skip_name = "_depanel"
    expected_schema = (coding.get("schema") or "").strip()
    expected_table = (coding.get("table") or "").strip()
    if not expected_schema or not expected_table:
        raise ValueError(
            "smt.panel_coding is missing 'Schema'/'Table' for this barcode's "
            "Customer Code / Model Code -- cannot verify it matches the selected product/model."
        )

    def normalize_table_name(table: str) -> str:
        table = (table or "").strip()
        if table.endswith("_panel"):
            return table[: -len("_panel")].lower()
        if table.endswith("_depanel"):
            return table[: -len("_depanel")].lower()
        return table.lower()

    actual_schema = (product_schema or "").strip()
    actual_table = (depanel_table or "").strip()
    if expected_schema.lower() != actual_schema.lower() or \
       normalize_table_name(expected_table) != normalize_table_name(actual_table):
        raise ValueError(
            f"Panel '{panel_serial}' belongs to '{expected_schema}.{expected_table}', "
            f"but Test Details has '{actual_schema}.{actual_table}' selected. "
            "Please check the panel, or your Product/Model selection in Test Details."
        )

# ─────────────────────────────────────────────
# DEPANEL STATION — serial generation
#
#   Panel barcode (already printed/scanned):  K1 ENE 6 209 0001
#   Piece serial format:  K M XX Y DDD PPPP
#     K    - as is
#     M    - depanel mode: 0 Manual, 1 V-Cut, 2 Guillotine, 3 Router
#     XX   - piece index WITHIN THE PANEL, 01..piece_per_panel (max 99)
#     Y    - year digit   \
#     DDD  - julian day     > copied straight from the scanned panel barcode
#     PPPP - panel incr   /
#
#   Example: panel K1ENE62090001, Manual mode, piece 1 -> K00162090001
#
#   The `series_num` stored in the DB (depanel table + panel table) is a
#   SEPARATE, continuously-incrementing counter -- it does NOT reset to 1
#   every panel like the barcode's XX field does. Each new panel's pieces
#   pick up where the last recorded series_num left off (see
#   get_last_series_num / generate_piece_serials' start_series_num).
# ─────────────────────────────────────────────

manual_depanel = (
    "Manual",
    "Manual Depanel",
    "Manual Depaneling",
    "Manual Depanelling",
)
DEPANEL_MODES = {
    **{mode: "0" for mode in manual_depanel},
    "V-Cut": "1",
    "Guilotine": "2",
    "Router": "3",
}

DEPANEL_MODE_NAMES = {v: k for k, v in DEPANEL_MODES.items()}
_NORMALIZED_DEPANEL_MODES = {
    "".join(char for char in mode.casefold() if char.isalnum()): digit
    for mode, digit in DEPANEL_MODES.items()
}

def parse_panel_serial(serial: str) -> dict:
    serial = (serial or "").strip().upper()
    prefix = _cfg.get("PREFIX", "include_values", fallback=None)
    if len(serial) != BARCODE_LEN or not serial.startswith("K") or serial[1:2] not in prefix:
        raise ValueError(f"'{serial}' is not a valid panel barcode.")
    return {
        "depanel_digit": serial[1:2],
        "customer_code": serial[2:4],
        "model_code": serial[4:5],
        "year_digit": serial[5:6],
        "jday": serial[6:9],
        "incr": serial[9:13],
    }

def generate_piece_serials(panel_serial: str, depanel_mode, piece_per_panel: int,
                            start_series_num: int = 0) -> list:
    """
    Returns [{"serial_num": "K00162090001", "series_num": 1}, ...] with one
    entry per piece on the panel (1..piece_per_panel).

    `depanel_mode` may be a mode name ("Manual", "V-Cut", ...) or the raw
    digit ("0".."3").

    `start_series_num` is the last series_num already recorded in the DB
    (get_last_series_num). The barcode's XX field always counts 1..
    piece_per_panel for THIS panel, but the returned `series_num` continues
    on from start_series_num so it never resets across panels.
    """

    if not (1 <= piece_per_panel <= 99):
        raise ValueError("piece_per_panel must be between 1 and 99 (the XX field is 2 digits).")

    parsed = parse_panel_serial(panel_serial)
    mode_key = "".join(
        char for char in str(depanel_mode).casefold() if char.isalnum()
    )
    mode_digit = _NORMALIZED_DEPANEL_MODES.get(
        mode_key, str(depanel_mode).strip()
    )
    if mode_digit not in {"0", "1", "2", "3"}:
        raise ValueError(f"Unknown depanel mode: {depanel_mode}")

    tail = f"{parsed['year_digit']}{parsed['jday']}{parsed['incr']}"
    return [
        {
            "serial_num": f"K{mode_digit}{i:02d}{tail}",
            "series_num": start_series_num + i,
        }
        for i in range(1, piece_per_panel + 1)
    ]

def _get_max_series_num(product_schema: str, table: str, query_name: str) -> int:
    """Shared MAX(series_num) lookup; callers decide which table/query to use."""
    query = _get_query(query_name).format(table=table)
    conn = get_db_connection(product_schema)
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            row = cur.fetchone()
        max_num = row.get("max_series_num") if row else None
        return int(max_num) if max_num is not None else 0
    finally:
        conn.close()

def get_last_series_num(product_schema: str, depanel_table: str) -> int:
    """
    Returns the highest series_num already recorded in this model's
    *_depanel table (one row per PIECE), so newly generated pieces continue
    the count instead of restarting at 1 on every panel scan. Returns 0 if
    the table is empty.
    """
    return _get_max_series_num(product_schema, depanel_table, "last_series_num")

def get_last_panel_series_num(product_schema: str, panel_table: str) -> int:
    """
    Returns the highest series_num already recorded in this model's
    *_panel table (one row per PANEL scanned). This is an INDEPENDENT
    counter from get_last_series_num/_depanel -- panel numbering must never
    be derived from piece series_num.
    """
    return _get_max_series_num(product_schema, panel_table, "last_panel_series_num")

def derive_panel_table(depanel_table: str) -> str:
    """mainboard_depanel -> mainboard_panel"""
    if depanel_table.endswith("_depanel"):
        return depanel_table[: -len("_depanel")] + "_panel"
    return f"{depanel_table}_panel"

def panel_already_processed(product: str, model_cfg: dict, panel_serial: str) -> bool:
    """Guards against the same panel being scanned/processed twice."""
    query = _get_query("panel_already_processed").format(table=model_cfg["depanel_table"])
    conn = get_db_connection(product)
    try:
        with conn.cursor() as cur:
            cur.execute(query, (panel_serial,))
            return cur.fetchone() is not None
    finally:
        conn.close()

def panel_is_endorsed(panel_serial: str) -> bool:
    """Returns whether the scanned panel serial exists in smt.smt_endorsement."""
    query = _get_query("panel_endorsement_lookup")
    conn = get_db_connection("smt")
    try:
        with conn.cursor() as cur:
            cur.execute(query, (panel_serial,))
            return cur.fetchone() is not None
    finally:
        conn.close()

def get_panel_po_num(product_schema: str, panel_table: str, panel_serial: str) -> str:
    """Return a panel's PO without its leading SO prefix."""
    query = _get_query("panel_po_num").format(table=panel_table)
    conn = get_db_connection(product_schema)
    try:
        with conn.cursor() as cur:
            cur.execute(query, (panel_serial,))
            row = cur.fetchone()
    finally:
        conn.close()

    if not row or not row.get("po_num"):
        raise ValueError(
            f"No PO number found for panel '{panel_serial}' in '{product_schema}.{panel_table}'."
        )

    po_num = str(row["po_num"]).strip()
    if po_num[:2].upper() in {"SO", "S0"}:
        po_num = po_num[2:].strip()
    if not po_num:
        raise ValueError(f"PO number for panel '{panel_serial}' is empty after removing the SO prefix.")
    return po_num

def insert_depanel_records(product: str, model_cfg: dict, panel_serial: str, pieces: list,
                            po_num: str, operator_en: str, shift: str) -> None:
    query = _get_query("insert_depanel_record").format(table=model_cfg["depanel_table"])
    conn = get_db_connection(product)
    try:
        with conn.cursor() as cur:
            now = datetime.now()
            cur.executemany(
                query,
                [
                    (p["serial_num"], po_num, operator_en, shift, now, panel_serial, p["series_num"])
                    for p in pieces
                ],
            )
    finally:
        conn.close()


def lookup_panel_serial_in_db(product_schema: str, depanel_table: str, panel_serial: str) -> list:
    """
    Returns the stored piece serials for this panel_sn from the selected
    depanel table. Used by the reprint dialog to confirm the panel_sn already
    exists in the database before reprinting it.
    """
    query = _get_query("lookup_panel_record").format(table=depanel_table)
    conn = get_db_connection(product_schema)
    try:
        with conn.cursor() as cur:
            cur.execute(query, (panel_serial,))
            rows = cur.fetchall()
    finally:
        conn.close()

    if not rows:
        raise ValueError(
            f"Panel '{panel_serial}' is not recorded in '{product_schema}.{depanel_table}'."
        )
    return [row["serial_num"] for row in rows]

def process_panel_scan(product_schema: str, depanel_table: str, panel_serial: str,
                        operator_en: str, shift: str,
                        printer_name: str = None) -> dict:
    parsed = parse_panel_serial(panel_serial)
    coding = get_panel_coding(parsed["customer_code"], parsed["model_code"])

    # Counter check: does the Customer Code/Model Code actually embedded in
    # this barcode belong to the Schema/Table the operator picked in Test
    # Details? Reject the scan up front if not.
    validate_panel_matches_selection(coding, product_schema, depanel_table, panel_serial)

    if not panel_is_endorsed(panel_serial):
        raise ValueError(
            f"Panel '{panel_serial}' is not endorsed in smt.smt_endorsement. "
            "Labels were not printed and no depanel record was saved."
        )

    model_cfg = {"depanel_table": depanel_table}
    if panel_already_processed(product_schema, model_cfg, panel_serial):
        raise ValueError(f"Panel '{panel_serial}' has already been depanelled.")

    panel_table = derive_panel_table(depanel_table)
    po_num = get_panel_po_num(product_schema, panel_table, panel_serial)

    # _depanel piece numbering: continue from wherever the last PIECE
    # series_num left off, instead of restarting at 1 every panel scan.
    last_series_num = get_last_series_num(product_schema, depanel_table)

    # Overwrite whatever digit was scanned in the barcode -- the real mode
    # always comes from panel_coding.Depanel for this (customer, model) pair.
    pieces = generate_piece_serials(
        panel_serial, coding["depanel_mode"], coding["piece_per_panel"],
        start_series_num=last_series_num,
    )

    printer_name = printer_name or get_configured_printer_name()
    print_copies = coding.get("print_copies", 1) or 1
    label_type = coding.get("label_type", "")

    print_barcodes(
        [p["serial_num"] for p in pieces],
        printer_name=printer_name,
        copies=print_copies,
        label_type=label_type,
    )

    insert_depanel_records(product_schema, model_cfg, panel_serial, pieces, po_num, operator_en, shift)

    # _panel numbering: an INDEPENDENT counter, one increment per PANEL
    # scanned -- deliberately NOT based on the _depanel piece series_num.
    #
    # Panel serial recording has been disabled for the depanel station; the
    # scanned panel barcode is not inserted into the schema-specific *_panel
    # table from this workflow.
    # last_panel_series_num = get_last_panel_series_num(product_schema, panel_table)
    # insert_panel_sn_records(
    #     product_schema, panel_table, panel_serial,
    #     po_num, operator_en, shift,
    #     series_num=last_panel_series_num + 1,
    # )

    return {
        "pieces": pieces,
        "printer_name": printer_name,
        "print_copies": print_copies,
        "label_type": label_type,
        "po_num": po_num,
    }