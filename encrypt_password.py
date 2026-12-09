# encrypt_db_password.py
# """
# One-time (or as-needed) helper to store the MySQL password for
# [DB_CONFIG] safely in settings.ini.

# WHY NOT BCRYPT: bcrypt is a one-way hash -- it can verify a password but
# can never give you back the original plaintext, so it cannot be used for
# a password the app needs to *send* to MySQL to log in. This script uses
# Fernet (symmetric, reversible) encryption instead: the encrypted value
# goes in settings.ini as DB_PASSWORD_ENC, and the key that can decrypt it
# lives in a separate file (db_secret.key) next to settings.ini. Anyone who
# opens settings.ini alone still can't read the password -- they'd also
# need db_secret.key. Keep that key file out of anything you email, zip up,
# or commit to source control alongside settings.ini.

# Run once (and again any time the password changes):
#     python encrypt_db_password.py

# It will:
#   1. generate db_secret.key if it doesn't exist yet
#   2. prompt you for the MySQL password (hidden input)
#   3. write DB_PASSWORD_ENC into [DB_CONFIG] in settings.ini
#   4. remove any old plaintext/bcrypt DB_PASSWORD entry, since it's unusable

# Needs: cryptography   (pip install cryptography --break-system-packages)
# """
# import os
# import sys
# import getpass
# import configparser

# from cryptography.fernet import Fernet


# def exe_dir_path(filename: str) -> str:
#     if getattr(sys, "frozen", False):
#         return os.path.join(os.path.dirname(sys.executable), filename)
#     return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


# INI_FILE = exe_dir_path("settings.ini")
# KEY_FILE = exe_dir_path("db_secret.key")


# def get_or_create_key() -> bytes:
#     if os.path.exists(KEY_FILE):
#         with open(KEY_FILE, "rb") as f:
#             return f.read().strip()
#     key = Fernet.generate_key()
#     with open(KEY_FILE, "wb") as f:
#         f.write(key)
#     print(f"Generated new key at {KEY_FILE}")
#     print("Keep this file safe -- anyone with settings.ini AND this key file "
#           "can read the DB password, but settings.ini alone is not enough.")
#     return key


# def main():
#     cfg = configparser.ConfigParser()
#     cfg.optionxform = str
#     if not cfg.read(INI_FILE):
#         print(f"[WARNING] {INI_FILE} not found, creating a new one.")

#     key = get_or_create_key()
#     fernet = Fernet(key)

#     pw = getpass.getpass("Enter the MySQL password for [DB_CONFIG] DB_USER: ")
#     if not pw:
#         print("No password entered, aborting.")
#         return
#     token = fernet.encrypt(pw.encode("utf-8")).decode("utf-8")

#     if not cfg.has_section("DB_CONFIG"):
#         cfg.add_section("DB_CONFIG")
#     cfg.set("DB_CONFIG", "DB_PASSWORD_ENC", token)

#     # Drop any old, unusable bcrypt/plaintext password entry.
#     if cfg.has_option("DB_CONFIG", "DB_PASSWORD"):
#         cfg.remove_option("DB_CONFIG", "DB_PASSWORD")

#     with open(INI_FILE, "w", encoding="utf-8") as f:
#         cfg.write(f)

#     print(f"Saved encrypted DB password to {INI_FILE} as DB_PASSWORD_ENC.")


# if __name__ == "__main__":
#     main()

# encrypt_password.py
#
# Run this once to generate a fresh Fernet key + encrypted DB password,
# if the original key used to make DB_PASSWORD_ENC is unknown/lost.
#
#   pip install cryptography
#   python encrypt_password.py
#
# It will prompt for the real DB password, then print two lines:
#   fernet_key      -> paste under [DB_CONFIG] in settings.ini
#   DB_PASSWORD_ENC -> paste under [DB_CONFIG] in settings.ini (replacing the old value)

# ========================================
import getpass
from cryptography.fernet import Fernet

key = Fernet.generate_key()
f = Fernet(key)

password = getpass.getpass("Enter the real DB password: ")
encrypted = f.encrypt(password.encode())

print()
print("Paste these into settings.ini under [DB_CONFIG]:")
print()
print(f"fernet_key = {key.decode()}")
print(f"DB_PASSWORD_ENC = {encrypted.decode()}")

# ==========================
# quick manual regenerate, if you don't have/trust encrypt_db_password.py anymore
# from cryptography.fernet import Fernet

# key = Fernet.generate_key()
# f = Fernet(key)
# enc = f.encrypt(b"your_actual_mysql_password_here")

# print("fernet_key =", key.decode())
# print("DB_PASSWORD_ENC =", enc.decode())