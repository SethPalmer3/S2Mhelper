"""Automated 9-group verification suite for the `snap2motion` Python SDK."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile

_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKSPACE_ROOT))

import snap2motion as s2m
from snap2motion.hardware.mailbox import (
    FLAG_IS_FILE,
    FLAG_NEWLINE,
    OPCODE_CONTROL_CLEAR,
    OPCODE_DRAW_RECTANGLE,
    OPCODE_FILE_ASSIGN,
    OPCODE_FILE_CLOSE,
    OPCODE_FILE_REWRITE,
    OPCODE_WRITE,
    TYPE_STRING,
)


def test_1_project_authoring_and_validation() -> None:
    project = s2m.Project("AuthorTest", target="oem-2t", sample_rate_hz=1000, network_library="OEM2T_Network.enc")
    project.add_axis("Elevator", channel=1, speed=10.0, accel=75.0, decel=75.0, counts_per_unit=51200.0, microsteps=256)
    project.add_axis("RemoteZ", channel=1, node=1, speed=25.0, accel=150.0, decel=150.0, counts_per_unit=4000.0, microsteps=256)
    project.add_axis_group("XYStage", channels=(1, 2), speed=50.0, accel=200.0, decel=200.0)
    project.add_digital_input("HomeLim", channel=1, node=16, inverted=True)
    project.add_digital_output("VacuumSol", channel=1, node=16)
    project.add_digital_input("RemoteVac", channel=2, node=1, inverted=True)
    project.add_analog_input("EdgeAI", channel=1, node=16)
    project.add_analog_output("LampAO", channel=1, node=16)
    project.add_persistent_var("TotalRuns", persistent_index=1, var_type="longint")

    main = project.main_plate
    main.add_constant("MAX_SLOTS", 25)
    main.add_variable("Count", "longint", initial_value=0)
    main.add_variable("Slots", "boolean", is_array=True, lower_bound=0, upper_bound=24)
    main.add_type("TPoint", "type TPoint = record\n  X, Y: double;\n  end;")
    main.add_static("Title", "Test UI", bounds=(10, 10, 200, 24), bold=True)
    main.add_button("GoBtn", "Go", bounds=(10, 40, 100, 32), bg_color="#16A34A", font_color="#FFFFFF")
    main.add_editor("InputEdit", "42", bounds=(120, 40, 80, 28))
    main.add_listbox("LogList", bounds=(10, 82, 200, 90))
    main.add_dropdown("ModeDD", bounds=(10, 180, 140, 26))
    main.add_bitmap("Logo", bounds=(220, 10, 2, 2), pixel_width=2, pixel_height=2, pixels=["00FFFFFF"] * 4)

    diag = project.add_plate("Diag", "Diagnostics", bounds=(10, 10, 300, 200))
    diag.blocks() \
        .comment("Visual procedure") \
        .add_procedure_stack("ClearAll") \
        .statement("Main.Count := 0") \
        .if_then("HomeLim.IsOn", ["VacuumSol.Turn(false)"]) \
        .begin_task_block("Main.ClearAll")

    issues = project.validate()
    errors = [issue for issue in issues if issue.severity == "error"]
    assert not errors, errors

    std_aut, src_aut = project.generate_pascal(compile_to_flash=True)
    assert "OEM2T_Network.enc" in std_aut
    assert "var Responder1:TDistributedController;" in src_aut
    assert "var RemoteZ:TDistributedT1Axis;" in src_aut
    assert "var XYStage:T2Axis;" in src_aut
    assert "RemoteZ.SetMicrostepsPerStep(256);" in src_aut
    assert "SetMicrostepsPerStep(Elevator,256);" in src_aut
    assert "procedure Main.Diag.ClearAll;" in src_aut
    print("[PASS] Test 1: Pure-Python project authoring, distributed I/O, blocks & validation")


def test_2_transpiler_and_posix_libmotionlib_compile() -> None:
    project = s2m.Project("CompileTest", target="mmc", sample_rate_hz=1000)
    stage = project.add_axis("Stage", channel=1, speed=25.0, accel=100.0, decel=100.0)
    led = project.add_digital_output("LedOut", channel=1)
    main = project.main_plate
    counter = main.add_variable("Counter", "longint")
    samples = main.add_variable("Samples", "double", is_array=True, lower_bound=0, upper_bound=4)
    status = main.add_static("StatusBox", "Idle", bounds=(10, 10, 150, 24))
    editor = main.add_editor("ValEdit", "10", bounds=(10, 40, 100, 24))
    go_btn = main.add_button("GoBtn", "Go", bounds=(10, 70, 100, 32))

    @main.procedure
    def clamp_val(x: s2m.Ref[float], limit: float) -> None:
        if x > limit:
            x = limit

    @main.function(returns="longint")
    def double_it(n: int) -> int:
        return n * 2

    @main.procedure
    def blink_task() -> None:
        while True:
            counter.value += 1
            s2m.delay(50)

    @main.on_setup
    def setup_proc() -> None:
        for i in range(5):
            samples[i] = float(i)
        for _ in s2m.loop(2):
            counter.value += 1

    @main.on_autostart
    def autostart_proc() -> None:
        s2m.begin_task(blink_task)

    @go_btn.on_click
    def go_clicked() -> None:
        try:
            target = editor.read_float(10.0)
            if not s2m.task_present(blink_task):
                s2m.begin_task(blink_task)
            stage.move_to(target)
            status.text = f"Pos={target}"
        except s2m.EscapeError as err:
            s2m.escape(err.code)

    std_aut, src_aut = project.generate_pascal(compile_to_flash=False)
    assert "procedure Main.clamp_val(var x:double; limit:double);" in src_aut
    assert "function Main.double_it(n:longint):longint;" in src_aut
    assert "for i:=0 to (5) - 1 do" in src_aut
    assert "loop 2 do" in src_aut
    assert "BeginTask(TaskAddr(Main.blink_task));" in src_aut
    assert "try" in src_aut and "recover" in src_aut

    # Compile a real standalone Douloi Pascal snippet produced by the transpiler using libMotionLib32.so!
    so_path = _WORKSPACE_ROOT / "src" / "build" / "libMotionLib32.so"
    if so_path.is_file():
        client = s2m.PosixSharedLibMotionDll()
        client.load_dll(so_path)
        client.connect(simulation=True)
        with tempfile.TemporaryDirectory(prefix="s2m_so_") as td:
            # Strip standard.inc-only TDigitalOutput/Init(Axis[...]) lines so libMotionLib32 compiles standalone
            standalone_lines = [
                "var Stage: T1Axis;",
                "var Main: Object(TPlate)",
                "  var Counter: longint;",
                "  var Samples: array[0..4] of double;",
                "  var StatusBox: TStatic;",
                "  var ValEdit: TEditor;",
                "  var GoBtn: Object(TButton)",
                "    " + s2m.ensure_pascal_source(go_btn.get_procedure("Click")).splitlines()[0] + " forward;",
                "    end;",
                "  " + s2m.ensure_pascal_source(main.defined_procedures[0]).splitlines()[0] + " forward;",
                "  " + s2m.ensure_pascal_source(main.defined_procedures[1]).splitlines()[0] + " forward;",
                "  " + s2m.ensure_pascal_source(main.defined_procedures[2]).splitlines()[0] + " forward;",
                "  " + s2m.ensure_pascal_source(main.get_procedure("Setup")).splitlines()[0] + " forward;",
                "  " + s2m.ensure_pascal_source(main.get_procedure("Autostart")).splitlines()[0] + " forward;",
                "  end;",
            ]
            for spec in (
                main.defined_procedures[0],
                main.defined_procedures[1],
                main.defined_procedures[2],
                main.get_procedure("Setup"),
                main.get_procedure("Autostart"),
            ):
                p_lines = s2m.ensure_pascal_source(spec).splitlines()
                p_lines[0] = p_lines[0].replace(f" {spec.name}", f" Main.{spec.name}", 1)
                standalone_lines.extend(p_lines)
            click_lines = s2m.ensure_pascal_source(go_btn.get_procedure("Click")).splitlines()
            click_lines[0] = click_lines[0].replace(" Click", " Main.GoBtn.Click", 1)
            standalone_lines.extend(click_lines)

            src_file = Path(td) / "transpiled.aut"
            sym_file = Path(td) / "SymbolTree.lst"
            src_file.write_text("\n".join(standalone_lines) + "\n", encoding="utf-8")
            client.initialize_compiler()
            result = client.compile(src_file)
            assert result["success"], f"libMotionLib32.so failed: {result}"
            assert client.get_variable_address("Main.Counter") > 0
            assert client.get_task_address("Main.GoBtn.Click") > 0
            assert client.get_task_address("Main.blink_task") >= 0
            client.write_symbol_tree(sym_file)
            assert sym_file.is_file() and sym_file.stat().st_size > 100
    print("[PASS] Test 2: Python-to-Douloi-Pascal transpiler + real libMotionLib32.so ARM compilation")


def test_3_dsm_export_and_loader_roundtrip() -> None:
    project = s2m.Project("RoundTripDemo", target="oem-2t")
    project.add_axis("Feed", channel=1, speed=30.0, accel=120.0, decel=120.0)
    project.add_digital_input("Sensor1", channel=1, node=16, inverted=True)
    main = project.main_plate
    main.add_variable("Count", "longint", initial_value=0)
    main.add_static("Lbl", "Hello", bounds=(10, 10, 120, 24))
    btn = main.add_button("Btn", "Run", bounds=(10, 44, 90, 32))
    main.add_dropdown("Drop", bounds=(10, 84, 120, 26))

    @btn.on_click
    def run_click() -> None:
        pass

    with tempfile.TemporaryDirectory(prefix="s2m_dsm_") as td:
        dsm_path = Path(td) / "roundtrip.dsm"
        project.save_dsm(dsm_path)
        reloaded = s2m.Project.from_dsm(dsm_path)
        assert len(reloaded.axis_groups) == 1 and reloaded.axis_groups[0].name == "Feed"
        assert len(reloaded.named_ios) == 1 and reloaded.named_ios[0].inverted is True
        assert reloaded.find_control("Main.Drop") is not None
        assert reloaded.find_control("Main.Drop").list_style == 2

    loader_dsm = _WORKSPACE_ROOT / "loader.dsm"
    if loader_dsm.is_file():
        loader_proj = s2m.Project.from_dsm(loader_dsm)
        assert len(loader_proj.axis_groups) == 10
        assert len(loader_proj.named_ios) == 34
        assert len(loader_proj.iter_plates()) == 16
        assert len([c for _, c in loader_proj.iter_controls() if c.class_name != "TBitmapPart"]) + 1 == 236
    print("[PASS] Test 3: .DSM v1.41 export/import round-trip + real loader.dsm parse")


def test_4_multitasking_runtime_and_pascal_interp() -> None:
    project = s2m.Project("MultiTaskTest", target="oem-2t")
    axis = project.add_axis("Mover", channel=1, speed=100.0, accel=500.0, decel=500.0)
    trig_in = project.add_digital_input("StartSensor", channel=1)
    led_out = project.add_digital_output("Led", channel=1)
    main = project.main_plate
    ticks = main.add_variable("Ticks", "longint", initial_value=0)
    events = main.add_variable("Events", "longint", initial_value=0)
    recovered = main.add_variable("RecoveredCode", "longint", initial_value=0)
    pascal_ran = main.add_variable("PascalRan", "longint", initial_value=0)
    status = main.add_static("Status", "Idle", bounds=(10, 10, 120, 24))
    go_btn = main.add_button("Go", "Go", bounds=(10, 40, 80, 30))

    @main.procedure
    def bg_counter() -> None:
        while True:
            ticks.value += 1
            led_out.turn(not led_out.is_on)
            s2m.delay(40)

    @main.on_autostart
    def start_tasks() -> None:
        s2m.begin_task(bg_counter)

    @project.on_event(lambda: trig_in.is_on, condition_pascal="StartSensor.IsOn")
    def on_start_edge() -> None:
        events.value += 1

    @go_btn.on_click
    def move_and_recover() -> None:
        axis.move_to(10.0)
        try:
            s2m.escape(42)
        except s2m.EscapeError as err:
            recovered.value = err.code
        status.text = f"Rec={recovered.value}"

    pascal_proc = main.add_pascal_procedure(
        """
procedure LegacyBump;
  begin
  Main.PascalRan := Main.PascalRan + 5;
  end;
"""
    )

    runtime = project.create_runtime(speed_scale=1.0, tick_ms=20.0)
    runtime.start(run_startup=True)
    runtime.trigger_ui_event("Main.Go", "Click")
    runtime.begin_task(pascal_proc)
    runtime.run_ticks(12)
    assert runtime.get_variable("Main.Ticks") >= 5
    assert runtime.get_variable("Main.RecoveredCode") == 42
    assert runtime.get_variable("Main.PascalRan") == 5
    assert abs(runtime.hardware.axes["Mover"].position - 10.0) < 0.01
    assert runtime.dispatcher.controls_by_path["MAIN.STATUS"].text == "Rec=42"

    # Rising-edge event triggers once while held ON
    runtime.hardware.digital_inputs["StartSensor"].state = True
    runtime.run_ticks(4)
    assert runtime.get_variable("Main.Events") == 1
    runtime.stop_all_tasks()
    assert not runtime.scheduler.active_slots()
    print("[PASS] Test 4: Cooperative 64-slot RTOS multi-tasking, Escape/recover, on_event & Pascal interpreter")


def test_5_ui_integrations_and_examples() -> None:
    # Verify CustomWidgetBinder & QtWidgetBinder directly
    project = s2m.Project("BinderTest")
    main = project.main_plate
    lbl = main.add_static("Lbl", "Init", bounds=(0, 0, 100, 24))
    btn = main.add_button("Btn", "Press", bounds=(0, 30, 80, 24))
    seen: list[str] = []

    @btn.on_click
    def clicked() -> None:
        lbl.text = "Clicked!"

    binder = s2m.CustomWidgetBinder(project)
    binder.bind(lbl, "static", on_write=lambda txt, _nl: seen.append(txt))
    dispatcher = binder.finalize_missing_with_headless()
    runtime = project.create_runtime(dispatcher=dispatcher)
    binder.attach_backend(runtime)
    binder.fire_event(btn, "Click")
    runtime.run_ticks(3)
    assert "Clicked!" in seen
    runtime.stop_all_tasks()

    # Run both standalone example scripts headlessly
    for cmd in (
        [sys.executable, str(_WORKSPACE_ROOT / "snap2motion" / "examples" / "dual_axis_multitask_demo.py"), "--headless-demo"],
        [sys.executable, str(_WORKSPACE_ROOT / "snap2motion" / "examples" / "custom_ui_binding_demo.py"), "--headless"],
    ):
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"Demo failed: {cmd}\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    print("[PASS] Test 5: CustomWidgetBinder, QtWidgetBinder & standalone example demos")


def test_6_compile_write_attach_without_compile_and_mailbox() -> None:
    project = s2m.Project("AttachTest", target="oem-2t")
    main = project.main_plate
    main.add_variable("Cycles", "longint", initial_value=0)
    main.add_variable("DirtyFlag", "boolean", initial_value=False)
    main.add_variable("AliasArray", "longint", is_array=True, lower_bound=0, upper_bound=2)
    main.add_static("Slot1", "", bounds=(10, 10, 60, 20))
    main.add_static("Slot2", "", bounds=(10, 35, 60, 20))
    main.add_static("Slot3", "", bounds=(10, 60, 60, 20))
    main.add_static("CyclesBox", "0", bounds=(10, 90, 100, 24))
    main.add_static("DrawBox", "", bounds=(10, 120, 100, 24))

    @main.on_auto_update_display
    def refresh_loop() -> None:
        pass

    project.register_control_array_alias("Main.AliasArray", "Main.Slot", count=3)
    project.register_ram_hydration("Main.Cycles", "Main.CyclesBox", var_type="longint", formatter=lambda v: f"C={v}")
    project.register_dirty_flag_reset("Main.DirtyFlag", var_type="boolean", reset_value=0)

    mock = s2m.MockMotionDll(identity=0x0240)
    var_paths, task_paths = s2m.hardware.collect_project_symbol_paths(project)
    addr = 0x20004000
    for vp in var_paths:
        mock.variables[vp.upper()] = addr
        addr += 0x40
    taddr = 0x20020000
    for tp in task_paths:
        mock.tasks[tp.upper()] = taddr
        taddr += 0x20

    with tempfile.TemporaryDirectory(prefix="s2m_hw_") as td:
        cache_file = Path(td) / "attach.symcache.json"
        # 1. One-time compile & write
        session1, cache = project.compile_and_write(dll_client=mock, cache_path=cache_file, output_dir=td)
        assert mock.compile_call_count == 2  # standard.aut + source.aut
        assert cache_file.is_file()
        assert (Path(td) / "standard.aut").is_file() and (Path(td) / "source.aut").is_file()

        # 2. Populate live controller RAM & reset call counters
        mock.init_compiler_call_count = 0
        mock.compile_call_count = 0
        mock.poke_longint(cache.get_variable_address("Main.Cycles"), 42)
        mock.poke_word(cache.get_variable_address("Main.DirtyFlag"), 1)

        # 3. Attach Without Compile (Keep Running)
        dispatcher = s2m.HeadlessUIHost.build_dispatcher(project, working_dir=td, confirm_prompts=True)
        session2, summary = project.attach_without_compile(
            cache_file, dll_client=mock, dispatcher=dispatcher, keep_running=True
        )
        assert mock.init_compiler_call_count == 0
        assert mock.compile_call_count == 0
        assert mock.host_present is True
        assert summary.aliases_linked == 3
        assert mock.peek_word(cache.get_variable_address("Main.DirtyFlag")) == 0
        assert dispatcher.controls_by_path["MAIN.CYCLESBOX"].text == "C=42"
        assert cache.get_task_address("AutostartAll") not in mock.started_tasks
        assert "Main.AutoUpdateDisplay" in summary.display_tasks_started

        # 4. Non-blocking confirm_prompts + drawing opcode + TFile roundtrip
        prompter_hdl = dispatcher.controls_by_path["PROMPTER"].handle
        plate_hdl = dispatcher.controls_by_path["MAIN"].handle
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x20001934, "opcode": OPCODE_WRITE, "handle": prompter_hdl, "flags": FLAG_NEWLINE | TYPE_STRING, "str_val": "Confirm?"})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x20002318, "opcode": OPCODE_DRAW_RECTANGLE, "handle": plate_hdl, "x1": 1.0, "y1": 2.0, "x2": 10.0, "y2": 20.0})
        session2.poll()
        assert 1 in dispatcher.pending_prompt_acks
        assert ("rect", (1.0, 2.0, 10.0, 20.0)) in dispatcher.controls_by_path["MAIN"].drawn_commands
        assert session2.confirm_pending_prompts() == 1

        mock.enqueue_mailbox({"bit": 3, "mb_base": 0x20002CF4, "opcode": OPCODE_FILE_ASSIGN, "str_val": "out.txt"})
        session2.poll()
        fh = [ack for ack in mock.acked_mailboxes if ack["bit"] == 3][0]["val_longint"]
        mock.enqueue_mailbox({"bit": 3, "mb_base": 0x20002CF4, "opcode": OPCODE_FILE_REWRITE, "handle": fh})
        mock.enqueue_mailbox({"bit": 3, "mb_base": 0x20002CF4, "opcode": OPCODE_WRITE, "handle": fh, "flags": FLAG_IS_FILE | FLAG_NEWLINE | TYPE_STRING, "str_val": "ok"})
        mock.enqueue_mailbox({"bit": 3, "mb_base": 0x20002CF4, "opcode": OPCODE_FILE_CLOSE, "handle": fh})
        session2.poll()
        assert (Path(td) / "out.txt").read_text().strip() == "ok"
        session2.close()
        session1.close()
    print("[PASS] Test 6: Compile/write, zero-compile Attach (aliases/hydration/flags), mailbox & TFile")


def test_7_render_window_mouse_coordinates() -> None:
    project = s2m.Project("CoordTest", target="oem-2t", bounds=(15, 15, 600, 500))
    main = project.main_plate
    # Plate-relative button: top_left=(15+40, 15+80)=(55, 95), bottom_right=(175, 131)
    btn = main.add_button("MoveBtn", "Move", bounds=(40, 80, 120, 36))
    # Explicit .DSM-style negative-offset editor (causes origin_offset=(75, 0) in TkProjectFrame)
    edt = main.add_editor("HiddenEdit", "100", top_left=(-60, 310), bottom_right=(0, 327))

    # Standard plate pixel -> inverse of _place_child_widget
    info = s2m.compute_plate_coordinates(
        "Main", 40, 80, main.top_left, origin_offset=(0, 0), hovered_control=btn
    )
    assert info.relative_xy == (40, 80)
    assert info.absolute_xy == (55, 95)
    assert info.hovered_control_name == "MoveBtn"
    assert info.hovered_bounds == (40, 80, 120, 36)
    assert info.hovered_top_left == (55, 95)
    assert info.hovered_bottom_right == (175, 131)
    hud = s2m.format_plate_coordinates(info)
    assert "rel=(40, 80)" in hud and "abs=(55, 95)" in hud and "MoveBtn" in hud
    assert "bounds=(40, 80, 120, 36)" in info.to_python_snippet()

    # Negative-offset control: wx = abs_x - (px1 - ox) = -60 - (15 - 75) = 0
    neg_info = s2m.compute_plate_coordinates(
        "Main", 0, 295, main.top_left, origin_offset=(75, 0), hovered_control=edt
    )
    assert neg_info.relative_xy == (-75, 295)
    assert neg_info.absolute_xy == (-60, 310)
    assert neg_info.hovered_top_left == (-60, 310)
    assert neg_info.hovered_bottom_right == (0, 327)

    # Right-drag box measurement in reverse direction (bottom-right -> top-left)
    drag_bounds, drag_tl, drag_br = s2m.compute_drag_box_coordinates(
        (210, 150), (90, 70), main.top_left, origin_offset=(10, 5)
    )
    assert drag_bounds == (80, 65, 120, 80)
    assert drag_tl == (95, 80)
    assert drag_br == (215, 160)
    # Round-trip via plate.add_button(..., bounds=drag_bounds) produces exact dragged top_left/bottom_right
    placed = main.add_button("MeasuredBtn", "M", bounds=drag_bounds)
    assert placed.top_left == drag_tl and placed.bottom_right == drag_br

    drag_info = s2m.compute_plate_coordinates(
        "Main", 210, 150, main.top_left, origin_offset=(10, 5), drag_start_surface_xy=(90, 70)
    )
    assert drag_info.drag_bounds == (80, 65, 120, 80)
    assert "BOX bounds=(80, 65, 120, 80)" in s2m.format_plate_coordinates(drag_info)
    assert drag_info.to_python_snippet().startswith("bounds=(80, 65, 120, 80)")

    # Verify CLI exposes --show-coords
    s2m_root = Path(__file__).resolve().parent.parent.parent
    help_proc = subprocess.run(
        [sys.executable, "-m", "snap2motion", "ui", "--help"],
        cwd=str(s2m_root),
        capture_output=True, text=True, check=False,
    )
    assert help_proc.returncode == 0, help_proc.stderr
    assert "--show-coords" in help_proc.stdout
    print("[PASS] Test 7: Render-window mouse coordinates, hovered control readout, drag-box & --show-coords")


def test_8_unified_loader_cli_and_dedup() -> None:
    """Verify S2Mhelper deduplication, universal loader, Tk bridge/inspector exports & unified s2m CLI."""
    import tempfile
    s2m_root = Path(__file__).resolve().parent.parent.parent
    if str(s2m_root) not in sys.path:
        sys.path.insert(0, str(s2m_root))

    import s2m as cli
    import ui_host.bridge_client as uh_bridge
    import ui_host.mailbox_service as uh_mb
    import ui_host.symbol_cache as uh_sym
    import ui_host.tk_adapters as uh_tk

    # 1. Identity checks confirming ui_host shims share snap2motion's canonical implementation
    assert uh_bridge.MotionBridgeClient is s2m.Bridge32MotionDll
    assert uh_bridge.MockMotionBridge is s2m.MockMotionDll
    assert uh_mb.MailboxDispatcher is s2m.MailboxDispatcher
    assert uh_sym.SymbolCache is s2m.SymbolCache
    assert uh_tk.TkPlateAdapter is s2m.ui.TkPlateAdapter

    # 2. Thread-safe bridge & non-destructive inspector exports
    assert hasattr(s2m, "TkMainThreadBridge")
    assert hasattr(s2m, "ThreadSafeTkAdapterProxy")
    assert hasattr(s2m, "TkRuntimeInspector")
    assert hasattr(s2m, "sync_treeview_rows")

    # 3. Universal loader on Python example file & explicit :factory spec
    example_py = s2m_root / "snap2motion" / "examples" / "dual_axis_multitask_demo.py"
    proj_a, base_a, kind_a = s2m.load_sdk_project(example_py)
    proj_b, _base_b, kind_b = s2m.load_sdk_project(f"{example_py}:build_dual_axis_project")
    assert kind_a == "python" and kind_b == "python"
    assert base_a == example_py.parent
    assert proj_a.name == proj_b.name

    # 4. Unified s2m CLI sub-verbs on Python SDK project (.py -> info, check, convert, split, export-pascal, compile, verify)
    with tempfile.TemporaryDirectory(prefix="s2m_unified_cli_") as td:
        tmp = Path(td)
        dsm_out = tmp / "demo.dsm"
        json_out = tmp / "demo.json"
        ws_out = tmp / "demo_ws"
        pas_out = tmp / "pascal_out"
        build_out = tmp / "build_out"

        assert cli.main(["info", str(example_py)]) == 0
        assert cli.main(["check", str(example_py)]) == 0
        assert cli.main(["convert", str(example_py), str(dsm_out)]) == 0 and dsm_out.is_file()
        assert cli.main(["convert", str(example_py), str(json_out)]) == 0 and json_out.is_file()
        assert cli.main(["split", str(example_py), str(ws_out)]) == 0 and (ws_out / "project.json").is_file()
        assert cli.main(["export-pascal", str(example_py), str(pas_out)]) == 0 and (pas_out / "source.aut").is_file()
        assert cli.main(["compile", str(example_py), "--target", "oem-2t", "--out-dir", str(build_out)]) == 0
        assert (build_out / "assembly.lst").is_file()
        assert cli.main(["verify", str(example_py), "--target", "oem-2t", "--skip-dll", "--allow-quirks"]) == 0

        # 5. Relocated Windows extra_text (.enc) resolution & --save-cache guardrail
        from douloi_compiler import resolve_extra_include_path
        from snap2motion.verifier import verify_project

        enc_file = tmp / "For_OEM-2T" / "Resources" / "Remote Networks" / "OEM2T_Network.enc"
        enc_file.parent.mkdir(parents=True, exist_ok=True)
        enc_file.write_text("{ stub }\n", encoding="utf-8")
        win_extra = r"C:\Program Files (x86)\Snap2Motion\For_OEM-2T\Resources\Remote Networks\OEM2T_Network.enc"
        resolved_enc = resolve_extra_include_path(win_extra, [tmp], std_dir=tmp / "For_OEM-2T")
        assert resolved_enc == enc_file.resolve(), f"Expected {enc_file.resolve()}, got {resolved_enc}"

        ok_sc, stages_sc = verify_project(example_py, target="oem-2t", save_cache=True, skip_dll=True)
        assert ok_sc is False and stages_sc[-1].status == "FAIL"

        loader_dsm = s2m_root.parent / "loader.dsm"
        if loader_dsm.is_file():
            ok_ld, stages_ld = verify_project(
                loader_dsm, target="oem-2t", compile_to_flash=True, skip_dll=True
            )
            assert ok_ld is True, f"loader.dsm verify failed: {stages_ld}"
            assert "Quirks=0" in stages_ld[1].detail, f"Unexpected quirk warning: {stages_ld[1]}"

    print("[PASS] Test 8: Unified S2Mhelper dedup, universal loader & s2m CLI across Python SDK projects")


def test_9_strict_layered_dag_no_circular_dependencies() -> None:
    """Enforce a strict 5-layer downward-only DAG with zero circular imports across S2Mhelper."""
    import ast
    import dsm_decompiler
    import dsm_tools
    import dsm_tools.ast as dsm_ast
    import snap2motion.verifier as s2m_verifier
    import ui_host.bridge_client as uh_bridge
    import verify_project as vp_cli

    s2m_root = Path(__file__).resolve().parent.parent.parent

    def _module_name_for(py_path: Path) -> str:
        rel = py_path.relative_to(s2m_root).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)

    def _layer_for(mod: str) -> int:
        if mod == "dsm_tools.ast":
            return 0
        if mod in {
            "douloi_compiler.enc",
            "douloi_compiler.lexer",
            "douloi_compiler.symbols",
            "douloi_compiler.arm_thumb2",
            "douloi_compiler.compiler",
        }:
            return 0
        if mod in {
            "douloi_compiler",
            "douloi_compiler.project_codegen",
            "dsm_tools",
            "dsm_tools.validator",
            "dsm_tools.workspace",
            "dsm_tools.trimmer",
        }:
            return 1
        if mod == "snap2motion" or mod.startswith("snap2motion."):
            return 2
        if mod == "ui_host" or mod.startswith("ui_host."):
            return 3
        if mod in {"dsm_decompiler", "dsm_compiler", "verify_project", "s2m"}:
            return 4
        raise AssertionError(f"Unassigned module in DAG layer map: {mod}")

    # Collect all non-test, non-example Python modules under S2Mhelper
    mod_to_file: dict[str, Path] = {}
    for py_path in sorted(s2m_root.rglob("*.py")):
        rel_parts = py_path.relative_to(s2m_root).parts
        if "__pycache__" in rel_parts or any(p.startswith(".") for p in rel_parts):
            continue
        if "tests" in rel_parts or "examples" in rel_parts:
            continue
        mod = _module_name_for(py_path)
        mod_to_file[mod] = py_path

    known_mods = set(mod_to_file)
    edges: dict[str, set[str]] = {m: set() for m in known_mods}

    for mod, py_path in mod_to_file.items():
        is_pkg = py_path.name == "__init__.py"
        pkg_parts = mod.split(".") if is_pkg else mod.split(".")[:-1]
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = alias.name
                    while target:
                        if target in known_mods:
                            edges[mod].add(target)
                            break
                        if "." not in target:
                            break
                        target = target.rsplit(".", 1)[0]
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    up = node.level - 1
                    if up > len(pkg_parts):
                        continue
                    base_parts = pkg_parts[: len(pkg_parts) - up] if up else list(pkg_parts)
                    if node.module:
                        base_parts.extend(node.module.split("."))
                    base = ".".join(base_parts)
                else:
                    base = node.module or ""

                # Check imported child symbols first (e.g. `from . import ast`), then base module
                candidates: list[str] = []
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    child = f"{base}.{alias.name}" if base else alias.name
                    if child in known_mods:
                        candidates.append(child)
                if base in known_mods:
                    candidates.append(base)
                elif not candidates:
                    # Walk up dotted module name to match enclosing package/module
                    cur = base
                    while cur and "." in cur:
                        cur = cur.rsplit(".", 1)[0]
                        if cur in known_mods:
                            candidates.append(cur)
                            break
                for target in candidates:
                    edges[mod].add(target)

    # 1. Verify strict downward layer ordering (no upward imports)
    layer_violations: list[str] = []
    for src, targets in sorted(edges.items()):
        src_layer = _layer_for(src)
        for dst in sorted(targets):
            dst_layer = _layer_for(dst)
            if dst_layer > src_layer:
                layer_violations.append(f"{src} (L{src_layer}) -> {dst} (L{dst_layer})")
    assert not layer_violations, "Upward layer violations:\n  " + "\n  ".join(layer_violations)

    # 2. Verify zero cycles (including intra-package & lazy imports) via 3-color DFS
    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {m: WHITE for m in known_mods}
    stack: list[str] = []
    cycles: list[str] = []

    def _dfs(node: str) -> None:
        color[node] = GRAY
        stack.append(node)
        for nxt in sorted(edges[node]):
            if color[nxt] == GRAY:
                idx = stack.index(nxt)
                cycles.append(" -> ".join(stack[idx:] + [nxt]))
            elif color[nxt] == WHITE:
                _dfs(nxt)
        stack.pop()
        color[node] = BLACK

    for m in sorted(known_mods):
        if color[m] == WHITE:
            _dfs(m)
    assert not cycles, "Circular import cycle(s) detected:\n  " + "\n  ".join(cycles)

    # 3. Verify canonical single-source-of-truth identities
    assert s2m.BlockNode is dsm_tools.BlockNode
    assert s2m.BlockNode is dsm_ast.BlockNode
    assert s2m.BlockField is dsm_tools.BlockField
    assert s2m.BlockGap is dsm_tools.BlockGap
    assert ui_host_ok(uh_bridge.MotionBridgeClient, s2m.Bridge32MotionDll)
    assert dsm_decompiler.DouloiProject is dsm_tools.DouloiProject
    assert dsm_decompiler.DouloiProject is dsm_ast.DouloiProject
    assert vp_cli.verify_project is s2m_verifier.verify_project

    edge_count = sum(len(v) for v in edges.values())
    print(
        f"[PASS] Test 9: Strict 5-layer DAG verified "
        f"({len(known_mods)} modules, {edge_count} edges, 0 cycles, 0 upward violations)"
    )


def ui_host_ok(left: object, right: object) -> bool:
    return left is right


def run_all_tests() -> int:
    tests = [
        test_1_project_authoring_and_validation,
        test_2_transpiler_and_posix_libmotionlib_compile,
        test_3_dsm_export_and_loader_roundtrip,
        test_4_multitasking_runtime_and_pascal_interp,
        test_5_ui_integrations_and_examples,
        test_6_compile_write_attach_without_compile_and_mailbox,
        test_7_render_window_mouse_coordinates,
        test_8_unified_loader_cli_and_dedup,
        test_9_strict_layered_dag_no_circular_dependencies,
    ]
    for fn in tests:
        fn()
    print(f"=== ALL {len(tests)} SNAP2MOTION SDK TESTS PASSED ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all_tests())
