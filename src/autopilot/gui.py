"""Desktop controls for the AUTopilot local worker."""
from datetime import timedelta
import json
from pathlib import Path
import sys
import uuid

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSpinBox, QStyle, QSystemTrayIcon, QTabWidget, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from .adapters import validate_mapping
from .browser import PORTAL_LOGIN, trusted_url
from .notifications import enqueue
from .schedule import Course, DAY_NAMES, Override, clock_time, parse_date
from .storage import PLATFORMS, Secrets, Store, suggestions
from .transfer import export_mappings, import_mappings
from .worker import EVENTS, TERMINAL, now_tehran
from .workflow import validate

PORTAL_TEMPLATE = {
    "schedule_url": "", "ready": {"selector": ""}, "navigation": [],
    "layout": "behestan", "report_popup": {"selector": ""},
}
MAPPING_TEMPLATE = {
    "platform": PLATFORMS[0], "course_url": "", "ready": {"selector": ""},
    "workflow": {"steps": [], "connected": {"selector": ""}, "classroom_hosts": []},
}


def line(value="", *, secret=False):
    edit = QLineEdit(value)
    if secret:
        edit.setEchoMode(QLineEdit.EchoMode.Password)
    return edit


def heading(text):
    label = QLabel(text)
    font = label.font()
    font.setPointSize(font.pointSize() + 5)
    font.setBold(True)
    label.setFont(font)
    return label


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.setAlternatingRowColors(True)
    widget.verticalHeader().hide()
    widget.horizontalHeader().setStretchLastSection(True)
    return widget


def populate(widget, rows):
    row_index = widget.currentRow()
    widget.setRowCount(len(rows))
    for i, values in enumerate(rows):
        for j, value in enumerate(values):
            widget.setItem(i, j, QTableWidgetItem(str(value or "")))
    if 0 <= row_index < len(rows):
        widget.selectRow(row_index)


class Window(QMainWindow):
    def __init__(self, store, secrets):
        super().__init__()
        self.store, self.secrets = store, secrets
        self.process = None
        self.registration_pending = False
        self.course_rows = []
        self.history_rows = []
        self.setWindowTitle("AUTopilot")
        self.resize(980, 670)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.dashboard()
        self.schedule()
        self.configuration()
        self.history_page()
        self.settings()
        self.tray = QSystemTrayIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon), self)
        self.tray.setToolTip("AUTopilot")
        menu = QMenu(self)
        menu.addAction("Open AUTopilot", self.showNormal)
        self.tray_automation = menu.addAction("Automatic joining")
        self.tray_automation.setCheckable(True)
        self.tray_automation.triggered.connect(self.set_automation)
        menu.addAction("Stop current session", self.stop_session)
        menu.addAction("Quit", QApplication.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self.showNormal() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_dashboard)
        self.timer.start(3000)
        self.refresh_views()

    def page(self, name, *, scroll=False):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(11)
        if scroll:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setWidget(page)
            self.tabs.addTab(area, name)
        else:
            self.tabs.addTab(page, name)
        return layout

    def guarded(self, callback):
        try:
            callback()
        except (ValueError, TypeError, KeyError, OSError, RuntimeError) as error:
            # Keep credential-store exceptions and raw website errors out of the interface.
            message = str(error) if isinstance(error, (ValueError, FileExistsError)) else "The local operation failed."
            QMessageBox.warning(self, "AUTopilot", message)

    def actions(self, layout, *actions):
        row = QHBoxLayout()
        for name, callback in actions:
            button = QPushButton(name)
            button.clicked.connect(lambda checked=False, f=callback: self.guarded(f))
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)

    def dashboard(self):
        page = self.page("Dashboard")
        self.next_label = heading("No upcoming class")
        self.next_info = QLabel()
        self.automation = QPushButton()
        self.automation.setCheckable(True)
        self.automation.setAccessibleName("Automatic joining")
        self.automation.clicked.connect(self.set_automation)
        page.addWidget(self.automation)
        self.current = QLabel()
        self.recent = QLabel()
        for widget in (self.next_label, self.next_info, self.current, self.recent):
            widget.setWordWrap(True)
            page.addWidget(widget)
        self.actions(page, ("Dry Run", lambda: self.command("dry-run")),
                     ("Test Run", self.test_run), ("Stop Current Session", self.stop_session))
        self.job_status = QLabel()
        self.job_status.setWordWrap(True)
        page.addWidget(self.job_status)
        page.addStretch()

    def schedule(self):
        page = self.page("Schedule")
        self.schedule_table = table(("Day", "Course", "Starts", "Ends", "Group", "LMS", "Mapping"))
        self.schedule_table.setColumnWidth(1, 250)
        page.addWidget(self.schedule_table)
        self.actions(page, ("Refresh Schedule", self.refresh_schedule),
                     ("Add Class", lambda: self.edit_course(False)),
                     ("Edit Selected", lambda: self.edit_course(True)),
                     ("Map Selected", self.edit_mapping), ("Date Override", self.override))

    def configuration(self):
        page = self.page("Configuration", scroll=True)
        page.addWidget(heading("University account"))
        credentials = QFormLayout()
        self.username = line(self.secrets.get("university_username"))
        self.password = line(secret=True)
        self.password.setPlaceholderText("Enter a new password to update the credential vault")
        credentials.addRow("Username", self.username)
        credentials.addRow("Password", self.password)
        page.addLayout(credentials)
        self.actions(page, ("Save Credentials", self.save_credentials),
                     ("Test Portal Login", lambda: self.command("login", "portal")),
                     ("Import Open Report", lambda: self.command("portal-setup")),
                     ("Finish Browser Setup", self.finish_setup))
        page.addWidget(QLabel(PORTAL_LOGIN))
        self.actions(page, ("Portal Calibration", self.edit_portal),
                     ("Open Primary LMS", lambda: self.command("login", PLATFORMS[0])),
                     ("Open Home LMS", lambda: self.command("login", PLATFORMS[1])))
        page.addWidget(heading("LMS workflows"))
        controls = QFormLayout()
        self.course_choice = QComboBox()
        controls.addRow("Course", self.course_choice)
        page.addLayout(controls)
        self.actions(page, ("Edit Mapping", lambda: self.edit_mapping(config=True)),
                     ("Record Workflow", self.record_workflow), ("Review Recording", self.review_recording),
                     ("Dry Run", lambda: self.command("dry-run", self.course_choice.currentData() or "")))
        self.actions(page, ("Discovery Setup", self.edit_discovery),
                     ("Discover Primary LMS", lambda: self.command("discover", PLATFORMS[0])),
                     ("Discover Home LMS", lambda: self.command("discover", PLATFORMS[1])),
                     ("Mapping Suggestions", self.show_suggestions))
        self.actions(page, ("Import Mappings", self.import_file), ("Export Mappings", self.export_file),
                     ("Show Local Profile", self.show_profile))
        page.addWidget(heading("Telegram"))
        telegram = QFormLayout()
        self.chat = line(self.store.get("telegram_chat"))
        self.token = line(secret=True)
        telegram.addRow("Chat ID", self.chat)
        telegram.addRow("Bot token", self.token)
        page.addLayout(telegram)
        self.actions(page, ("Save Telegram Settings", self.save_telegram), ("Send Test Notification", self.test_notification))
        page.addStretch()

    def history_page(self):
        page = self.page("History")
        self.history_table = table(("Time", "Course", "Result", "Platform", "Scheduled", "Connected", "Details"))
        page.addWidget(self.history_table)

    def settings(self):
        page = self.page("Settings", scroll=True)
        form = QFormLayout()
        self.settings_inputs = {}
        for key, caption in (
            ("startup", "Start worker at sign-in"),
            ("auto_sleep", "Allow eligible Windows wake sessions to return to sleep"),
        ):
            edit = QCheckBox()
            edit.setChecked(self.store.get(key))
            self.settings_inputs[key] = edit
            form.addRow(caption, edit)
        for key, caption, low, high in (
            ("wake_minutes", "Wake buffer in minutes", 0, 120), ("early_minutes", "Early join in minutes", 0, 60),
            ("retry_seconds", "Initial retry in seconds", 2, 180), ("late_minutes", "Late join deadline in minutes", 1, 180),
            ("poll_seconds", "Connection check in seconds", 2, 120), ("sync_hours", "Schedule refresh in hours", 0, 168),
            ("sleep_threshold", "Stay awake threshold in minutes", 0, 240),
            ("idle_minutes", "Minimum idle time in minutes", 2, 240),
        ):
            spin = QSpinBox()
            spin.setRange(low, high)
            spin.setValue(self.store.get(key))
            if key == "sync_hours":
                spin.setSpecialValueText("Manual only")
            self.settings_inputs[key] = spin
            form.addRow(caption, spin)
        page.addLayout(form)
        self.actions(page, ("Save and Register Scheduler", self.save_settings),
                     ("Power Diagnostics", lambda: self.command("diagnostics")))
        page.addWidget(heading("Telegram events"))
        self.notification_events = {}
        active = self.store.get("telegram_events")
        for state in EVENTS:
            checkbox = QCheckBox(state)
            checkbox.setChecked(state in active)
            self.notification_events[state] = checkbox
            page.addWidget(checkbox)
        page.addStretch()

    def refresh_schedule(self):
        if self.store.get("portal").get("ready"):
            self.command("refresh")
        else:
            self.command("portal-setup")
            self.job_status.setText("Open the weekly report in Chrome, then select Finish Browser Setup in Configuration.")
            self.statusBar().showMessage(self.job_status.text())

    def update_dashboard(self):
        now = now_tehran()
        slot = next((item for item in self.store.slots(now) if item.start >= now), None)
        self.next_label.setText(slot.course.name if slot else "No upcoming class")
        if slot:
            remaining = max(0, round((slot.start - now).total_seconds() / 60))
            info = f"{slot.start:%A %d %B, %H:%M} Tehran time · in {remaining} minutes"
            mapping = self.store.mappings().get(slot.course.key)
            if not mapping:
                info += " · LMS mapping required"
            elif not mapping.get("workflow"):
                info += " · Opens course for manual joining"
            self.next_info.setText(info)
        else:
            self.next_info.clear()
        enabled = self.store.get("enabled")
        self.automation.setChecked(enabled)
        self.automation.setText("Automatic joining: On" if enabled else "Automatic joining: Off")
        self.tray_automation.setChecked(enabled)
        rows = self.store.history()
        current = self.active_run()
        self.current.setText(f"Current session · {current['course']} · {current['state']}" if current else "No active session")
        recent = next((row for row in rows if row["course"] and row["state"] in TERMINAL), None)
        self.recent.setText(f"Most recent result · {recent['course']} · {recent['state']}" if recent else "No completed runs yet")
        if [dict(row) for row in rows] != [dict(row) for row in self.history_rows]:
            self.history_rows = rows
            populate(self.history_table, [
                (row["stamp"], row["course"], row["state"], row["platform"],
                 row["scheduled"], row["connected"], row["detail"]) for row in rows
            ])

    def active_run(self):
        with self.store.db() as db:
            states = tuple(TERMINAL)
            sql = "SELECT * FROM runs WHERE stopped=0 AND state NOT IN (?, ?, ?, ?) ORDER BY rowid DESC"
            for row in db.execute(sql, states):
                from datetime import datetime
                if datetime.fromisoformat(row["scheduled"]) >= now_tehran() - timedelta(hours=8):
                    return row
        return None

    def refresh_views(self):
        self.course_rows = sorted(self.store.courses(), key=lambda item: (item.weekday, clock_time(item.start), item.name))
        self.mappings = self.store.mappings()
        populate(self.schedule_table, [
            (DAY_NAMES[c.weekday], c.name, c.start, c.end, c.group,
             self.mappings.get(c.key, {}).get("platform"),
             "Join configured" if self.mappings.get(c.key, {}).get("workflow") else
             "Opens course" if c.key in self.mappings else "Needs mapping")
            for c in self.course_rows
        ])
        selection = self.course_choice.currentData()
        self.course_choice.clear()
        for item in self.course_rows:
            self.course_choice.addItem(f"{item.name} · {DAY_NAMES[item.weekday]} {item.start}", item.key)
        index = self.course_choice.findData(selection)
        if index >= 0:
            self.course_choice.setCurrentIndex(index)
        self.update_dashboard()

    def selected_key(self, config=False):
        if config:
            key = self.course_choice.currentData()
        else:
            row = self.schedule_table.currentRow()
            key = self.course_rows[row].key if 0 <= row < len(self.course_rows) else None
        if not key:
            raise ValueError("Select a course first.")
        return key

    def edit_course(self, existing):
        course = None
        if existing:
            course = next(c for c in self.course_rows if c.key == self.selected_key())
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit Class" if existing else "Add Class")
        form = QFormLayout(dialog)
        edits = {}
        for key, caption in (
            ("name", "Course"), ("start", "Start HH:MM"), ("end", "End HH:MM"), ("code", "Course code"),
            ("group", "Group"), ("instructor", "Instructor"), ("semester", "Semester"),
        ):
            edits[key] = line(getattr(course, key, "") if course else "")
            form.addRow(caption, edits[key])
        day = QComboBox()
        day.addItems(DAY_NAMES)
        day.setCurrentIndex(course.weekday if course else 0)
        form.addRow("Weekday", day)
        self.dialog_buttons(dialog, form)
        if dialog.exec():
            self.store.correct(Course(course.key if course else uuid.uuid4().hex,
                                      weekday=day.currentIndex(), **{k: w.text().strip() for k, w in edits.items()}))
            self.refresh_views()

    def override(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Date Override")
        form = QFormLayout(dialog)
        date = line(now_tehran().date().isoformat())
        course = QComboBox()
        course.addItem("All classes on this date", "")
        for item in self.course_rows:
            course.addItem(f"{item.name} · {DAY_NAMES[item.weekday]} {item.start}", item.key)
        action = QComboBox()
        action.addItems(("Cancel", "Change time", "Add one-time session", "Clear override"))
        start, end = line(), line()
        for caption, widget in (("Date", date), ("Course", course), ("Action", action), ("Start", start), ("End", end)):
            form.addRow(caption, widget)
        self.dialog_buttons(dialog, form)
        if dialog.exec():
            day, key = parse_date(date.text()).isoformat(), course.currentData()
            mode = action.currentIndex()
            if mode == 3:
                self.store.clear_override(day, key)
                return
            if mode in (1, 2):
                if not key or clock_time(start.text()) >= clock_time(end.text()):
                    raise ValueError("Select a class and provide a start and later end time.")
            self.store.set_override(Override(day, key, mode == 0, start.text(), end.text(), mode == 2))
            self.update_dashboard()

    def dialog_buttons(self, dialog, layout):
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if isinstance(layout, QFormLayout):
            layout.addRow(buttons)
        else:
            layout.addWidget(buttons)

    def edit_json(self, title, value, hint):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(690, 510)
        layout = QVBoxLayout(dialog)
        help_text = QLabel(hint)
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        editor = QTextEdit()
        editor.setAcceptRichText(False)
        editor.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        layout.addWidget(editor)
        self.dialog_buttons(dialog, layout)
        if dialog.exec():
            parsed = json.loads(editor.toPlainText())
            if not isinstance(parsed, dict):
                raise ValueError("Provide a JSON object.")
            return parsed
        return None

    def edit_portal(self):
        result = self.edit_json("Portal Calibration", self.store.get("portal") or PORTAL_TEMPLATE,
                                "Use the signed-in schedule address or reviewed navigation selectors. See the calibration guide.")
        if result is not None:
            self.store.save(portal=result)

    def edit_mapping(self, config=False, recorded=None):
        key = self.selected_key(config)
        saved = self.mappings.get(key)
        template = saved or MAPPING_TEMPLATE
        if "workflow" not in template:
            template = {**template, "workflow": MAPPING_TEMPLATE["workflow"]}
        if recorded is not None:
            template = {
                **template, "platform": recorded["platform"], "course_url": recorded["course_url"],
                "workflow": {**template["workflow"], "steps": recorded["steps"],
                             "classroom_hosts": recorded["classroom_hosts"]},
            }
        value = self.edit_json("Course Mapping", template,
                               "Use the stable course link and a verified in-class connection selector. Review each action before saving.")
        if value is not None:
            self.store.map_course(key, validate_mapping(value))
            self.refresh_views()

    def edit_discovery(self):
        result = self.edit_json("LMS Discovery", self.store.get("lms_discovery") or {
            p: {"url": "", "links": {"selector": ""}} for p in PLATFORMS
        }, "For each platform, set the signed-in course list URL and the selector for its course links.")
        if result is not None:
            self.store.save(lms_discovery=result)

    def show_suggestions(self):
        key = self.selected_key(config=True)
        course = next(c for c in self.course_rows if c.key == key)
        choices = suggestions(course, self.store.get("discovered_courses", []))
        text = "\n\n".join(f"{option['name']}\n{option['url']}" for option in choices)
        message = QMessageBox(self)
        message.setWindowTitle("Mapping Suggestions")
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setText(text or "No exact normalized name or code match.")
        message.exec()

    def record_workflow(self):
        key = self.selected_key(config=True)
        mapping = self.mappings.get(key, MAPPING_TEMPLATE)
        dialog = QDialog(self)
        dialog.setWindowTitle("Record Workflow")
        form = QFormLayout(dialog)
        name = QComboBox()
        name.addItems(PLATFORMS)
        name.setCurrentText(mapping["platform"])
        course_url = line(mapping["course_url"])
        hosts = line(", ".join(mapping.get("workflow", {}).get("classroom_hosts", [])))
        form.addRow("LMS platform", name)
        form.addRow("Stable course URL", course_url)
        form.addRow("Classroom hosts, comma separated", hosts)
        self.dialog_buttons(dialog, form)
        if dialog.exec():
            platform = name.currentText()
            url = trusted_url(course_url.text().strip(), platform)
            approved_hosts = [host.strip() for host in hosts.text().split(",") if host.strip()]
            validate({"connected": {"selector": "#placeholder"}, "classroom_hosts": approved_hosts})
            self.store.save(recording_draft={
                "course": key, "platform": platform, "course_url": url, "classroom_hosts": approved_hosts,
            })
            self.command("record", key)

    def review_recording(self):
        result = self.store.get("recorded_workflow", None)
        if result is None:
            raise ValueError("Record a classroom workflow first.")
        if result["course"] != self.selected_key(config=True):
            raise ValueError("Select the course used for the last recording.")
        self.edit_mapping(config=True, recorded=result)

    def finish_setup(self):
        (self.store.root / "finish-setup").touch()

    def show_profile(self):
        QMessageBox.information(self, "Dedicated Chrome Profile", str(self.store.root / "chrome-profile"))

    def save_credentials(self):
        self.secrets.set("university_username", self.username.text().strip())
        if self.password.text():
            self.secrets.set("university_password", self.password.text())
            self.password.clear()
        self.statusBar().showMessage("Credentials saved in the OS credential vault", 6000)

    def save_telegram(self):
        text = self.token.text().strip()
        if text:
            import re
            if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", text):
                raise ValueError("Enter a valid Telegram bot token.")
            self.secrets.set("telegram_token", text)
            self.token.clear()
        self.store.save(telegram_chat=self.chat.text().strip())

    def test_notification(self):
        self.save_telegram()
        if not self.store.get("telegram_chat") or not self.secrets.get("telegram_token"):
            raise ValueError("Enter a bot token and destination chat ID.")
        enqueue(self.store, uuid.uuid4().hex, "Test", "AUTopilot — Test notification.", test=True)
        self.command("deliver")

    def save_settings(self):
        values = {}
        for key, widget in self.settings_inputs.items():
            if isinstance(widget, QCheckBox):
                values[key] = widget.isChecked()
            else:
                values[key] = widget.value()
        if values["wake_minutes"] < values["early_minutes"]:
            raise ValueError("The wake buffer must be at least as long as the early join buffer.")
        self.store.save(**values, telegram_events=[
            event for event, widget in self.notification_events.items() if widget.isChecked()
        ])
        self.refresh_views()
        self.command("register")

    def set_automation(self, enabled):
        self.store.save(enabled=enabled)
        self.update_dashboard()
        self.registration_pending = True
        self.register_if_idle()

    def register_if_idle(self):
        if self.registration_pending and self.process is None:
            self.registration_pending = False
            self.command("register")

    def stop_session(self):
        row = self.active_run()
        if row:
            self.store.stop(row["id"])
            self.update_dashboard()

    def test_run(self):
        if QMessageBox.question(self, "Test Run", "Open the next classroom for a live three-minute test?") == QMessageBox.StandardButton.Yes:
            self.command("test-run")

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Mappings", "", "JSON files (*.json)")
        if path:
            count = import_mappings(self.store, Path(path))
            self.refresh_views()
            self.statusBar().showMessage(f"Imported {count} mappings", 6000)

    def export_file(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export Mappings", "autopilot-transfer.json", "JSON files (*.json)")
        if path:
            export_mappings(self.store, Path(path))
            self.statusBar().showMessage("Mappings and workflow definitions exported", 6000)

    def command(self, action, value=""):
        if self.process is not None:
            raise ValueError("A desktop operation is already running.")
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONIOENCODING", "utf-8")
        process.setProcessEnvironment(environment)
        prefix = ["--worker"] if getattr(sys, "frozen", False) else ["-m", "autopilot.worker"]
        process.setProgram(sys.executable)
        process.setArguments(prefix + [action] + ([value] if value else []))
        self.process = process
        process.finished.connect(lambda code, status: self.command_done(process, action, code))
        process.errorOccurred.connect(lambda error: self.process_error(process, error))
        self.job_status.setText(f"{action.replace('-', ' ').capitalize()} running…")
        self.statusBar().showMessage(self.job_status.text())
        process.start()

    def process_error(self, process, error):
        if error == QProcess.ProcessError.FailedToStart and self.process is process:
            self.process = None
            self.job_status.setText("The background worker could not start.")
            self.statusBar().showMessage(self.job_status.text())
            process.deleteLater()

    def command_done(self, process, action, code):
        self.process = None
        output = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
        output = output or ("Complete." if code == 0 else "Operation failed.")
        self.job_status.setText(output)
        self.statusBar().showMessage(output.splitlines()[0], 10000)
        self.refresh_views()
        process.deleteLater()
        if action in ("refresh", "portal-setup") and code == 0 and self.store.get("enabled"):
            self.registration_pending = True
        self.register_if_idle()
        if action == "diagnostics":
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Power Diagnostics")
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setText(output)
            dialog.exec()

    def closeEvent(self, event):
        if self.tray.isVisible():
            self.hide()
            event.ignore()
        else:
            event.accept()


def run():
    app = QApplication(sys.argv)
    app.setApplicationName("AUTopilot")
    window = Window(Store(), Secrets())
    window.show()
    return app.exec()
