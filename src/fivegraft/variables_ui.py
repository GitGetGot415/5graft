"""Project-wide variable and broadcast definitions."""

from PySide6.QtWidgets import (QGroupBox, QHBoxLayout, QInputDialog, QLabel,
                               QListWidget, QMessageBox, QPushButton, QVBoxLayout, QWidget)


class VariablesPanel(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Names are shared by every sprite in this project."))
        self.lists = {}
        for kind, title in (("variables", "Variables"), ("broadcasts", "Broadcasts")):
            group = QGroupBox(title)
            group_layout = QVBoxLayout(group)
            names = QListWidget()
            names.setAccessibleName(title)
            group_layout.addWidget(names)
            button_row = QHBoxLayout()
            button = QPushButton("New " + kind[:-1])
            button.setAccessibleName("Create " + kind[:-1])
            button.clicked.connect(lambda checked=False, category=kind: self.prompt_name(category))
            button_row.addWidget(button)
            button_row.addStretch()
            group_layout.addLayout(button_row)
            layout.addWidget(group)
            self.lists[kind] = names
        self.refresh()

    def refresh(self):
        for kind, widget in self.lists.items():
            names = getattr(self.window.project, kind)
            if [widget.item(i).text() for i in range(widget.count())] != names:
                widget.clear()
                widget.addItems(names)

    def prompt_name(self, kind):
        label = "variable" if kind == "variables" else "broadcast"
        name, accepted = QInputDialog.getText(self, "New " + label, label.capitalize() + " name:")
        if accepted:
            try:
                self.add_name(kind, name)
            except ValueError as error:
                QMessageBox.warning(self, "Name could not be created", str(error))

    def add_name(self, kind, name):
        if kind not in self.lists:
            raise ValueError("Unknown name category")
        if not isinstance(name, str):
            raise ValueError("Name must be text")
        name = name.strip()
        names = getattr(self.window.project, kind)
        if not name or len(name) > 255 or name in names or len(names) >= 256:
            raise ValueError("Name must be unique and contain 1–255 characters")
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        names.append(name)
        try:
            self.window.project.validate()
        except ValueError:
            names.pop()
            raise
        self.window._sprite_edited()
        self.refresh()
        self.window.code_panel.sync()
