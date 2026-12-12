"""PyQt6 Settings, Analytics, History, Snippets, Scratchpad, and Engine Hub UI (voxflow-ui)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .config import (
    DEFAULT_GEMINI_MODEL,
    load_dictionary,
    load_keys,
    load_settings,
    load_snippets,
    save_dictionary,
    save_keys,
    save_settings,
    save_snippets,
)
from .history import get_analytics, get_history, learn_from_correction

PROXY_BASE = "http://127.0.0.1:18290"

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #131520;
    color: #cfd6f5;
    font-size: 13px;
}
QTabWidget::pane {
    border: 1px solid #262a3f;
    border-radius: 8px;
    background-color: #161926;
}
QTabBar::tab {
    background-color: #1a1d2c;
    color: #8b95bd;
    padding: 8px 16px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}
QTabBar::tab:selected {
    background-color: #24283d;
    color: #7aa2f7;
    font-weight: 600;
}
QGroupBox {
    border: 1px solid #262a3f;
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 12px;
    font-weight: 600;
    color: #9aa5ce;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}
QLineEdit, QPlainTextEdit, QComboBox, QDoubleSpinBox, QListWidget, QTableWidget {
    background-color: #1c2030;
    border: 1px solid #2c314a;
    border-radius: 6px;
    padding: 6px;
    color: #dbe2ff;
    selection-background-color: #364575;
}
QPushButton {
    background-color: #252b42;
    border: 1px solid #353d5c;
    border-radius: 6px;
    padding: 7px 14px;
    color: #dbe2ff;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #313958;
    border-color: #7aa2f7;
}
QPushButton#primary {
    background-color: #33539e;
    border-color: #7aa2f7;
}
QPushButton#primary:hover {
    background-color: #3d62b8;
}
QFrame#statCard {
    background-color: #1b1e2e;
    border: 1px solid #292e45;
    border-radius: 10px;
    padding: 10px;
}
QHeaderView::section {
    background-color: #1a1d2c;
    color: #9aa5ce;
    border: none;
    padding: 6px;
}
"""


class HttpWorker(QThread):
    finished = pyqtSignal(bool, str)

    def __init__(self, endpoint: str, payload: dict[str, Any], timeout: int = 120) -> None:
        super().__init__()
        self.endpoint = endpoint
        self.payload = payload
        self.timeout = timeout

    def run(self) -> None:
        try:
            req = urllib.request.Request(
                f"{PROXY_BASE}{self.endpoint}",
                data=json.dumps(self.payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.finished.emit(True, data.get("text", ""))
        except Exception as e:
            self.finished.emit(False, str(e))


class VoxFlowHub(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("VoxFlow Hub — Smart Dictation")
        self.resize(980, 680)
        self._worker: HttpWorker | None = None
        self._history_rows: list[dict[str, Any]] = []

        tabs = QTabWidget()
        tabs.addTab(self._build_overview_tab(), "Overview & Stats")
        tabs.addTab(self._build_history_tab(), "History & Recovery")
        tabs.addTab(self._build_styles_tab(), "Styles & Cleanup")
        tabs.addTab(self._build_vocab_tab(), "Dictionary & Snippets")
        tabs.addTab(self._build_scratchpad_tab(), "Scratchpad & Import")
        tabs.addTab(self._build_engines_tab(), "Engines & Mic")

        self.setCentralWidget(tabs)
        self.refresh_all()

    # ---------- Tab 1: Overview ----------
    def _build_overview_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        grid = QGridLayout()
        self.stat_labels: dict[str, QLabel] = {}
        cards = [
            ("total_words", "Total Words"),
            ("avg_wpm", "Avg WPM"),
            ("minutes_saved", "Minutes Saved"),
            ("streak_days", "Day Streak"),
            ("avg_latency_ms", "Avg Latency (ms)"),
            ("total_sessions", "Total Sessions"),
        ]
        for idx, (key, title) in enumerate(cards):
            card = QFrame()
            card.setObjectName("statCard")
            cl = QVBoxLayout(card)
            t_lbl = QLabel(title)
            t_lbl.setStyleSheet("color: #8b95bd; font-size: 12px;")
            v_lbl = QLabel("—")
            v_lbl.setStyleSheet("color: #7aa2f7; font-size: 24px; font-weight: 700;")
            cl.addWidget(t_lbl)
            cl.addWidget(v_lbl)
            self.stat_labels[key] = v_lbl
            grid.addWidget(card, idx // 3, idx % 3)
        layout.addLayout(grid)

        svc_box = QGroupBox("System Services & Shortcuts")
        sl = QVBoxLayout(svc_box)
        self.svc_status_lbl = QLabel("Checking services...")
        sl.addWidget(self.svc_status_lbl)

        shortcuts = QLabel(
            "Shortcuts:\n"
            "  • F9            — Live Transcribe (WebSocket streaming)\n"
            "  • Right Alt     — Voice Dictation Push-to-Talk (hold & release)\n"
            "  • Alt + Space   — Voice Dictation Toggle\n"
            "  • Alt + Shift+C — Command Mode (speak edit instruction on selected text)\n"
            "  • Shift + F9    — Retry last saved recording"
        )
        shortcuts.setStyleSheet("font-family: monospace; color: #a9b1d6; padding: 6px;")
        sl.addWidget(shortcuts)

        btn_row = QHBoxLayout()
        ref_btn = QPushButton("Refresh Status & Stats")
        ref_btn.clicked.connect(self.refresh_all)
        rst_btn = QPushButton("Restart Background Services")
        rst_btn.clicked.connect(self._restart_services)
        btn_row.addWidget(ref_btn)
        btn_row.addWidget(rst_btn)
        btn_row.addStretch()
        sl.addLayout(btn_row)
        layout.addWidget(svc_box)
        layout.addStretch()
        return w

    # ---------- Tab 2: History & Recovery ----------
    def _build_history_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        top = QHBoxLayout()
        self.hist_search = QLineEdit()
        self.hist_search.setPlaceholderText("Search history (text or app)...")
        self.hist_search.textChanged.connect(self._load_history_table)
        top.addWidget(self.hist_search)
        ref_btn = QPushButton("Refresh")
        ref_btn.clicked.connect(self._load_history_table)
        top.addWidget(ref_btn)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.hist_table = QTableWidget(0, 5)
        self.hist_table.setHorizontalHeaderLabels(["Time", "Mode", "App / Style", "Latency", "Text"])
        self.hist_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.hist_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.hist_table.itemSelectionChanged.connect(self._on_history_selected)
        splitter.addWidget(self.hist_table)

        detail = QWidget()
        dl = QVBoxLayout(detail)
        self.raw_view = QPlainTextEdit()
        self.raw_view.setReadOnly(True)
        self.raw_view.setPlaceholderText("Raw/original text before cleanup or snippet expansion...")
        self.raw_view.setMaximumHeight(90)
        self.final_edit = QPlainTextEdit()
        self.final_edit.setPlaceholderText("Final pasted text (edit a word here and click 'Learn Correction')...")
        self.final_edit.setMaximumHeight(110)

        dl.addWidget(QLabel("Raw / Original Text (Recovery):"))
        dl.addWidget(self.raw_view)
        dl.addWidget(QLabel("Final Text (Editable to teach Dictionary):"))
        dl.addWidget(self.final_edit)

        d_btns = QHBoxLayout()
        cp_final = QPushButton("Copy Final")
        cp_final.clicked.connect(lambda: QApplication.clipboard().setText(self.final_edit.toPlainText()))
        cp_raw = QPushButton("Copy Raw")
        cp_raw.clicked.connect(lambda: QApplication.clipboard().setText(self.raw_view.toPlainText()))
        learn_btn = QPushButton("Learn Correction to Dictionary")
        learn_btn.setObjectName("primary")
        learn_btn.clicked.connect(self._learn_selected_correction)
        d_btns.addWidget(cp_final)
        d_btns.addWidget(cp_raw)
        d_btns.addWidget(learn_btn)
        d_btns.addStretch()
        dl.addLayout(d_btns)

        splitter.addWidget(detail)
        layout.addWidget(splitter)
        return w

    # ---------- Tab 3: Styles & Cleanup ----------
    def _build_styles_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        gen_box = QGroupBox("Dictation Behavior")
        fl = QFormLayout(gen_box)

        self.cleanup_combo = QComboBox()
        self.cleanup_combo.addItems(["none", "light", "medium"])
        self.thinking_combo = QComboBox()
        self.thinking_combo.addItems(["minimal", "low"])
        self.default_style_combo = QComboBox()
        self.default_style_combo.addItems(["formal", "casual", "very_casual", "code"])
        self.gain_batch_spin = QDoubleSpinBox()
        self.gain_batch_spin.setRange(0.5, 5.0)
        self.gain_batch_spin.setSingleStep(0.1)
        self.gain_live_spin = QDoubleSpinBox()
        self.gain_live_spin.setRange(0.5, 5.0)
        self.gain_live_spin.setSingleStep(0.1)

        self.ide_cb = QCheckBox("Extract visible filenames from active IDE title")
        self.snippets_cb = QCheckBox("Expand voice snippet triggers automatically")
        self.duck_cb = QCheckBox("Pause playing media (MPRIS) during Live Transcribe")

        fl.addRow("Auto Cleanup Level:", self.cleanup_combo)
        fl.addRow("Gemini Thinking Level:", self.thinking_combo)
        fl.addRow("Default Flow Style:", self.default_style_combo)
        fl.addRow("Batch Mic Gain:", self.gain_batch_spin)
        fl.addRow("Live Mic Gain:", self.gain_live_spin)
        fl.addRow("", self.ide_cb)
        fl.addRow("", self.snippets_cb)
        fl.addRow("", self.duck_cb)
        layout.addWidget(gen_box)

        app_box = QGroupBox("Per-App Flow Styles (e.g. whatsapp -> very_casual, antigravity -> code)")
        al = QVBoxLayout(app_box)
        self.app_styles_table = QTableWidget(0, 2)
        self.app_styles_table.setHorizontalHeaderLabels(["Window Class / Title Match", "Style"])
        self.app_styles_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        al.addWidget(self.app_styles_table)

        add_row = QHBoxLayout()
        self.new_app_input = QLineEdit()
        self.new_app_input.setPlaceholderText("App class/name (e.g. slack, gmail, obsidian)")
        self.new_app_style = QComboBox()
        self.new_app_style.addItems(["formal", "casual", "very_casual", "code"])
        add_btn = QPushButton("Add / Update Rule")
        add_btn.clicked.connect(self._add_app_style)
        del_btn = QPushButton("Remove Selected")
        del_btn.clicked.connect(self._remove_app_style)
        add_row.addWidget(self.new_app_input)
        add_row.addWidget(self.new_app_style)
        add_row.addWidget(add_btn)
        add_row.addWidget(del_btn)
        al.addLayout(add_row)
        layout.addWidget(app_box)

        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("primary")
        save_btn.clicked.connect(self._save_styles_settings)
        layout.addWidget(save_btn, alignment=Qt.AlignmentFlag.AlignRight)
        return w

    # ---------- Tab 4: Dictionary & Snippets ----------
    def _build_vocab_tab(self) -> QWidget:
        w = QWidget()
        layout = QHBoxLayout(w)

        dict_box = QGroupBox("Personal Dictionary (one term per line)")
        dl = QVBoxLayout(dict_box)
        self.dict_edit = QPlainTextEdit()
        self.dict_edit.setPlaceholderText("Add specific names or technical terms...")
        dl.addWidget(self.dict_edit)
        d_save = QPushButton("Save Dictionary")
        d_save.setObjectName("primary")
        d_save.clicked.connect(self._save_dict)
        dl.addWidget(d_save)
        layout.addWidget(dict_box)

        snip_box = QGroupBox("Voice Snippets (spoken trigger -> expansion)")
        sl = QVBoxLayout(snip_box)
        self.snip_list = QListWidget()
        self.snip_list.currentTextChanged.connect(self._on_snippet_selected)
        sl.addWidget(self.snip_list)
        self.snip_trigger = QLineEdit()
        self.snip_trigger.setPlaceholderText("Trigger phrase (e.g. my email signature)")
        self.snip_expansion = QPlainTextEdit()
        self.snip_expansion.setPlaceholderText("Full text expansion...")
        self.snip_expansion.setMaximumHeight(120)
        sl.addWidget(self.snip_trigger)
        sl.addWidget(self.snip_expansion)
        s_btns = QHBoxLayout()
        s_add = QPushButton("Save Snippet")
        s_add.setObjectName("primary")
        s_add.clicked.connect(self._save_snippet)
        s_del = QPushButton("Delete Selected")
        s_del.clicked.connect(self._delete_snippet)
        s_btns.addWidget(s_add)
        s_btns.addWidget(s_del)
        sl.addLayout(s_btns)
        layout.addWidget(snip_box)
        return w

    # ---------- Tab 5: Scratchpad & Import ----------
    def _build_scratchpad_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        imp_row = QHBoxLayout()
        imp_btn = QPushButton("Import Audio / Video File to Transcribe...")
        imp_btn.setObjectName("primary")
        imp_btn.clicked.connect(self._import_audio_file)
        self.imp_status = QLabel("")
        imp_row.addWidget(imp_btn)
        imp_row.addWidget(self.imp_status)
        imp_row.addStretch()
        layout.addLayout(imp_row)

        self.scratch_edit = QPlainTextEdit()
        self.scratch_edit.setPlaceholderText("Scratchpad: write, paste, or import audio here, then transform or copy...")
        layout.addWidget(self.scratch_edit)

        tr_row = QHBoxLayout()
        self.transform_preset = QComboBox()
        self.transform_preset.addItems(["polish", "formal", "summarize", "prompt_engineer"])
        self.transform_custom = QLineEdit()
        self.transform_custom.setPlaceholderText("Optional custom transform instruction...")
        run_tr = QPushButton("Run Transform")
        run_tr.setObjectName("primary")
        run_tr.clicked.connect(self._run_transform)
        cp_btn = QPushButton("Copy Text")
        cp_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.scratch_edit.toPlainText()))
        tr_row.addWidget(QLabel("Transform:"))
        tr_row.addWidget(self.transform_preset)
        tr_row.addWidget(self.transform_custom)
        tr_row.addWidget(run_tr)
        tr_row.addWidget(cp_btn)
        layout.addLayout(tr_row)
        return w

    # ---------- Tab 6: Engines & Mic ----------
    def _build_engines_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        eng_box = QGroupBox("AI Engines & Credentials")
        fl = QFormLayout(eng_box)
        self.engine_combo = QComboBox()
        self.engine_combo.addItems(["gemini", "groq"])
        self.gem_model_combo = QComboBox()
        self.gem_model_combo.setEditable(True)
        self.gem_model_combo.addItems(["gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-3.8-flash"])
        self.gem_key_status = QLabel("—")
        self.new_gem_key = QLineEdit()
        self.new_gem_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_gem_key.setPlaceholderText("Paste new Gemini API key to replace (leave empty to keep current)")
        self.new_groq_key = QLineEdit()
        self.new_groq_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_groq_key.setPlaceholderText("Paste new Groq key to add to failover pool")

        fl.addRow("Primary Engine:", self.engine_combo)
        fl.addRow("Gemini Model:", self.gem_model_combo)
        fl.addRow("Stored Keys:", self.gem_key_status)
        fl.addRow("Update Gemini Key:", self.new_gem_key)
        fl.addRow("Add Groq Key:", self.new_groq_key)

        save_eng = QPushButton("Save Engine Config")
        save_eng.setObjectName("primary")
        save_eng.clicked.connect(self._save_engine_cfg)
        fl.addRow("", save_eng)
        layout.addWidget(eng_box)

        mic_box = QGroupBox("PipeWire Microphone Input")
        ml = QHBoxLayout(mic_box)
        self.mic_combo = QComboBox()
        ref_mic = QPushButton("Reload Mics")
        ref_mic.clicked.connect(self._load_mics)
        set_mic = QPushButton("Set Default Mic")
        set_mic.clicked.connect(self._set_default_mic)
        ml.addWidget(self.mic_combo, stretch=1)
        ml.addWidget(ref_mic)
        ml.addWidget(set_mic)
        layout.addWidget(mic_box)
        layout.addStretch()
        return w

    # ---------- Data Load / Save ----------
    def refresh_all(self) -> None:
        stats = get_analytics()
        for k, lbl in self.stat_labels.items():
            lbl.setText(str(stats.get(k, 0)))

        svcs = ["voxtype.service", "voxtype-proxy.service", "live-transcribe.service"]
        parts = []
        for s in svcs:
            r = subprocess.run(["systemctl", "--user", "is-active", s], capture_output=True, text=True)
            st = (r.stdout or "").strip() or "unknown"
            parts.append(f"{s}: {st}")
        self.svc_status_lbl.setText("  |  ".join(parts))

        self._load_history_table()
        self._load_styles_settings()
        self._load_vocab()
        self._load_engines()
        self._load_mics()

    def _restart_services(self) -> None:
        subprocess.run(
            ["systemctl", "--user", "restart", "voxtype-proxy.service", "live-transcribe.service", "voxtype.service"],
            check=False,
        )
        self.refresh_all()

    def _load_history_table(self) -> None:
        q = self.hist_search.text() if hasattr(self, "hist_search") else ""
        self._history_rows = get_history(limit=80, query=q)
        self.hist_table.setRowCount(len(self._history_rows))
        for i, row in enumerate(self._history_rows):
            ts = time.strftime("%m-%d %H:%M", time.localtime(row["created_at"]))
            self.hist_table.setItem(i, 0, QTableWidgetItem(ts))
            self.hist_table.setItem(i, 1, QTableWidgetItem(row["mode"]))
            self.hist_table.setItem(i, 2, QTableWidgetItem(f"{row['app_class']} ({row['style']})"))
            self.hist_table.setItem(i, 3, QTableWidgetItem(f"{row['latency_ms']} ms"))
            self.hist_table.setItem(i, 4, QTableWidgetItem(row["final_text"].replace("\n", " ")[:120]))

    def _on_history_selected(self) -> None:
        sel = self.hist_table.selectedIndexes()
        if not sel:
            return
        row = self._history_rows[sel[0].row()]
        self.raw_view.setPlainText(row["raw_text"])
        self.final_edit.setPlainText(row["final_text"])

    def _learn_selected_correction(self) -> None:
        sel = self.hist_table.selectedIndexes()
        if not sel:
            return
        orig = self._history_rows[sel[0].row()]["final_text"]
        edited = self.final_edit.toPlainText()
        added = learn_from_correction(orig, edited)
        self._load_vocab()
        msg = f"Learned: {', '.join(added)}" if added else "No new words found to learn."
        QMessageBox.information(self, "Auto-Learn Dictionary", msg)

    def _load_styles_settings(self) -> None:
        s = load_settings()
        self.cleanup_combo.setCurrentText(str(s.get("cleanup_level", "light")))
        self.thinking_combo.setCurrentText(str(s.get("thinking_level", "minimal")))
        self.default_style_combo.setCurrentText(str(s.get("default_style", "formal")))
        self.gain_batch_spin.setValue(float(s.get("mic_gain_batch", 1.8)))
        self.gain_live_spin.setValue(float(s.get("mic_gain_live", 2.5)))
        self.ide_cb.setChecked(bool(s.get("ide_context_enabled", True)))
        self.snippets_cb.setChecked(bool(s.get("auto_snippets_enabled", True)))
        self.duck_cb.setChecked(bool(s.get("pause_media_in_live", True)))

        app_styles: dict[str, str] = s.get("app_styles") or {}
        self.app_styles_table.setRowCount(len(app_styles))
        for i, (app, st) in enumerate(sorted(app_styles.items())):
            self.app_styles_table.setItem(i, 0, QTableWidgetItem(app))
            self.app_styles_table.setItem(i, 1, QTableWidgetItem(st))

    def _add_app_style(self) -> None:
        app = self.new_app_input.text().strip().lower()
        st = self.new_app_style.currentText()
        if not app:
            return
        s = load_settings()
        s.setdefault("app_styles", {})[app] = st
        save_settings(s)
        self.new_app_input.clear()
        self._load_styles_settings()

    def _remove_app_style(self) -> None:
        row = self.app_styles_table.currentRow()
        if row < 0:
            return
        app = self.app_styles_table.item(row, 0).text()
        s = load_settings()
        s.get("app_styles", {}).pop(app, None)
        save_settings(s)
        self._load_styles_settings()

    def _save_styles_settings(self) -> None:
        s = load_settings()
        s["cleanup_level"] = self.cleanup_combo.currentText()
        s["thinking_level"] = self.thinking_combo.currentText()
        s["default_style"] = self.default_style_combo.currentText()
        s["mic_gain_batch"] = round(self.gain_batch_spin.value(), 2)
        s["mic_gain_live"] = round(self.gain_live_spin.value(), 2)
        s["ide_context_enabled"] = self.ide_cb.isChecked()
        s["auto_snippets_enabled"] = self.snippets_cb.isChecked()
        s["pause_media_in_live"] = self.duck_cb.isChecked()
        save_settings(s)
        QMessageBox.information(self, "Saved", "Settings saved and active immediately.")

    def _load_vocab(self) -> None:
        self.dict_edit.setPlainText("\n".join(load_dictionary(limit=500)))
        self._snippets = load_snippets()
        self.snip_list.clear()
        for trig in sorted(self._snippets.keys()):
            self.snip_list.addItem(trig)

    def _save_dict(self) -> None:
        terms = [l.strip() for l in self.dict_edit.toPlainText().splitlines() if l.strip()]
        save_dictionary(terms)
        QMessageBox.information(self, "Saved", f"Saved {len(terms)} dictionary term(s).")

    def _on_snippet_selected(self, trig: str) -> None:
        if trig in self._snippets:
            self.snip_trigger.setText(trig)
            self.snip_expansion.setPlainText(self._snippets[trig])

    def _save_snippet(self) -> None:
        trig = self.snip_trigger.text().strip()
        exp = self.snip_expansion.toPlainText()
        if not trig or not exp.strip():
            return
        self._snippets[trig] = exp
        save_snippets(self._snippets)
        self._load_vocab()

    def _delete_snippet(self) -> None:
        item = self.snip_list.currentItem()
        if not item:
            return
        self._snippets.pop(item.text(), None)
        save_snippets(self._snippets)
        self.snip_trigger.clear()
        self.snip_expansion.clear()
        self._load_vocab()

    def _import_audio_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Audio or Video File",
            str(Path.home()),
            "Media Files (*.wav *.mp3 *.ogg *.m4a *.flac *.webm *.mp4 *.mkv);;All Files (*)",
        )
        if not path:
            return
        self.imp_status.setText("Transcribing file...")
        self._worker = HttpWorker("/v1/transcribe-file", {"path": path}, timeout=180)
        self._worker.finished.connect(self._on_file_transcribed)
        self._worker.start()

    def _on_file_transcribed(self, ok: bool, result: str) -> None:
        if ok:
            self.imp_status.setText("Done!")
            self.scratch_edit.setPlainText(result)
            self._load_history_table()
        else:
            self.imp_status.setText(f"Error: {result[:80]}")

    def _run_transform(self) -> None:
        txt = self.scratch_edit.toPlainText().strip()
        if not txt:
            return
        self.imp_status.setText("Transforming...")
        self._worker = HttpWorker(
            "/v1/transform",
            {
                "text": txt,
                "preset": self.transform_preset.currentText(),
                "instruction": self.transform_custom.text().strip(),
            },
            timeout=45,
        )
        self._worker.finished.connect(self._on_file_transcribed)
        self._worker.start()

    def _load_engines(self) -> None:
        cfg = load_keys()
        self.engine_combo.setCurrentText(cfg.get("engine", "gemini"))
        self.gem_model_combo.setCurrentText(cfg.get("gemini_model", DEFAULT_GEMINI_MODEL))
        has_gem = "configured" if cfg.get("gemini_key") else "missing"
        n_groq = len(cfg.get("groq_keys") or [])
        self.gem_key_status.setText(f"Gemini key: {has_gem}  |  Groq pool: {n_groq} key(s)")

    def _save_engine_cfg(self) -> None:
        cfg = load_keys()
        cfg["engine"] = self.engine_combo.currentText()
        cfg["gemini_model"] = self.gem_model_combo.currentText().strip() or DEFAULT_GEMINI_MODEL
        if self.new_gem_key.text().strip():
            cfg["gemini_key"] = self.new_gem_key.text().strip()
            self.new_gem_key.clear()
        if self.new_groq_key.text().strip():
            cfg.setdefault("groq_keys", []).append(
                {
                    "name": f"Groq #{len(cfg.get('groq_keys', [])) + 1}",
                    "key": self.new_groq_key.text().strip(),
                    "status": "active",
                }
            )
            self.new_groq_key.clear()
        save_keys(cfg)
        self._load_engines()
        QMessageBox.information(self, "Saved", "Engine configuration updated.")

    def _load_mics(self) -> None:
        self.mic_combo.clear()
        try:
            default = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True).stdout.strip()
            sources = subprocess.run(["pactl", "list", "sources", "short"], capture_output=True, text=True).stdout
            for line in sources.splitlines():
                cols = line.split("\t")
                if len(cols) >= 2 and ".monitor" not in cols[1]:
                    self.mic_combo.addItem(cols[1])
            if default:
                idx = self.mic_combo.findText(default)
                if idx >= 0:
                    self.mic_combo.setCurrentIndex(idx)
        except Exception:
            pass

    def _set_default_mic(self) -> None:
        mic = self.mic_combo.currentText().strip()
        if not mic:
            return
        subprocess.run(["pactl", "set-default-source", mic], check=False)
        QMessageBox.information(self, "Microphone", f"Default input set to:\n{mic}")


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyleSheet(DARK_STYLESHEET)
    win = VoxFlowHub()
    win.show()
    sys.exit(app.exec())
