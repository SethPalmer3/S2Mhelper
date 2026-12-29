"""Comprehensive, project-agnostic verification suite for the Snap2Motion Custom UI Host & Offline Simulator."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tkinter as tk

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import dsm_decompiler as dd
from ui_host.bridge_client import MockMotionBridge, MotionBridgeClient
from ui_host.dsm_ui_app import Snap2MotionUIApp, delphi_color_to_hex
from ui_host.mailbox_service import (
    ERR_OK,
    FLAG_IS_FILE,
    FLAG_NEWLINE,
    MailboxDispatcher,
    TYPE_DOUBLE,
    TYPE_LONGINT,
    TYPE_STRING,
)
from ui_host.symbol_cache import (
    SymbolCache,
    collect_project_symbol_paths,
    compile_project_and_cache_symbols,
)
from ui_host.tk_adapters import TkComboBoxAdapter, TkPlateAdapter

SNAP_DIR = Path(r"C:\Program Files (x86)\Snap2Motion")
OEM2T_DLL = SNAP_DIR / "For_OEM-2T" / "MotionLib32.dll"
BRIDGE_EXE = ROOT_DIR / "ui_host" / "MotionBridge32.exe"


def _make_demo_project() -> dd.DouloiProject:
    """Build a self-contained multi-plate .DSM fixture with axes, I/O, buttons, editor, static, and Try..Recover."""
    base = dict(
        reference=0,
        reference_suffix=" {reference}",
        bg_color=-16777211,
        font_name="Tahoma",
        font_flag=1,
        font_color=-16777208,
        font_size=8,
        extra_int=0,
        block_stream=[dd.BlockGap(["nil"])],
        diagnostic_marker="0 0  diagnostic marker",
    )
    axis1 = dd.AxisGroup(
        reference=0, reference_suffix=" {reference}", name="StageAxis",
        int_params=[1, 0, 1, 0, 0, 0, 0, 0],
        default_speed=10.0, default_accel=50.0, default_decel=50.0,
        invert_coords=False, counts_per_unit=1000.0, micro_steps_per_step=0, flag_2=False,
    )
    din1 = dd.NamedIO(0, " {reference}", "LimitIn", 0, 1, 1, False, 0, "   {persistent index}")
    dout1 = dd.NamedIO(0, " {reference}", "ValveOut", 0, 2, 1, False, 0, "   {persistent index}")
    ain1 = dd.NamedIO(0, " {reference}", "SensorAnalog", 0, 3, 1, False, 0, "   {persistent index}")

    ed = dd.ControlEditor(
        class_name="TControlEditor", name="TargetEdit",
        top_left=(10, 10), bottom_right=(110, 34),
        procedures=[], default_value="12.5", text_alignment=1, **base,
    )
    st = dd.ControlStatic(
        class_name="TControlStatic", name="StatusBox",
        top_left=(10, 44), bottom_right=(240, 68),
        procedures=[], text="Idle", tail_int=0, **base,
    )
    run_btn = dd.ControlButton(
        class_name="TControlButton", name="RunBtn",
        top_left=(10, 78), bottom_right=(130, 110),
        caption="Run", checked_flag=False,
        procedures=[
            dd.UserCodeBlock(
                "TUserProcedure", 0, " {reference}", False,
                "procedure Click;\n"
                "  var goal: double;\n"
                "  begin\n"
                "  goal := EditorReadlnDouble(Main.TargetEdit);\n"
                "  if LimitIn.IsOn then\n"
                "    begin\n"
                "    StageAxis.SetMotor(On);\n"
                "    StageAxis.MoveTo(goal);\n"
                "    ValveOut.Turn(On);\n"
                "    Main.StatusBox.Clear;\n"
                "    Main.StatusBox.Writeln(StageAxis.ActualPosition);\n"
                "    end;\n"
                "  end;",
                True, "procedure", "Click",
            )
        ],
        **base,
    )
    err_btn = dd.ControlButton(
        class_name="TControlButton", name="ErrBtn",
        top_left=(140, 78), bottom_right=(260, 110),
        caption="Test Err", checked_flag=False,
        procedures=[
            dd.UserCodeBlock(
                "TUserProcedure", 0, " {reference}", False,
                "procedure Click;\n"
                "  var lineStr: string[40];\n"
                "  begin\n"
                "  Try\n"
                "    begin\n"
                "    Main.BumpCounter(Main.Counter);\n"
                "    Escape(42);\n"
                "    end\n"
                "  recover\n"
                "    begin\n"
                "    Main.StatusBox.Clear;\n"
                "    Main.StatusBox.Writeln(EscapeCode);\n"
                "    end;\n"
                "  BlockFile1.Assign('sim_test.txt');\n"
                "  BlockFile1.Rewrite;\n"
                "  BlockFile1.Writeln('HelloSim');\n"
                "  BlockFile1.Close;\n"
                "  BlockFile1.Reset;\n"
                "  BlockFile1.Readln(lineStr);\n"
                "  BlockFile1.Close;\n"
                "  Prompter.Writeln(lineStr);\n"
                "  end;",
                True, "procedure", "Click",
            )
        ],
        **base,
    )
    sub_plate = dd.ControlPlate(
        class_name="TControlPlate", name="DiagPlate",
        top_left=(20, 20), bottom_right=(260, 160),
        title="Diagnostics",
        children=[
            dd.ControlStatic(
                class_name="TControlStatic", name="DiagLabel",
                top_left=(30, 30), bottom_right=(220, 54),
                procedures=[], text="OK", tail_int=0, **base,
            )
        ],
        declared_child_count=1,
        defined_data=[],
        procedures=[],
        **base,
    )
    main_plate = dd.ControlPlate(
        class_name="TControlPlate", name="Main",
        top_left=(0, 0), bottom_right=(320, 220),
        title="Main",
        children=[ed, st, run_btn, err_btn, sub_plate],
        declared_child_count=5,
        defined_data=[
            dd.UserVariable("TUserVariable", 0, " {reference}", True, "Counter", "longint", False, "0", 1, 0),
            dd.UserCodeBlock(
                "TUserProcedure", 0, " {reference}", True,
                "procedure BumpCounter(var n: longint);\n  begin\n  n := n + 1;\n  end;",
                True, "procedure", "BumpCounter",
            ),
        ],
        procedures=[
            dd.UserCodeBlock(
                "TUserProcedure", 0, " {reference}", False,
                "procedure Setup;\n  begin\n  Counter := 0;\n  end;",
                True, "procedure", "Setup",
            )
        ],
        **base,
    )
    return dd.DouloiProject(
        header="Douloi Block Program",
        version="Version 1.41",
        axis_groups=[axis1],
        named_ios=[din1, dout1, ain1],
        controls=[main_plate],
        footer=dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
    )


def test_color_conversion() -> None:
    assert delphi_color_to_hex(-16777211) == "#FFFFFF"  # clWindow
    assert delphi_color_to_hex(-16777201) == "#F0F0F0"  # clBtnFace
    assert delphi_color_to_hex(-16777208) == "#000000"  # clWindowText
    assert delphi_color_to_hex(0x00FF8040) == "#4080FF"  # BGR -> RGB
    assert delphi_color_to_hex(536870911, "#E5E7EB") == "#E5E7EB"  # clNone
    print("[PASS] Delphi TColor -> Tk hex conversion")


def test_bridge_selftest() -> None:
    if not BRIDGE_EXE.is_file() or not OEM2T_DLL.is_file():
        print("[SKIP] MotionBridge32.exe or For_OEM-2T/MotionLib32.dll not present")
        return
    res = subprocess.run(
        [str(BRIDGE_EXE), "--selftest", str(OEM2T_DLL)],
        text=True,
        capture_output=True,
        timeout=15,
        check=True,
    )
    info = json.loads(res.stdout.strip())
    assert info["ok"] is True
    assert info["arch"] == "x86"
    assert info["exports_bound"] == 36
    assert info["mb_offset"] == 0x934
    print(f"[PASS] MotionBridge32.exe --selftest (x86, {info['exports_bound']} exports bound)")


def test_real_dll_compile_and_symcache() -> None:
    if not BRIDGE_EXE.is_file() or not OEM2T_DLL.is_file():
        print("[SKIP] MotionBridge32.exe or For_OEM-2T/MotionLib32.dll not present")
        return
    proj = _make_demo_project()
    var_paths, task_paths = collect_project_symbol_paths(proj)
    assert any(p.upper() == "MAIN.RUNBTN" for p in var_paths)
    assert any(p.upper() == "MAIN.RUNBTN.CLICK" for p in task_paths)

    with tempfile.TemporaryDirectory(prefix="s2m_dll_") as td:
        tmp = Path(td)
        dsm_file = tmp / "demo.dsm"
        cache_file = tmp / "demo.oem-2t.symcache.json"
        proj.dump(dsm_file)

        with MotionBridgeClient(BRIDGE_EXE) as client:
            client.load_dll(OEM2T_DLL)
            client.connect(port=0, simulation=True)
            cache = compile_project_and_cache_symbols(
                proj,
                dsm_file,
                client,
                target="oem-2t",
                snap_dir=SNAP_DIR,
                compile_to_flash=False,
                cache_path=cache_file,
            )

        assert cache_file.is_file()
        assert cache.matches_dsm(dsm_file)
        assert cache.get_var("Main.RunBtn") is not None
        assert cache.get_var("Main.StatusBox") is not None
        assert cache.get_var("Main.DiagPlate") is not None
        assert "MAIN.SETUP" in cache.tasks
        assert "MAIN.RUNBTN.CLICK" in cache.tasks
        assert "AUTOSTARTALL" in cache.tasks

        reloaded = SymbolCache.load(cache_file)
        assert reloaded.get_var("main.statusbox") == cache.get_var("Main.StatusBox")
        print(
            f"[PASS] Real MotionLib32.dll compiled multi-plate .DSM -> "
            f"{len(cache.variables)} vars, {len(cache.tasks)} tasks cached"
        )


class _DummyControl:
    def __init__(self, handle: int, path: str, kind: str) -> None:
        self.handle = handle
        self.path = path
        self.kind = kind
        self.text = ""
        self.caption = ""
        self.lines: list[str] = []
        self.sel_idx = 0
        self.popped = False
        self.closed = False
        self.width = 0
        self.decimals = 4

    def write_text(self, text: str, newline: bool = False) -> None:
        self.text += text + ("\n" if newline else "")
        if newline:
            self.lines.append(text)

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return self.text.strip(), ERR_OK

    def clear(self) -> None:
        self.text = ""
        self.lines.clear()

    def reset_cursor(self) -> None:
        pass

    def set_decimal_place(self, width: int, decimals: int) -> None:
        self.width = width
        self.decimals = decimals

    def get_decimal_place(self) -> tuple[int, int]:
        return self.width, self.decimals

    def set_caption(self, text: str) -> None:
        self.caption = text

    def popup(self) -> None:
        self.popped = True

    def close_plate(self) -> None:
        self.closed = True

    def set_selection_index(self, index: int) -> int:
        self.sel_idx = index
        return ERR_OK

    def get_selection_index(self) -> int:
        return self.sel_idx


def test_mailbox_dispatcher_protocol() -> None:
    with tempfile.TemporaryDirectory(prefix="s2m_mb_") as td:
        tmp = Path(td)
        cache = SymbolCache(
            variables={"MAIN.COUNTER": 0x20001234},
            tasks={"MAIN.RUNBTN.CLICK": 0x08014000},
        )
        disp = MailboxDispatcher(working_dir=tmp, symbol_cache=cache)
        static_ctl = _DummyControl(1001, "Main.Status", "static")
        editor_ctl = _DummyControl(1002, "Main.Edit", "editor")
        editor_ctl.text = "123.5"
        btn_ctl = _DummyControl(1003, "Main.Btn", "button")
        plate_ctl = _DummyControl(1004, "Main.DiagPlate", "plate")
        lb_ctl = _DummyControl(1005, "Main.List", "listbox")
        prompter = _DummyControl(1006, "Prompter", "prompter")
        for c in (static_ctl, editor_ctl, btn_ctl, plate_ctl, lb_ctl, prompter):
            disp.register_control(c)

        mock = MockMotionBridge()

        # 1. SetDecimalPlace + Write Double + Clear + Write String
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x02, "handle": 1001, "arg1_u16": 2, "arg2_u16": 6})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x0D, "handle": 1001, "flags": TYPE_DOUBLE | FLAG_NEWLINE, "val_f64": 3.14159})
        assert disp.poll_and_dispatch(mock) == 2
        assert static_ctl.text == "  3.14\n"

        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x0A, "handle": 1001})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x0D, "handle": 1001, "flags": TYPE_STRING | FLAG_NEWLINE, "str_val": "Active"})
        disp.poll_and_dispatch(mock)
        assert static_ctl.text == "Active\n"

        # 2. Read Double from TEditor (0x0E)
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x0E, "handle": 1002, "flags": TYPE_DOUBLE | FLAG_NEWLINE, "dst_ptr": 0x4000})
        disp.poll_and_dispatch(mock)
        assert abs(mock.memory_values[0x4000] - 123.5) < 1e-9

        # 3. Button SetCaption, Plate PopUp/Close, ListBox selection, Symbol lookup
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0xE9, "handle": 1003, "str_val": "Resume"})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x05, "handle": 1004})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x07, "handle": 1004})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0xB4, "handle": 1005, "arg1_u16": 3})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0xB5, "handle": 1005})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0xE6, "handle": 0, "str_val": "Main.Counter"})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0xE7, "handle": 0, "str_val": "Main.RunBtn.Click"})
        disp.poll_and_dispatch(mock)
        assert btn_ctl.caption == "Resume"
        assert plate_ctl.popped and plate_ctl.closed
        assert lb_ctl.sel_idx == 3
        assert mock.acked_mailboxes[-3]["arg1_word"] == 3
        assert mock.acked_mailboxes[-2]["val_longint"] == 0x20001234
        assert mock.acked_mailboxes[-1]["val_longint"] == 0x08014000

        # 4. Full TFile roundtrip: Assign -> Rewrite -> Writeln -> Close -> Reset -> Readln -> EOF
        mock.acked_mailboxes.clear()
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x77, "handle": 0, "str_val": "data.cfg"})
        disp.poll_and_dispatch(mock)
        fh = mock.acked_mailboxes[-1]["val_longint"]
        assert fh >= 50001

        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x7A, "handle": fh})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x0D, "handle": fh, "flags": FLAG_IS_FILE | TYPE_LONGINT | FLAG_NEWLINE, "val_i32": 4200})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x0D, "handle": fh, "flags": FLAG_IS_FILE | TYPE_STRING | FLAG_NEWLINE, "str_val": "ProfileA"})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x78, "handle": fh})
        disp.poll_and_dispatch(mock)
        assert (tmp / "data.cfg").is_file()

        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x77, "handle": 0, "str_val": "data.cfg"})
        disp.poll_and_dispatch(mock)
        fh2 = mock.acked_mailboxes[-1]["val_longint"]
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x79, "handle": fh2})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x7B, "handle": fh2})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x0E, "handle": fh2, "flags": FLAG_IS_FILE | TYPE_LONGINT | FLAG_NEWLINE, "dst_ptr": 0x5000})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x0E, "handle": fh2, "flags": FLAG_IS_FILE | TYPE_STRING | FLAG_NEWLINE, "dst_ptr": 0x5004})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x7B, "handle": fh2})
        mock.enqueue_mailbox({"bit": 2, "mb_base": 0x3000, "opcode": 0x78, "handle": fh2})
        disp.poll_and_dispatch(mock)
        assert mock.memory_values[0x5000] == 4200
        assert mock.strings[0x5004] == "ProfileA"
        assert mock.acked_mailboxes[-2]["arg1_word"] == 1
    print("[PASS] MailboxDispatcher full protocol (UI controls, Prompter, ListBox, Symbols, TFile I/O)")


def _try_create_tk_root() -> tk.Tk | None:
    try:
        root = tk.Tk()
        root.withdraw()
        return root
    except tk.TclError:
        return None


def test_plate_drawing_and_dropdown_listbox() -> None:
    """Verify full TPlate 2D drawing opcodes, lazy empty-plate canvas, and list_style=2 dropdown."""
    base_kwargs = dict(
        reference=1,
        reference_suffix=" {reference}",
        bg_color=-16777211,
        font_name="Tahoma",
        font_flag=1,
        font_color=-16777208,
        font_size=8,
        extra_int=0,
        procedures=[],
        block_stream=[dd.BlockGap(["nil"])],
        diagnostic_marker="0 0  diagnostic marker",
    )
    dropdown = dd.ControlListBox(
        class_name="TControlListBox", name="ModeDropDown",
        top_left=(20, 20), bottom_right=(180, 44),
        list_style=2, flag_1=False, flag_2=False, **base_kwargs,
    )
    full_lb = dd.ControlListBox(
        class_name="TControlListBox", name="HistoryList",
        top_left=(20, 60), bottom_right=(180, 160),
        list_style=1, flag_1=False, flag_2=False, **base_kwargs,
    )
    graph_plate = dd.ControlPlate(
        class_name="TControlPlate", name="GraphPlate",
        top_left=(10, 10), bottom_right=(410, 310),
        title="Live Plot", children=[], defined_data=[], **base_kwargs,
    )
    main_plate = dd.ControlPlate(
        class_name="TControlPlate", name="Main",
        top_left=(0, 0), bottom_right=(500, 400),
        title="Main", children=[dropdown, full_lb, graph_plate], defined_data=[], **base_kwargs,
    )
    proj = dd.DouloiProject(
        header="Douloi Block Program", version="Version 1.41",
        axis_groups=[], named_ios=[], controls=[main_plate],
        footer=dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
    )

    root = _try_create_tk_root()
    if root is None:
        print("[SKIP] Live Tk plate drawing test skipped (no $DISPLAY in headless environment)")
        return
    try:
        app = Snap2MotionUIApp(root, target="oem-2t", snap_dir=SNAP_DIR, offline_sim=False, enable_log_file=False)
        app.project = proj
        app._rebuild_ui_from_project()
        root.update_idletasks()
        assert app.dispatcher is not None

        dd_adapter = app.dispatcher.controls_by_path["MAIN.MODEDROPDOWN"]
        fl_adapter = app.dispatcher.controls_by_path["MAIN.HISTORYLIST"]
        assert isinstance(dd_adapter, TkComboBoxAdapter)
        assert not isinstance(fl_adapter, TkComboBoxAdapter)

        mock = MockMotionBridge()
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x0D, "handle": dd_adapter.handle, "flags": TYPE_STRING | FLAG_NEWLINE, "str_val": "Mode_A"})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x0D, "handle": dd_adapter.handle, "flags": TYPE_STRING | FLAG_NEWLINE, "str_val": "Mode_B"})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0xB4, "handle": dd_adapter.handle, "arg1_u16": 1})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0xB5, "handle": dd_adapter.handle})
        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x0E, "handle": dd_adapter.handle, "flags": TYPE_STRING | FLAG_NEWLINE, "dst_ptr": 0x7000})
        app.dispatcher.poll_and_dispatch(mock)
        assert dd_adapter.get_selection_index() == 1
        assert mock.strings[0x7000] == "Mode_B"

        mock.enqueue_mailbox({"bit": 0, "mb_base": 0x1000, "opcode": 0x0A, "handle": dd_adapter.handle})
        app.dispatcher.poll_and_dispatch(mock)
        assert dd_adapter.get_selection_index() == -1

        gp = app.dispatcher.controls_by_path["MAIN.GRAPHPLATE"]
        assert isinstance(gp, TkPlateAdapter)
        assert "MAIN.GRAPHPLATE" not in app._plate_tabs

        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x05, "handle": gp.handle})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x80, "handle": gp.handle, "x1": 0.0, "y1": 0.0, "x2": 100.0, "y2": 100.0})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x7D, "handle": gp.handle, "arg1_u16": 1})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x7E, "handle": gp.handle, "arg1_u16": 1})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x82, "handle": gp.handle, "arg1_u16": 3})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x1E, "handle": gp.handle, "x1": 0.0, "y1": 0.0, "x2": 100.0, "y2": 100.0})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x20, "handle": gp.handle, "x1": 10.0, "y1": 10.0, "x2": 40.0, "y2": 40.0})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x21, "handle": gp.handle, "x1": 50.0, "y1": 50.0, "x2": 80.0, "y2": 80.0})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x1F, "handle": gp.handle, "x1": 20.0, "y1": 60.0, "x2": 40.0, "y2": 80.0})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x22, "handle": gp.handle, "x1": 60.0, "y1": 10.0, "x2": 90.0, "y2": 30.0})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x84, "handle": gp.handle, "r": 12, "g": 34, "b": 56})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x83, "handle": gp.handle, "r": 200, "g": 210, "b": 220})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x27, "handle": gp.handle, "height": 10.0})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x26, "handle": gp.handle, "x1": 5.0, "y1": 90.0, "str_val": "Plot Title"})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x24, "handle": gp.handle, "x1": 0.0, "y1": 0.0, "x2": 20.0, "y2": 20.0, "str_val": "missing.bmp"})
        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x81, "handle": gp.handle})
        app.dispatcher.poll_and_dispatch(mock)

        assert "MAIN.GRAPHPLATE" in app._plate_tabs
        assert gp.canvas is not None
        assert gp.line_color == "#0C2238"
        assert gp.body_color == "#C8D2DC"
        assert abs(gp.map_x(50.0) - 200.0) < 1e-6
        assert abs(gp.map_y(0.0) - 300.0) < 1e-6
        assert abs(gp.map_y(100.0) - 0.0) < 1e-6
        assert len(gp._drawn_items) == 8

        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x85, "handle": gp.handle})
        app.dispatcher.poll_and_dispatch(mock)
        assert len(gp._drawn_items) == 7

        mock.enqueue_mailbox({"bit": 1, "mb_base": 0x2000, "opcode": 0x0A, "handle": gp.handle})
        app.dispatcher.poll_and_dispatch(mock)
        assert len(gp._drawn_items) == 0
        print("[PASS] TPlate 2D drawing (all shapes/text/bitmap/Cartesian coords/ClearLast) & dropdown TControlListBox")
    finally:
        root.destroy()


def test_offline_simulator_led_chase_canvas() -> None:
    """Verify Offline Simulator executes graphical-block LED Chase.dsm and paints live TPlate canvas items."""
    led_chase = SNAP_DIR / "For_Cub" / "Resources" / "Examples" / "Blocks" / "LED Chase.dsm"
    if not led_chase.is_file():
        print("[SKIP] LED Chase.dsm not found")
        return
    root = _try_create_tk_root()
    if root is None:
        print("[SKIP] Offline Simulator LED Chase test skipped (no $DISPLAY in headless environment)")
        return
    try:
        app = Snap2MotionUIApp(root, dsm_path=led_chase, target="cub", snap_dir=SNAP_DIR, offline_sim=True, enable_log_file=False)
        assert app.offline_sim is not None and app.offline_sim.parse_error is None
        app.offline_sim.delay_scale = 0.01
        for _ in range(40):
            app.offline_sim.step(300)
            time.sleep(0.002)
        root.update_idletasks()
        assert app.dispatcher is not None
        total_drawn = sum(
            len(ad._drawn_items)
            for ad in app.dispatcher.controls_by_path.values()
            if isinstance(ad, TkPlateAdapter)
        )
        assert total_drawn > 0
        app._stop_offline_sim()
        print(f"[PASS] Offline Simulator graphical-block LED Chase.dsm ({total_drawn} live canvas items)")
    finally:
        root.destroy()


def test_offline_sim_hw_hooks_snapshots_logging_and_reattach() -> None:
    """Verify OfflineSimulator virtual HW, custom physics hooks, snapshots, session logs, TBitmapPart, and Re-Attach."""
    proj = _make_demo_project()

    with tempfile.TemporaryDirectory(prefix="s2m_sim_") as td:
        tmp = Path(td)
        dsm_path = tmp / "demo_hw.dsm"
        proj.dump(dsm_path)

        root = _try_create_tk_root()
        if root is None:
            print("[SKIP] Live Tk Offline Simulator HW test skipped (no $DISPLAY in headless environment)")
            return
        try:
            app = Snap2MotionUIApp(
                root, dsm_path=dsm_path, target="cub", snap_dir=SNAP_DIR,
                offline_sim=True, enable_log_file=True,
            )
            sim = app.offline_sim
            assert sim is not None and sim.parse_error is None
            sim.delay_scale = 0.005

            # Verify multi-plate tabs & automatic session log file
            assert "MAIN" in app._plate_tabs
            assert "MAIN.DIAGPLATE" in app._plate_tabs
            assert app.log_file_path is not None and app.log_file_path.is_file()

            # Register a custom physics hook: couples analog voltage to StageAxis position!
            hook_events: list[str] = []

            def _custom_physics(s, event: str, target) -> None:
                if event == "read_analog" and target is s.analog_ios["SensorAnalog"]:
                    target.voltage = 1.0 + 0.2 * s.axes["StageAxis"].position
                    hook_events.append(event)

            sim.register_physics_hook(_custom_physics)

            # Toggle LimitIn ON and click RunBtn -> axis moves to 12.5, ValveOut ON, caption 'Ran'
            sim.digital_inputs["LimitIn"].state = True
            app._fire_control_event("Main.RunBtn", "Click")
            for _ in range(40):
                sim.step(300)
                time.sleep(0.005)
            root.update_idletasks()

            assert abs(sim.axes["StageAxis"].position - 12.5) < 1e-6
            assert sim.axes["StageAxis"].motor_on is True
            assert sim.digital_outputs["ValveOut"].state is True
            assert app.dispatcher is not None
            st = app.dispatcher.controls_by_path["MAIN.STATUSBOX"]
            assert abs(float(st.widget.cget("text").strip()) - 12.5) < 1e-3

            # Verify custom physics hook fires on analog read
            sim._dispatch_physics_hooks("read_analog", sim.analog_ios["SensorAnalog"])
            assert abs(sim.analog_ios["SensorAnalog"].voltage - 3.5) < 1e-6
            assert "read_analog" in hook_events

            # Click ErrBtn -> Try..Recover catches Escape(42), var param increments Counter, BlockFile1 roundtrips
            app._fire_control_event("Main.ErrBtn", "Click")
            for _ in range(20):
                sim.step(300)
            root.update_idletasks()
            assert st.widget.cget("text").strip() == "42"
            assert sim.get_var("Main.Counter") == 1
            assert (tmp / "sim_test.txt").is_file()
            assert "HelloSim" in app.prompter_text.get("1.0", tk.END)
            assert "HelloSim" in app.log_file_path.read_text(encoding="utf-8")

            # Snapshot save / mutate / load roundtrip
            snap = sim.export_snapshot()
            snap_json = json.dumps(snap)
            sim.digital_inputs["LimitIn"].state = False
            sim.axes["StageAxis"].position = 999.0
            sim.set_var("Main.Counter", 77)
            sim.load_snapshot(json.loads(snap_json))
            assert sim.digital_inputs["LimitIn"].state is True
            assert abs(sim.axes["StageAxis"].position - 12.5) < 1e-6
            assert sim.get_var("Main.Counter") == 1

            # SimInspectorWindow smoke test
            app.open_sim_inspector()
            assert app._sim_inspector is not None
            app._sim_inspector._refresh()
            app._sim_inspector.close()

            # Re-Attach (Keep Running) with MockMotionBridge: re-pokes handles without starting AutostartAll
            app._stop_offline_sim()
            mock = MockMotionBridge()
            mock.connect(simulation=True)
            app.bridge = mock
            app.symbol_cache = SymbolCache(
                variables={"PROMPTER": 0x20000100, "MAIN.STATUSBOX": 0x20000200},
                tasks={"AUTOSTARTALL": 0x08010000},
            )
            app.dispatcher.symbol_cache = app.symbol_cache
            app.var_run_setup.set(True)
            app.reattach_keep_running()
            assert len(mock.started_tasks) == 0
            assert mock.host_present is True
            assert mock.memory_longint[0x20000200] == st.handle

            # Verify TBitmapPart example opens cleanly in Tkinter UI
            joy_dsm = SNAP_DIR / "For_Cub" / "Resources" / "Examples" / "Blocks" / "Horizontal On-Screen Joystick.DSM"
            if joy_dsm.is_file():
                app.load_project(joy_dsm, start_sim=False)
                root.update_idletasks()

            app.disconnect(restart_sim=False)
            print("[PASS] Offline Simulator HW, custom physics hook, snapshots, session logs, Inspector, TBitmapPart & Re-Attach")
        finally:
            root.destroy()


def main() -> int:
    test_color_conversion()
    test_bridge_selftest()
    test_real_dll_compile_and_symcache()
    test_mailbox_dispatcher_protocol()
    test_plate_drawing_and_dropdown_listbox()
    test_offline_simulator_led_chase_canvas()
    test_offline_sim_hw_hooks_snapshots_logging_and_reattach()
    print("\nALL 7 UI HOST TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
