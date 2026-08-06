from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QDialog,
    QFormLayout,
    QLineEdit,
    QComboBox,
    QCheckBox,
    QSpinBox,
    QDialogButtonBox,
    QFrame,
)
from frontend.app.widgets.table import StyledTable
from frontend.app.widgets.worker import run_in_thread
from frontend.app.widgets.dialogs import show_confirm, show_error, show_success
from frontend.app.api import user_api
from frontend.app.core.logger import logger
from frontend.app.core.theme import theme_manager, _hex_to_rgb


class UserEditDialog(QDialog):
    @property
    def _t(self):
        return theme_manager.current()

    def __init__(self, user_data: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Editar Usuário")
        self.setMinimumWidth(450)


        layout = QVBoxLayout(self)
        layout.setSpacing(self._t.SPACING_MD)

        # Header
        header = QFrame()
        header_layout = QHBoxLayout(header)

        avatar = QLabel(user_data.get("username", "U")[0].upper())
        avatar.setStyleSheet(
            f"font-size: {self._t.FONT_XL}px; font-weight: 800; color: {self._t.primary}; "
            f"background-color: rgba({_hex_to_rgb(self._t.primary)}, 0.15); "
            f"border-radius: 20px; padding: {self._t.SPACING_XS}px {self._t.SPACING_MD}px;"
        )
        header_layout.addWidget(avatar)

        info = QLabel(
            f'<b style="color:{self._t.text};">{user_data.get("username", "")}</b><br>'
            f'<span style="color:{self._t.text_secondary};">{user_data.get("email", "")}</span>'
        )
        info.setTextFormat(Qt.RichText)
        header_layout.addWidget(info)
        header_layout.addStretch()

        layout.addWidget(header)

        form = QFormLayout()
        form.setSpacing(self._t.SPACING_SM)
        form.setContentsMargins(0, 0, 0, 0)

        self.email_input = QLineEdit(user_data.get("email", ""))
        form.addRow("Email:", self.email_input)

        self.role_combo = QComboBox()
        self.role_combo.addItems(["user", "admin"])
        self.role_combo.setCurrentText(user_data.get("role", "user"))
        form.addRow("Função:", self.role_combo)

        self.active_check = QCheckBox()
        self.active_check.setChecked(user_data.get("is_active", True))
        form.addRow("Ativo:", self.active_check)

        self.cooldown_spin = QSpinBox()
        self.cooldown_spin.setRange(0, 720)
        self.cooldown_spin.setSuffix(" horas")
        self.cooldown_spin.setValue(user_data.get("cobranca_cooldown_hours", 48))
        self.cooldown_spin.setStyleSheet(f"QSpinBox {{ background: transparent; border: 1px solid {self._t.border}; border-radius: 5px; padding: 4px 6px; color: {self._t.text}; font-size: {self._t.FONT_SM}px; }}")
        form.addRow("Intervalo entre disparos:", self.cooldown_spin)

        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_data(self) -> dict:
        return {
            "email": self.email_input.text().strip(),
            "role": self.role_combo.currentText(),
            "is_active": self.active_check.isChecked(),
            "cobranca_cooldown_hours": self.cooldown_spin.value(),
        }


class AdminUsersView(QWidget):
    def __init__(self, token: str, user: dict):
        super().__init__()
        self.token = token
        self.user = user
        self._setup_ui()

    def _setup_ui(self):
        t = theme_manager.current()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(t.PAGE_PAD, t.PAGE_PAD, t.PAGE_PAD, t.PAGE_PAD)
        layout.setSpacing(t.SPACING_MD)

        header = QHBoxLayout()
        title = QLabel("Gerenciar Usuários")
        title.setStyleSheet(f"font-size: {t.FONT_XL}px; font-weight: 800;")
        header.addWidget(title)
        header.addStretch()

        self.btn_edit = QPushButton("Editar")
        self.btn_edit.setVisible(False)
        self.btn_edit.clicked.connect(self._edit_selected)
        header.addWidget(self.btn_edit)

        self.btn_delete = QPushButton("Excluir")
        self.btn_delete.setProperty("danger", True)
        self.btn_delete.setVisible(False)
        self.btn_delete.clicked.connect(self._delete_selected)
        header.addWidget(self.btn_delete)

        layout.addLayout(header)

        self.table = StyledTable(
            ["Usuário", "Email", "Função", "Ativo", "Intervalo", "Criado em"]
        )
        self.table.currentItemChanged.connect(self._on_selection)
        layout.addWidget(self.table)

    def _load_users(self):
        run_in_thread(
            user_api.list_users,
            self._on_users,
            lambda e: show_error(self, "Erro", str(e)),
        )

    def _on_users(self, users: list):
        self.table.clear_all()
        for u in users:
            self.table.add_row(
                [
                    u["username"],
                    u["email"],
                    "Admin" if u["role"] == "admin" else "Usuário",
                    "Sim" if u["is_active"] else "Não",
                    f'{u.get("cobranca_cooldown_hours", 48)}h',
                    (u.get("created_at") or "")[:10],
                ],
                u,
            )

    def _on_selection(self):
        has_selection = self.table.selected_data() is not None
        self.btn_edit.setVisible(has_selection)
        self.btn_delete.setVisible(has_selection)

    def _edit_selected(self):
        data = self.table.selected_data()
        if not data:
            return
        logger.info("ADMIN_USERS", "Editando usuário", username=data["username"], user_id=str(data.get("id", ""))[:8])
        dialog = UserEditDialog(data, self)
        if dialog.exec() == QDialog.Accepted:
            update_data = dialog.get_data()
            logger.info("ADMIN_USERS", "Salvando alterações de usuário", username=data["username"], update=update_data)
            run_in_thread(
                user_api.update_user,
                lambda r: (
                    logger.info("ADMIN_USERS", "Usuário atualizado com sucesso", username=r.get("username")),
                    show_success(self, "OK", "Usuário atualizado!"),
                    self._load_users(),
                ),
                lambda e: show_error(self, "Erro", str(e)),
                data["id"],
                update_data,
            )

    def _delete_selected(self):
        data = self.table.selected_data()
        if not data:
            return
        if data["id"] == self.user["id"]:
            logger.warning("ADMIN_USERS", "Tentativa de auto-exclusão")
            show_error(self, "Erro", "Você não pode excluir a si mesmo.")
            return
        logger.warning("ADMIN_USERS", "Solicitando exclusão de usuário", username=data["username"])
        confirm = show_confirm(
            self, "Confirmar", f'Excluir usuário "{data["username"]}"?'
        )
        if confirm:
            logger.info("ADMIN_USERS", "Exclusão confirmada", username=data["username"])
            run_in_thread(
                user_api.delete_user,
                lambda r: (
                    logger.info("ADMIN_USERS", "Usuário excluído com sucesso"),
                    show_success(self, "OK", "Usuário excluído!"),
                    self._load_users(),
                ),
                lambda e: show_error(self, "Erro", str(e)),
                data["id"],
            )

    def refresh(self):
        self._load_users()
