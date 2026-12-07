from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QWidget

from rhetoric.device_support import CUDADeviceInfo, DeviceModeOption
from rhetoric.inference_wizard import InferenceSetupWizard, STAGES, hardware_summary


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def _device(index: int, name: str, *, suitable: bool, torch_available: bool = True, gib: int = 8):
    return CUDADeviceInfo(
        index=index,
        name=name,
        vram_bytes=gib * 1024**3,
        torch_available=torch_available,
        suitable=suitable,
        reason="ready" if suitable else "below the Chatterbox memory floor",
    )


def test_tutorial_stages_are_dependency_ordered():
    # The approved help stage sits at the FRONT of the tour (it teaches the
    # Ctrl+hover tooltip gate before any configuration step); the
    # dependency-ordered configuration stages follow unchanged.
    keys = [stage.key for stage in STAGES]
    assert keys == ["help", "discovery", "backend", "input", "model", "voices", "timing", "review"]
    assert STAGES[0].key == "help"
    assert next(s for s in STAGES if s.key == "discovery").discovery is True
    assert all(not stage.discovery for stage in STAGES if stage.key != "discovery")
    assert keys.index("voices") < keys.index("timing") < keys.index("review")


def test_help_stage_is_first_in_full_and_main_and_absent_from_discovery(qt_app):
    """The tooltip-gate explanation leads every tour that shows it.

    Takes qt_app: the wizard builds widgets, so a QApplication must exist
    when this file runs standalone (grouped runs only passed by accident of
    file order)."""
    from PySide6.QtWidgets import QComboBox, QWidget

    main_window = QWidget()
    main_window.pytorch_device_combo = QComboBox(main_window)
    try:
        full = InferenceSetupWizard(main_window, mode="full")
        main = InferenceSetupWizard(main_window, mode="main")
        discovery = InferenceSetupWizard(main_window, mode="discovery")
        assert full._stages[0].key == "help"
        assert main._stages[0].key == "help"
        assert all(s.key != "help" for s in discovery._stages)
        text = STAGES[0].explanation
        assert "left Ctrl key" in text
        assert "nothing pops up when you simply hover" in text
        assert "every screen of the app" in text
        assert STAGES[0].target_name is None
        full.close()
        main.close()
        discovery.close()
    finally:
        main_window.deleteLater()


def test_hardware_summary_explains_usable_and_rejected_devices():
    text = hardware_summary([
        _device(0, "Legacy NVIDIA", suitable=False, gib=1),
        _device(1, "Workstation NVIDIA", suitable=True),
    ])

    assert "Legacy NVIDIA" in text
    assert "not selectable" in text
    assert "below the Chatterbox memory floor" in text
    assert "Workstation NVIDIA" in text
    assert "available" in text
    assert "CPU / system DRAM" in text


def test_discovery_wizard_offers_cpu_and_disables_unsuitable_cuda(qt_app):
    main_window = QWidget()
    main_window.pytorch_device_combo = QComboBox(main_window)
    main_window.pytorch_device_combo.addItem("CPU / system DRAM", "cpu")
    wizard = InferenceSetupWizard(
        main_window,
        devices=[_device(0, "Old NVIDIA", suitable=False, gib=1)],
        mode="discovery",
    )
    try:
        assert wizard._stages[0].key == "discovery"
        assert wizard.device_picker.findData("cpu") >= 0
        cuda_index = wizard.device_picker.findData("cuda:0")
        assert cuda_index >= 0
        assert not wizard.device_picker.model().item(cuda_index).isEnabled()
        assert not wizard.hardware_summary.isHidden()
        assert not wizard.selection_box.isHidden()
    finally:
        wizard.close()
        main_window.deleteLater()


def test_vulkan_backend_tooltip_uses_combo_item_data(qt_app, monkeypatch):
    from rhetoric import inference_wizard

    monkeypatch.setattr(
        inference_wizard,
        "available_device_modes",
        lambda: [DeviceModeOption("vulkan", "Vulkan", True, "runtime available")],
    )
    main_window = QWidget()
    main_window.pytorch_device_combo = QComboBox(main_window)
    try:
        wizard = InferenceSetupWizard(main_window, devices=[], mode="discovery")
        try:
            index = wizard.backend_picker.findData("vulkan")
            assert index >= 0
            assert "audio.cpp Vulkan path" in wizard.backend_picker.itemData(
                index, Qt.ItemDataRole.ToolTipRole
            )
            assert "runtime available" in wizard.backend_picker.itemData(
                index, Qt.ItemDataRole.ToolTipRole
            )
        finally:
            wizard.close()
    finally:
        main_window.deleteLater()


def test_unqualified_gpu_choices_are_labeled_experimental(qt_app):
    main_window = QWidget()
    main_window.pytorch_device_combo = QComboBox(main_window)
    wizard = InferenceSetupWizard(
        main_window,
        devices=[_device(0, "NVIDIA test card", suitable=True)],
        mode="discovery",
    )
    try:
        vulkan_index = wizard.backend_picker.findData("vulkan")
        assert vulkan_index >= 0
        assert "experimental" in wizard.backend_picker.itemText(vulkan_index).lower()
        cuda_index = wizard.device_picker.findData("cuda:0")
        assert cuda_index >= 0
        tooltip = wizard.device_picker.itemData(cuda_index, Qt.ItemDataRole.ToolTipRole)
        assert "experimental" in str(tooltip).lower()
    finally:
        wizard.close()
        main_window.deleteLater()


def test_discovery_wizard_exposes_default_folder_preferences(qt_app):
    main_window = QWidget()
    main_window.paths = type("Paths", (), {"input_dir": "/repo/Input", "output_dir": "/repo/Output"})()
    wizard = InferenceSetupWizard(main_window, devices=[], mode="full")
    try:
        wizard._stage_index = next(i for i, stage in enumerate(wizard._stages) if stage.key == "input")
        wizard._render_stage()
        assert not wizard.folder_box.isHidden()
        assert wizard.input_folder_edit.text() == "/repo/Input"
        assert wizard.output_folder_edit.text() == "/repo/Output"
        assert wizard.remember_input_folder.isChecked() is True
        assert wizard.remember_output_folder.isChecked() is True
    finally:
        wizard.close()
        main_window.deleteLater()


def test_shown_input_stage_keeps_both_path_editors_usable(qt_app):
    main_window = QWidget()
    wizard = InferenceSetupWizard(main_window, devices=[], mode="full")
    try:
        wizard._stage_index = next(i for i, stage in enumerate(wizard._stages) if stage.key == "input")
        wizard._render_stage()
        wizard.resize(wizard.minimumSizeHint())
        wizard.show()
        qt_app.processEvents()
        for editor in (wizard.input_folder_edit, wizard.output_folder_edit):
            row = editor.parentWidget()
            layout = row.layout()
            assert isinstance(layout, QHBoxLayout)
            assert layout.stretch(layout.indexOf(editor)) > 0
            assert editor.isVisible()
            assert editor.width() >= max(96, editor.minimumSizeHint().width())
            assert editor.height() > 0
            assert row.rect().contains(editor.geometry())
    finally:
        wizard.close()
        main_window.deleteLater()


def test_output_folder_step_applies_the_selected_default(qt_app, tmp_path):
    main_window = QWidget()
    main_window.paths = type("Paths", (), {"input_dir": "/repo/Input", "output_dir": "/repo/Output"})()
    seen = []
    wizard = InferenceSetupWizard(
        main_window, devices=[], mode="full", on_preferences=seen.append
    )
    try:
        wizard._stage_index = next(i for i, stage in enumerate(wizard._stages) if stage.key == "input")
        wizard._render_stage()
        selected = tmp_path / "chosen-renders"
        wizard.output_folder_edit.setText(str(selected))

        wizard._continue()

        assert seen == [{
            "default_input_dir": "/repo/Input",
            "default_output_dir": str(selected),
            "remember_input_folder": True,
            "remember_output_folder": True,
        }]
    finally:
        wizard.close()
        main_window.deleteLater()


def test_create_output_folder_button_creates_the_selected_directory(qt_app, tmp_path):
    main_window = QWidget()
    main_window.paths = type("Paths", (), {"input_dir": "/repo/Input", "output_dir": "/repo/Output"})()
    wizard = InferenceSetupWizard(main_window, devices=[], mode="full")
    target = tmp_path / "new" / "renders"
    try:
        wizard._stage_index = next(i for i, stage in enumerate(wizard._stages) if stage.key == "input")
        wizard._render_stage()
        wizard.output_folder_edit.setText(str(target))
        wizard.output_folder_create.click()

        assert target.is_dir()
        assert "ready" in wizard.output_folder_status.text().lower()
    finally:
        wizard.close()
        main_window.deleteLater()


def test_create_output_folder_button_reports_a_blocked_path(qt_app, tmp_path):
    main_window = QWidget()
    main_window.paths = type("Paths", (), {"input_dir": "/repo/Input", "output_dir": "/repo/Output"})()
    wizard = InferenceSetupWizard(main_window, devices=[], mode="full")
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("file", encoding="utf-8")
    try:
        wizard._stage_index = next(i for i, stage in enumerate(wizard._stages) if stage.key == "input")
        wizard._render_stage()
        wizard.output_folder_edit.setText(str(blocker / "renders"))
        wizard.output_folder_create.click()

        assert not (blocker / "renders").exists()
        assert wizard.output_folder_status.text()
    finally:
        wizard.close()
        main_window.deleteLater()


def test_continue_reports_selected_cuda_device(qt_app):
    main_window = QWidget()
    main_window.pytorch_device_combo = QComboBox(main_window)
    seen: list[tuple[str, int | None]] = []
    wizard = InferenceSetupWizard(
        main_window,
        devices=[_device(1, "Good NVIDIA", suitable=True)],
        mode="discovery",
        on_selection=lambda mode, index: seen.append((mode, index)),
    )
    try:
        wizard.device_picker.setCurrentIndex(wizard.device_picker.findData("cuda:1"))
        wizard._continue()
        assert seen == [("cuda", 1)]
        assert wizard._finished_once is True
    finally:
        wizard.close()
        main_window.deleteLater()


def _visible_tooltip_windows(qt_app) -> list:
    """Top-level ToolTip windows the window manager is actually showing."""
    from PySide6.QtCore import Qt

    return [
        w
        for w in qt_app.topLevelWidgets()
        if (w.windowFlags() & Qt.WindowType.WindowType_Mask) == Qt.WindowType.ToolTip
        and w.isVisible()
    ]


def _activate_window(qt_app, window, timeout_ms: int = 2000) -> bool:
    """Ask the window manager for activation and wait for it to be granted.

    ``activateWindow()`` is a request: a desktop session with another window
    holding focus may simply refuse it. Polling the window's own answer is
    what makes the difference between "the WM said no" (an environment this
    check cannot observe) and "the tooltip really did not show" (a failure).
    """
    import time

    window.raise_()
    window.activateWindow()
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        qt_app.processEvents()
        if window.isActiveWindow():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def _skip_unless_the_target_sits_near_the_screen_bottom(
    qt_app, target, screen, main_window
) -> None:
    """Skip when the session refuses the bottom-edge setup this check needs.

    Two environment facts decide whether the popup can be observed and whether
    the assertion means anything, and both belong to the window manager:
    a tooltip is shown only for an active window, and the check is only about
    the bottom edge if the window actually moved there. Each is asked for
    explicitly rather than assumed, so an environment that grants them still
    runs the real assertion, and one that does not says so by name instead of
    going red for a reason the code under test had no part in.
    """
    from PySide6.QtCore import QPoint

    if not _activate_window(qt_app, main_window):
        pytest.skip(
            "this window manager refused to activate the test window "
            f"(isActiveWindow() stayed False on {qt_app.platformName()!r} for 2s); "
            "Qt shows a tooltip only for an active window, so the highlight "
            "popup cannot be observed here. It is asserted where activation is "
            "granted (offscreen CI)."
        )
    top = target.mapToGlobal(QPoint(0, 0)).y()
    if top + target.height() < screen.bottom() - 35:
        pytest.skip(
            "this window manager does not honour programmatic window moves: the "
            f"target sits at y={top} (bottom {top + target.height()}) instead of "
            f"the screen bottom {screen.bottom()}, so the bottom-edge anchor this "
            "check covers cannot be set up here. The containment assertion still "
            "runs where moves are honoured (offscreen CI)."
        )


def test_highlight_tooltip_stays_on_screen_for_bottom_edge_target(qt_app) -> None:
    """The highlight popup anchors 6 px below its target; near the screen
    bottom it must not render offscreen or clipped (same anchor the
    Recording Studio guide uses — pinned in both wizards)."""
    import time

    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QComboBox, QToolTip, QWidget

    main_window = QWidget()
    target = QComboBox(main_window)
    target.setToolTip("PyTorch execution device: CPU / system DRAM or CUDA.")
    try:
        screen = qt_app.primaryScreen().availableGeometry()
        main_window.resize(400, 300)
        main_window.move(screen.left() + 4, screen.top() + 4)
        main_window.show()
        qt_app.processEvents()
        # Park the window so the combo's bottom sits ~30 px above the screen
        # edge.
        g = target.mapToGlobal(QPoint(0, 0))
        desired_top = screen.bottom() - 30 - target.height()
        main_window.move(main_window.x(), main_window.y() + (desired_top - g.y()))
        qt_app.processEvents()
        # Activate BEFORE the highlight: ``QToolTip.showText`` for a widget in an
        # inactive window shows nothing at all, so activation is a precondition
        # of the behaviour under test, not a detail of the environment. Both it
        # and the parked position are checked here, and a session that refuses
        # either skips with the reason above.
        _skip_unless_the_target_sits_near_the_screen_bottom(qt_app, target, screen, main_window)

        wizard = InferenceSetupWizard(main_window, devices=[_device(0, "GPU", suitable=True)])
        try:
            wizard._set_highlight(None)  # reset any prior highlight state
            main_window.pytorch_device_combo = target
            wizard._set_highlight("pytorch_device_combo")
            qt_app.processEvents()

            # The tip is a top-level window, and Qt may show it a moment after
            # the call; poll briefly so the assertion is about the popup, not
            # about how many events one processEvents() happened to deliver.
            deadline = time.monotonic() + 2.0
            tips = _visible_tooltip_windows(qt_app)
            while not tips and time.monotonic() < deadline:
                qt_app.processEvents()
                time.sleep(0.02)
                tips = _visible_tooltip_windows(qt_app)
            assert tips, "highlight tooltip did not show in an active window"
            for tip in tips:
                assert screen.contains(tip.geometry()), (
                    f"tooltip clipped offscreen: {tip.geometry().getRect()} "
                    f"vs screen {screen.getRect()}"
                )
        finally:
            QToolTip.hideText()
            wizard.close()
    finally:
        main_window.close()
        main_window.deleteLater()


def test_replay_modes_select_expected_stage_ranges(qt_app):
    main_window = QWidget()
    try:
        full = InferenceSetupWizard(main_window, mode="full")
        discovery = InferenceSetupWizard(main_window, mode="discovery")
        main = InferenceSetupWizard(main_window, mode="main")
        assert [stage.key for stage in full._stages] == [stage.key for stage in STAGES]
        assert [stage.key for stage in discovery._stages] == ["discovery"]
        assert not discovery.selection_box.isHidden()
        # main = every configuration stage plus the help stage, minus the
        # hardware-discovery stage (the help stage was prepended to STAGES).
        assert [stage.key for stage in main._stages] == [
            stage.key for stage in STAGES if stage.key not in {"discovery"}
        ]
        assert main.selection_box.isHidden()
        full.close()
        discovery.close()
        main.close()
    finally:
        main_window.deleteLater()
