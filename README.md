"""
depanel.py
------------------

Implements:
  - Print button: generates incrementing barcodes (K1 + model code + year
    digit + julian day + 4-digit running counter), writes a record row to
    data/main.csv (the master log) and to data/<customer>.csv (the
    per-customer log).
  - tableWidget viewer: reloaded from data/main.csv, aggregated per model.
  - Add Data flow: opens the authorized_person login window; on successful
    bcrypt-checked login the product-entry fields unlock; submitting appends
    a new model to an existing customer (or creates a new customer) and
    records its model-code-name, both persisted back to settings.ini.

Run:  python smt_auto_print.py
Needs: PyQt5, bcrypt   (pip install PyQt5 bcrypt --break-system-packages)
"""