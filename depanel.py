# depanel.py
from PyQt5 import uic, QtWidgets, QtCore
from PyQt5.QtWidgets import QMessageBox
import sys
from datetime import datetime
import functions
from functions import resource_path, get_configured_printer_name, build_zpl_for_barcode, printer_exists, send_to_printer, get_operator_en, reprint_barcodes
from test_details import TestDetailsDialog
from reprint_dialog import ReprintDialog

class depanelling(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        uic.loadUi(resource_path("depanelv1.0.0.2.ui"), self)

        self.session = {}              # operator_en / shift / po_num, set via Test Details dialog
        self._customers_by_name = {}   # customer display name -> full row from schemadb.projects
        self._selected_schema = None
        self._selected_depanel_table = None
        self._last_print_job = None    # cache of the last successful print, for the Reprint button
        self._reprint_click_count = 0
        self._reprint_click_timer = QtCore.QTimer(self)
        self._reprint_click_timer.setSingleShot(True)
        self._reprint_click_timer.timeout.connect(self._on_reprint_single_click)
        self._test_print_click_timer = QtCore.QTimer(self)
        self._test_print_click_timer.setSingleShot(True)
        self._test_print_click_timer.timeout.connect(self._on_test_print_single_click)

        self._init_clock()
        self.scan_panel.returnPressed.connect(self._on_scan_panel)
        self.test_details.clicked.connect(self._open_test_details)
        self.exit.clicked.connect(self.close)
        self.test_print.clicked.connect(self._on_test_print_clicked)
        self.test_print.installEventFilter(self)
        self.reprint_button.clicked.connect(self._on_reprint_clicked)
        self.reprint_button.setEnabled(False)  # nothing to reprint until a panel has been processed
        self.print.setEnabled(False)
        self.commander_label.setText("fill out test details first to enable scanning")
        self.scan_panel.setEnabled(False)

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------
    def _init_clock(self):
        timer = QtCore.QTimer(self)
        timer.timeout.connect(self._update_clock)
        timer.start(1000)
        self._update_clock()

    def _update_clock(self):
        now = datetime.now()
        self.time.setText(now.strftime("%H:%M:%S"))
        self.date.setText(now.strftime("%Y-%m-%d"))
        
    # ------------------------------------------------------------------
    # Test Details dialog
    # ------------------------------------------------------------------
    def _open_test_details(self):
        dialog = TestDetailsDialog(self)
        if dialog.exec_() != QtWidgets.QDialog.Accepted or not dialog.result_data:
            return

        self.session = dialog.result_data

        # Operator check: reject right away if this operator_en isn't a
        # registered row in operators.main. Nothing below this (schema/
        # table selection, labels) gets set until this passes, which in
        # turn keeps _on_scan_panel blocked via its existing
        # "Missing selection" guard.
        operator_en = self.session.get("operator_en")
        if not get_operator_en(operator_en):
            QMessageBox.warning(
                self,
                "Unknown operator",
                f"Operator '{operator_en or ''}' is not registered in operators.main. "
                "Please check the Operator field in Test Details and try again.",
            )
            self.session = {}
            return

        # These are what _on_scan_panel actually checks — must be set here.
        self._selected_schema = self.session.get("schema_name")
        self._selected_depanel_table = self.session.get("depanel_table")

        # A new Test Details selection means whatever was last printed
        # belongs to a different product/model context now — don't let
        # Reprint fire against it.
        self._last_print_job = None
        self.reprint_button.setEnabled(False)
        self.print.setEnabled(True)
        self.reprint_button.setEnabled(True)
        self.customer_label.setText(self.session.get("customer"))
        self.model_label.setText(self.session.get("model"))
        self.operator_en_label.setText(self.session.get("operator_en", ""))
        self.shift_label.setText(self.session.get("shift", ""))
        self.po_num_label.clear()
        self.commander_label.setText("scan a panel to generate and print labels")
        self.scan_panel.setEnabled(True)
        self.scan_panel.setFocus()

    def _on_test_print_clicked(self):
        self._test_print_click_timer.start(
            QtWidgets.QApplication.instance().doubleClickInterval()
        )

    def eventFilter(self, watched, event):
        if watched is self.test_print and event.type() == QtCore.QEvent.MouseButtonDblClick:
            self._test_print_click_timer.stop()
            self.test_printing(label_type="barcode")
            return True
        return super().eventFilter(watched, event)

    def _on_test_print_single_click(self):
        self.test_printing()

    def test_printing(self, label_type: str = None):
        functions.reload_config()
        try:
            test_barcode = functions._cfg.get("TEST_PRINT", "make_barcode", fallback=None)
            if not test_barcode:
                QMessageBox.warning(self, "Missing test barcode",
                                     "No [TEST_PRINT] make_barcode configured in settings.ini.")
                return

            printer_name = get_configured_printer_name()
            if not printer_exists(printer_name):
                QMessageBox.critical(self, "Printer not found",
                                      f"'{printer_name}' isn't available. Check the printer connection/name.")
                return

            zpl = build_zpl_for_barcode(test_barcode, label_type=label_type)
            send_to_printer(zpl, printer_name)
            label_name = "barcode" if label_type == "barcode" else "Data Matrix"
            QMessageBox.information(self, "Test print sent",
                                     f"Sent {label_name} test label {test_barcode} to '{printer_name}'.")
        except Exception as e:
            QMessageBox.critical(self, "Test print failed", str(e))
            
    # ------------------------------------------------------------------
    # Scan -> generate -> print -> insert
    # ------------------------------------------------------------------
    def _on_scan_panel(self):
        panel_serial = self.scan_panel.text().strip()
        self.scan_panel.clear()
        if not panel_serial:
            return

        if not self._selected_schema or not self._selected_depanel_table:
            QMessageBox.warning(self, "Missing selection", "Please select a Product and Model first.")
            return

        if not self.session.get("operator_en"):
            QMessageBox.warning(self, "Missing details", "Please fill in Test Details (operator) first.")
            return

        try:
            result = functions.process_panel_scan(
                product_schema=self._selected_schema,
                depanel_table=self._selected_depanel_table,
                panel_serial=panel_serial,
                operator_en=self.session.get("operator_en", ""),
                shift=self.session.get("shift", ""),
            )
        except ValueError as e:
            # Validation errors: bad barcode, already-processed panel, bad panel_coding lookup
            QMessageBox.warning(self, "Cannot process panel", str(e))
            return
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to process panel:\n{e}")
            return

        pieces = result["pieces"]
        self.po_num_label.setText(result["po_num"])

        # Cache what's needed to reprint this exact panel's labels again,
        # without re-running series_num generation or DB inserts.
        self._last_print_job = {
            "panel_serial": panel_serial,
            "barcodes": [p["serial_num"] for p in pieces],
            "printer_name": result.get("printer_name"),
            "copies": result.get("print_copies", 1),
            "label_type": result.get("label_type", ""),
        }
        self.reprint_button.setEnabled(True)

        QMessageBox.information(
            self,
            "Panel processed",
            f"Panel '{panel_serial}' -> {len(pieces)} piece serial(s) generated, printed, and saved.",
        )

    def _on_reprint_single_click(self):
        self._reprint_click_count = 0
        if not self._last_print_job:
            QMessageBox.information(self, "Nothing to reprint", "No panel has been printed yet in this session.")
            return

        try:
            reprint_barcodes(
                self._last_print_job["barcodes"],
                printer_name=self._last_print_job.get("printer_name"),
                copies=self._last_print_job.get("copies", 1),
                label_type=self._last_print_job.get("label_type", ""),
            )
        except Exception as e:
            QMessageBox.critical(self, "Reprint failed", str(e))
            return

        QMessageBox.information(
            self,
            "Reprint sent",
            f"Reprinted {len(self._last_print_job['barcodes'])} label(s) for panel "
            f"'{self._last_print_job['panel_serial']}'.",
        )

    def _open_reprint_lookup_dialog(self):
        if not self._selected_schema or not self._selected_depanel_table:
            QMessageBox.warning(self, "Missing selection", "Please select a Product and Model first.")
            return

        dialog = ReprintDialog(
            schema=self._selected_schema,
            depanel_table=self._selected_depanel_table,
            parent=self,
        )
        dialog.exec_()

    def _on_reprint_clicked(self):
        self._reprint_click_count += 1
        if self._reprint_click_count == 1:
            self._reprint_click_timer.start(QtWidgets.QApplication.instance().doubleClickInterval())
            return

        self._reprint_click_count = 0
        self._reprint_click_timer.stop()
        self._open_reprint_lookup_dialog()

if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    window = depanelling()
    window.show()
    sys.exit(app.exec_())