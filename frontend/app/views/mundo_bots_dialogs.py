from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox, QDialog,
)

from frontend.app.core.theme import theme_manager


class _FilterPopup(QDialog):
    def __init__(self, all_items: list[tuple[str, str]], selected: set[str] | None = None, parent=None):
        super().__init__(parent)
        t = theme_manager.current()
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            _FilterPopup {{ background: #1e1e2e; border: 1px solid #3a3a4a; border-radius: {t.RADIUS_MD}px; }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(2)

        self._checkboxes = {}
        for text, data in all_items:
            if data == "":
                continue
            cb = QCheckBox(text)
            cb.setChecked(data in (selected or set()))
            cb.setStyleSheet(f"""
                QCheckBox {{ color: #c0c0d0; font-size: {t.FONT_SM}px; padding: {t.SPACING_XS}px {t.SPACING_SM}px; }}
                QCheckBox:hover {{ background: rgba(79,172,254,0.15); border-radius: 4px; }}
                QCheckBox::indicator {{ width: 14px; height: 14px; }}
            """)
            self._checkboxes[data] = cb
            layout.addWidget(cb)

        btn_limpar = QPushButton("Limpar filtro")
        btn_limpar.setStyleSheet(f"""
            QPushButton {{ background: transparent; border: 1px solid #3a3a4a;
                border-radius: 4px; padding: {t.SPACING_XS}px 12px; color: #e06c75;
                font-size: {t.FONT_XS}px; margin-top: 6px; }}
            QPushButton:hover {{ background: rgba(224,108,117,0.15); }}
        """)
        btn_limpar.clicked.connect(self._limpar)
        layout.addWidget(btn_limpar)

    def _limpar(self):
        for cb in self._checkboxes.values():
            cb.setChecked(False)
        self.accept()

    def get_selected(self) -> list[str]:
        return [data for data, cb in self._checkboxes.items() if cb.isChecked()]


class _MissedJobsDialog(QDialog):
    def __init__(self, jobs, parent=None):
        super().__init__(parent)
        t = theme_manager.current()
        self.setWindowTitle("Encontrados na Fila")
        self.setMinimumSize(500, 350)
        self.setStyleSheet("""
            QDialog { background: #1e1e2e; color: #c0c0d0; }
            QLabel { color: #c0c0d0; }
        """)
        self._action = "cancel"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        title = QLabel("Envios Pendentes do Periodo")
        title.setStyleSheet(f"font-size: {t.FONT_LG}px; font-weight: 600; color: #e0e0f0;")
        layout.addWidget(title)

        total_clients = sum(len(j.get("clients", [])) for j in jobs)
        msg = QLabel(
            f"Voce ficou offline e <b>{len(jobs)} agendamento(s)</b> "
            f"(<b>{total_clients}</b> cliente(s)) nao foram executados."
        )
        msg.setWordWrap(True)
        msg.setStyleSheet(f"font-size: {t.FONT_SM}px; color: #a0a0b0;")
        layout.addWidget(msg)

        # Job list
        for i, job in enumerate(jobs):
            n_clients = len(job.get("clients", []))
            tpl = job.get("template_name", "sem template")
            sched = job.get("scheduled_for", "?")[:16]
            job_lbl = QLabel(f"  #{i+1} — {n_clients} cliente(s) — {tpl} — agendado: {sched}")
            job_lbl.setStyleSheet(f"font-size: {t.FONT_XS}px; color: #c0c0d0; padding: {t.SPACING_XS}px {t.SPACING_SM}px; border: 1px solid #3a3a4a; border-radius: 4px;")
            layout.addWidget(job_lbl)

        layout.addStretch()

        btn_layout = QHBoxLayout()
        btn_cancel = QPushButton("Cancelar Tudo")
        btn_cancel.setStyleSheet(f"""
            QPushButton {{ background: transparent; border: 1px solid #e06c75; border-radius: {t.RADIUS_SM}px;
                padding: {t.SPACING_SM}px 20px; color: #e06c75; font-size: {t.FONT_SM}px; font-weight: 600; }}
            QPushButton:hover {{ background: rgba(224,108,117,0.15); }}
        """)
        btn_cancel.clicked.connect(lambda: self._done("cancel"))
        btn_layout.addWidget(btn_cancel)

        btn_send = QPushButton("Enviar Agora")
        btn_send.setStyleSheet(f"""
            QPushButton {{ background: #4facfe; border: none; border-radius: {t.RADIUS_SM}px;
                padding: {t.SPACING_SM}px 20px; color: #fff; font-size: {t.FONT_SM}px; font-weight: 600; }}
            QPushButton:hover {{ background: #3d8bda; }}
        """)
        btn_send.clicked.connect(lambda: self._done("send"))
        btn_layout.addWidget(btn_send)

        layout.addLayout(btn_layout)

    def _done(self, action):
        self._action = action
        self.accept()

    def get_action(self):
        return self._action
