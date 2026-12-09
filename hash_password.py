"""
hash_password.py
-----------------
Small helper for the ADMIN person to generate a bcrypt hash for a new
AUTHORIZED_PERSON / ADMIN_PERSON entry in settings.ini.

Usage:
    python hash_password.py
    (you'll be prompted for a password, and the bcrypt hash will be printed
     -- copy that hash into settings.ini, NOT the plaintext password)
"""
import getpass
import bcrypt


def main():
    pw = getpass.getpass("Enter the new password (input hidden): ")
    confirm = getpass.getpass("Confirm password: ")
    if pw != confirm:
        print("Passwords do not match. Aborting.")
        return
    hashed = bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt())
    print("\nPaste this into settings.ini as the *_password value:\n")
    print(hashed.decode("utf-8"))


if __name__ == "__main__":
    main()