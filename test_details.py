# test_details.py
from PyQt5 import uic, QtWidgets
from PyQt5.QtWidgets import QMessageBox
import functions
from functions import resource_path, get_operator_en

class TestDetailsDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        uic.loadUi(resource_path("test_details.ui"), self)
        self.setWindowTitle("Test Details")

        self.result_data = None
        self._customers_by_name = {}

        # Connect BEFORE populating, otherwise currentTextChanged never fires
        # for whichever customer ends up selected first.
        self.customer_comboBox.currentTextChanged.connect(self._on_customer_changed)
        self._populate_customers()

        self.test_submit_button.clicked.connect(self._on_ok)     # "OK"
        self.test_cancel_button.clicked.connect(self.reject)   # "CANCEL"
        self.shift_comboBox.addItems(['A','B'])
        self.shift_comboBox.currentTextChanged.connect(self._do_shift)

    # ------------------------------------------------------------------
    def _do_shift(self, text):
        print(text)

    def _populate_customers(self):
        self.customer_comboBox.clear()
        try:
            customers = functions.fetch_active_customers()
        except Exception as e:
            QMessageBox.critical(self, "Database error", f"Could not load active customers:\n{e}")
            return
        for row in customers:
            name = row.get("schemadb")
            if not name:
                continue
            self._customers_by_name[name] = row
            self.customer_comboBox.addItem(name)

    def _on_customer_changed(self, customer_name: str):
        self.model_comboBox.clear()
        row = self._customers_by_name.get(customer_name)
        if not row:
            return
        schema_name = row.get("schemadb")  # was functions.fetch_customer_schema(row)
        try:
            models = functions.fetch_schema_models(schema_name)
        except Exception as e:
            QMessageBox.critical(self, "Database error", f"Could not load models for '{customer_name}':\n{e}")
            return
        for m in models:
            self.model_comboBox.addItem(m["model_name"], m)

    # ------------------------------------------------------------------
    def _on_ok(self):
        operator_en = self.operator_en.text().strip()
        shift = self.shift_comboBox.currentText()
        customer = self.customer_comboBox.currentText()
        model = self.model_comboBox.currentText()

        # --------------------------------------------------------------
        # Required fields
        # --------------------------------------------------------------
        if not operator_en:
            QMessageBox.warning(
                self,
                "Missing details",
            "Operator is required."
            )
            return

        # --------------------------------------------------------------
        # Validate operator BEFORE accepting/closing the dialog
        # --------------------------------------------------------------
        if not get_operator_en(operator_en):
            QMessageBox.warning(
                self,
                "Unknown operator",
                f"Operator '{operator_en}' is not registered in operators.main. "
                "Please check the Operator field in Test Details and try again.",
            )

            # Do NOT call self.accept()
            # The Test Details dialog remains open.
            self.operator_en.setFocus()
            self.operator_en.selectAll()
            return

        # --------------------------------------------------------------
        # Build result data only after validation succeeds
        # --------------------------------------------------------------
        customer_row = self._customers_by_name.get(customer, {})
        model_data = self.model_comboBox.currentData()

        self.result_data = {
            "operator_en": operator_en,
            "shift": shift,
            "customer": customer,
            "schema_name": (
                customer_row.get("schemadb")
                if customer_row
                else customer
            ),
            "model": model,
            "depanel_table": (
                model_data["depanel_table"]
                if model_data
                else None
            ),
        }

        # Only close the dialog after ALL validation succeeds.
        self.accept()