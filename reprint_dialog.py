from PyQt5 import uic, QtWidgets
from PyQt5.QtWidgets import QMessageBox
import functions
from functions import resource_path

class ReprintDialog(QtWidgets.QDialog):
    def __init__(self, schema: str, depanel_table: str, parent=None):
        super().__init__(parent)
        self._schema = schema
        self._depanel_table = depanel_table
        uic.loadUi(resource_path("reprint_dialogv1.0.0.2.ui"), self)
        self.setWindowTitle("Reprint Depanel Label")
        self.reprint.clicked.connect(self._on_reprint_clicked)
        self.barcode.clicked.connect(self._on_reprint_barcode_clicked)
        self.scan_panel_sn.setFocus()

    def _on_reprint_clicked(self):
        self._reprint()

    def _on_reprint_barcode_clicked(self):
        self._reprint(label_type="barcode")

    def _reprint(self, label_type: str = None):
        serial = (self.scan_panel_sn.text() or "").strip().upper()
        if not serial:
            QMessageBox.warning(self, "Missing serial", "Please scan or type the serial first.")
            return

        try:
            functions.reprint_barcodes(
                [serial],
                printer_name=functions.get_configured_printer_name(),
                copies=1,
                label_type=label_type,
            )
        except Exception as e:
            QMessageBox.critical(self, "Reprint failed", str(e))
            return

        QMessageBox.information(
            self,
            "Reprint sent",
            f"Reprinted {'barcode' if label_type == 'barcode' else 'Data Matrix'} label for serial '{serial}'.",
        )
        self.scan_panel_sn.clear()
        self.scan_panel_sn.setFocus()