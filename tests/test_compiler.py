"""Verification suite for the Python Snap2Motion & Douloi Pascal Compiler."""
from __future__ import annotations
import struct
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from douloi_compiler import (
    DouloiCompiler,
    decrypt_byte,
    decrypt_enc_source,
    encrypt_byte,
    generate_project_pascal,
)
from douloi_compiler.arm_thumb2 import (
    encode_b_narrow,
    encode_bcc_narrow,
    encode_bl,
    encode_movt,
    encode_movw,
)

SNAP_DIR = Path(r"C:\Program Files (x86)\Snap2Motion")


def test_enc_cipher() -> None:
    for idx in range(512):
        b = idx & 0xFF
        assert decrypt_byte(encrypt_byte(b, idx), idx) == b
    enc_path = SNAP_DIR / "For_OEM-2T" / "Resources" / "Utility Programs" / "OEM2T_Responder.enc"
    if enc_path.is_file():
        dec = decrypt_enc_source(enc_path.read_text(encoding="latin-1"))
        assert "Slave Software" in dec
        assert "BinaryCommand" in dec
    print("[PASS] .enc cipher roundtrip & OEM2T_Responder.enc decryption")


def test_thumb2_encodings() -> None:
    assert encode_movw(0, 0x1234) == struct.pack("<HH", 0xF241, 0x2034)
    assert encode_movt(7, 0xABCD) == struct.pack("<HH", 0xF6CA, 0x37CD)
    assert encode_b_narrow(8) == struct.pack("<H", 0xE004)
    assert encode_bcc_narrow(0, 12) == struct.pack("<H", 0xD006)
    assert encode_bl(0) == struct.pack("<HH", 0xF000, 0xF800)
    print("[PASS] ARMv7E-M Thumb-2 bit-exact encodings")


def test_language_features() -> None:
    src = """
const Scale = 10;
type TPoint = record x, y: longint; end;
type TCounter = object
  Value: longint;
  Step: integer;
  procedure Init(v: longint; s: integer); forward;
  function Next: longint; forward;
  end;

var g_counter: TCounter;
var g_arr: array[1..5] of longint;
var g_pt: TPoint;
var g_flt: double;
var g_str: string[31];
var g_reg: longint; absolute $400FF010;

procedure TCounter.Init(v: longint; s: integer);
  begin
  Value := v;
  Step := s;
  end;

function TCounter.Next: longint;
  begin
  Value := Value + Step;
  Next := Value;
  end;

procedure RunTest;
  var i: longint;
  var acc: longint;
  var ok: boolean;
  begin
  g_counter.Init(100, 5);
  acc := 0;
  for i := 1 to 5 do
    begin
    g_arr[i] := g_counter.Next * Scale;
    acc += g_arr[i];
    end;
  loop 3 do
    acc++;
  g_flt := sqrt(abs(acc / 2.5));
  ok := (acc > 0) and (not false);
  if ok then
    g_pt.x := round(g_flt)
  else
    g_pt.x := 0;
  try
    begin
    g_str := "Hello";
    g_reg := acc;
    end
  recover
    acc := EscapeCode;
  end;
"""
    comp = DouloiCompiler(target="cub")
    comp.compile_source(src, "unit_test.pas")
    res = comp.finalize()
    assert res.sram_code_used > 100
    assert res.data_used > 40
    assert "RunTest" in res.symbol_tree
    assert "TCounter.Init" in res.assembly_listing
    assert "TCounter.Next" in res.assembly_listing
    assert "DoubleSqrtInternal" in res.assembly_listing
    assert "StringCopy" in res.assembly_listing
    assert "PushRecoverHandlerInternal" in res.assembly_listing
    print(f"[PASS] Full Douloi Pascal feature test (code={res.sram_code_used}B, data={res.data_used}B)")


def test_real_snap2motion_files() -> None:
    if not SNAP_DIR.is_dir():
        print("[SKIP] Snap2Motion directory not found")
        return

    cases = [
        ("For_Cub/standard.inc", "cub", False),
        ("For_OEM-2T/standard.inc", "oem-2t-512", True),
        ("For_IMC/standard.inc", "imc", False),
        ("For_MMC/standard.inc", "mmc", False),
        ("For_MAC/standard.inc", "cub", False),
    ]
    for rel, tgt, flash in cases:
        p = SNAP_DIR / rel
        comp = DouloiCompiler(target=tgt, search_dirs=[p.parent])
        prof = comp.profile
        pre = f"const {prof.controller_const}={prof.controller_const_val};\n"
        if flash:
            pre = "var CompileToFlash:boolean;\n" + pre
        comp.compile_source(pre, "<preamble>")
        comp.compile_file(p)
        res = comp.finalize()
        assert res.sram_code_used > 5000
        print(f"[PASS] {rel} ({tgt}, flash={flash}): sram={res.sram_code_used}B flash={res.flash_code_used}B data={res.data_used}B")

    # End-to-end DSM project test using dsm_decompiler.py
    sys.path.insert(0, str(SNAP_DIR))
    import dsm_decompiler
    for dsm_rel in (
        "For_Cub/Resources/Examples/Blocks/LED Chase.dsm",
        "For_Cub/Resources/Software Packages/Green LED.dsm",
        "For_Cub/Resources/Software Packages/Red LED.dsm",
    ):
        proj = dsm_decompiler.DouloiProject.load(SNAP_DIR / dsm_rel)
        gen = generate_project_pascal(proj, target="cub")
        comp = DouloiCompiler(target="cub", search_dirs=[SNAP_DIR / "For_Cub"])
        comp.compile_source(gen.standard_aut, "standard.aut")
        comp.compile_source(gen.source_aut, "source.aut")
        res = comp.finalize()
        assert res.sram_code_used > 15000
        print(f"[PASS] DSM end-to-end {Path(dsm_rel).name}: sram={res.sram_code_used}B data={res.data_used}B labels={len(res.label_addresses)}")


def test_snap2motion_quirk_warnings() -> None:
    """Verify Snap2Motion / MotionLib32.dll ARM quirk warnings fire accurately without false positives."""
    # 1. Positive triggers: all 6 quirk warnings
    quirky_src = """
    type TItem = object
      Val: longint;
      procedure Ping;
        begin
        Val := Val + 1;
        end;
      end;

    type TBoolArr = array[0..4] of boolean;

    type TContainer = object
      Slots: array[0..4] of TItem;
      Nums: array[0..4] of longint;
      procedure Update(Idx: longint);
        begin
        Nums[Idx] := 1;
        Slots[Idx].Ping;
        Nums[9] := 2;
        end;
      end;

    var AnonArr: array[0..4] of boolean;
    var NamedArr: TBoolArr;
    var BadDouble: double;

    procedure TakesNamedVarArr(var A: TBoolArr);
      begin
      A[0] := true;
      end;

    procedure TakesLongVar(var X: longint);
      begin
      X := 1;
      end;

    function ReturnsStr: string;
      begin
      end;

    procedure BadIsr(X: longint); interrupt;
      begin
      end;

    procedure Caller;
      begin
      TakesNamedVarArr(AnonArr);
      TakesNamedVarArr(NamedArr);
      TakesLongVar(BadDouble);
      end;
    """
    comp = DouloiCompiler(target="oem-2t")
    comp.compile_source(quirky_src, "quirks.pas")
    res = comp.finalize()
    joined = "\n".join(res.warnings)
    assert "Error 31034" in joined, f"Missing Error 31034 warning: {res.warnings}"
    assert "Unexpected Area" in joined, f"Missing Unexpected Area warning: {res.warnings}"
    assert "outside declared bounds [0..4]" in joined, f"Missing bounds warning: {res.warnings}"
    assert "strict type-identity check" in joined, f"Missing VAR array identity warning: {res.warnings}"
    assert "returns a string" in joined, f"Missing string return warning: {res.warnings}"
    assert "Interrupt handler" in joined, f"Missing interrupt handler warning: {res.warnings}"
    assert "triggers type mismatch" in joined, f"Missing scalar VAR mismatch warning: {res.warnings}"
    # Matching named VAR array (`NamedArr`) must NOT trigger a second strict-identity warning
    assert sum(1 for w in res.warnings if "strict type-identity check" in w) == 1

    # 2. Negative checks: singleton plate arrays & built-in Axis[i] must produce ZERO quirk warnings
    clean_src = """
    type TBoolArr = array[0..4] of boolean;
    var NamedArr: TBoolArr;
    var Plate: object
      Buf: array[0..4] of longint;
      procedure Fill(Idx: longint);
        begin
        Buf[Idx] := 42;
        Axis[Idx].SetMotor(off);
        end;
      end;
    procedure TakesNamed(var A: TBoolArr);
      begin
      A[0] := false;
      end;
    procedure Run;
      begin
      Plate.Fill(1);
      TakesNamed(NamedArr);
      end;
    """
    comp2 = DouloiCompiler(target="oem-2t")
    comp2.compile_source(clean_src, "clean.pas")
    res2 = comp2.finalize()
    quirk_warns = [w for w in res2.warnings if "[Snap2Motion quirk]" in w]
    assert not quirk_warns, f"Unexpected false-positive quirk warnings: {quirk_warns}"
    print(f"[PASS] Snap2Motion quirk warnings ({len(res.warnings)} expected, 0 false positives)")


def test_dsm_decompiler_validation():
    """Verify dsm_decompiler.py format + Douloi Pascal validator, auto-fixer, and JSON<->DSM roundtrip."""
    import tempfile
    import dsm_decompiler as dd

    base_ctrl = dict(
        reference=0,
        reference_suffix=" {reference}",
        bg_color=-16777211,
        font_name="Tahoma",
        font_flag=1,
        font_color=-16777208,
        font_size=8,
        extra_int=0,
        procedures=[],
        block_stream=[dd.BlockGap(values=["0"])],       # Broken: '0' instead of 'nil'
        diagnostic_marker="bad marker",                  # Broken: missing '  diagnostic marker'
    )
    btn = dd.ControlButton(
        class_name="TControlButton",
        name="Btn1",
        top_left=(10, 10),
        bottom_right=(100, 40),
        caption="Go",
        **base_ctrl,
    )
    stale_proc = dd.UserCodeBlock(
        class_name="TUserProcedure",
        reference=0,
        reference_suffix="",                             # Broken: missing {reference}
        pre_flag=True,
        source_code="procedure Do_Work;\r\n  begin\r\n  end;",
        post_flag=True,
        type_code_block="function",                      # Stale metadata
        defined_name="OldName",                          # Stale metadata
    )
    main_plate = dd.ControlPlate(
        class_name="TControlPlate",
        name="Main",
        top_left=(0, 0),
        bottom_right=(300, 200),
        title="Main",
        children=[btn],
        defined_data=[stale_proc],
        declared_child_count=5,                          # Broken: 5 != 1 (would cause NextStorableInFile crash!)
        **{**base_ctrl, "block_stream": []},             # Broken: empty block_stream
    )
    proj = dd.DouloiProject(
        header="Douloi Block Program",
        version="Version 1.41",
        axis_groups=[],
        named_ios=[],
        controls=[main_plate],
        footer=dd.ProjectFooter(2, 1000, False, 99, [], 1, ""),  # Broken: num_defines=99 != 0
    )

    # 1. With auto_fix=False, all auto-fixable issues must be reported as errors with How-to-fix hints
    rep_nofix = proj.validate(auto_fix=False)
    err_codes = {e.code for e in rep_nofix.errors}
    assert "CHILD_COUNT_MISMATCH" in err_codes
    assert "INVALID_BLOCK_GAP" in err_codes
    assert "EMPTY_BLOCK_STREAM" in err_codes
    assert "INVALID_DIAGNOSTIC_MARKER" in err_codes
    assert "FOOTER_DEFINE_COUNT_MISMATCH" in err_codes
    assert "CR_IN_SOURCE_CODE" in err_codes
    assert "DEFINED_NAME_MISMATCH" in err_codes
    assert all(e.hint for e in rep_nofix.errors)

    # 2. With auto_fix=True, dump() repairs everything and passes strict roundtrip parse
    with tempfile.TemporaryDirectory() as td:
        out_dsm = Path(td) / "repaired.dsm"
        rep_fix = proj.dump(out_dsm, validate=True, auto_fix=True, verify_roundtrip=True)
        assert rep_fix is not None and rep_fix.ok
        assert len(rep_fix.fixed) >= 7
        reloaded = dd.DouloiProject.load(out_dsm, strict=True)
        assert reloaded.controls[0].declared_child_count == 1
        assert reloaded.controls[0].children[0].block_stream[0].values == ["nil"]
        assert reloaded.controls[0].defined_data[0].defined_name == "Do_Work"

    # 3. Unfixable hard errors: orphan forward, param mismatch, unbalanced begin, duplicate control, dangling ref, string quirk
    bad_blocks = [
        dd.UserCodeBlock("TUserProcedure", 0, " {reference}", True, "procedure OrphanFwd; forward;", True),
        dd.UserCodeBlock("TUserProcedure", 0, " {reference}", True, "procedure BadSig(a: longint); forward;", True),
        dd.UserCodeBlock("TUserProcedure", 0, " {reference}", True, "procedure BadSig(a: longint; b: longint);\n  begin\n  end;", True),
        dd.UserCodeBlock("TUserProcedure", 0, " {reference}", True, "procedure Unclosed(s: string[40]);\n  begin\n  Main.DeletedEditor.Clear;", True),
    ]
    bad_plate = dd.ControlPlate(
        class_name="TControlPlate",
        name="Main",
        top_left=(0, 0),
        bottom_right=(300, 200),
        title="Main",
        children=[
            dd.ControlButton("TControlButton", 0, " {reference}", "DupBtn", (0, 0), (50, 20), 0, "Tahoma", 1, 0, 8, 0, [], [dd.BlockGap(["nil"])], "0 0  diagnostic marker", "A", False),
            dd.ControlButton("TControlButton", 0, " {reference}", "DupBtn", (60, 0), (110, 20), 0, "Tahoma", 1, 0, 8, 0, [], [dd.BlockGap(["nil"])], "0 0  diagnostic marker", "B", False),
        ],
        defined_data=bad_blocks,
        declared_child_count=2,
        reference=0, reference_suffix=" {reference}", bg_color=-16777211, font_name="Tahoma",
        font_flag=1, font_color=0, font_size=8, extra_int=0, procedures=[],
        block_stream=[dd.BlockGap(["nil"])], diagnostic_marker="0 0  diagnostic marker",
    )
    bad_proj = dd.DouloiProject(
        header="Douloi Block Program",
        version="Version 1.41",
        axis_groups=[dd.AxisGroup(0, " {reference}", "BadAx", [1, 2], 1.0, 1.0, 1.0, False, 1.0, 0, False)],
        named_ios=[],
        controls=[bad_plate],
        footer=dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
    )
    bad_rep = bad_proj.validate(auto_fix=True, strict_refs=True)
    bad_codes = {e.code for e in bad_rep.errors}
    warn_codes = {w.code for w in bad_rep.warnings}
    assert "ORPHAN_FORWARD_DECL" in bad_codes
    assert "FORWARD_PARAM_MISMATCH" in bad_codes
    assert "UNCLOSED_BLOCK" in bad_codes
    assert "DUPLICATE_CHILD_CONTROL" in bad_codes
    assert "INVALID_AXIS_PARAMS" in bad_codes
    assert "DANGLING_MEMBER_REF" in bad_codes
    assert "SNAP_STRING_PARAM_QUIRK" in warn_codes
    try:
        bad_proj.dumps(validate=True)
        assert False, "Expected DSMValidationError on unfixable project"
    except dd.DSMValidationError as exc:
        assert "How to fix:" in str(exc)

    # 3b. Axis collision & unmapped I/O validator warnings + distributed TDistributedT1Axis codegen
    from douloi_compiler.project_codegen import generate_source_aut
    hw_proj = dd.DouloiProject(
        header="Douloi Block Program",
        version="Version 1.41",
        axis_groups=[
            dd.AxisGroup(0, " {reference}", "LocalAx1", [1, 0, 1, 1, 1, 1, 1, 1], 10.0, 50.0, 50.0, False, 4000.0, 256, False),
            dd.AxisGroup(0, " {reference}", "CollideAx", [1, 0, 1, 1, 1, 1, 1, 1], 10.0, 50.0, 50.0, False, 568.89, 256, False),
        ],
        named_ios=[
            dd.NamedIO(0, " {reference}", "UnmappedIn", 0, 1, 0, True, 0, "   {persistent index}"),
            dd.NamedIO(0, " {reference}", "MappedIn", 16, 1, 1, True, 0, "   {persistent index}"),
        ],
        controls=[
            dd.ControlPlate(
                class_name="TControlPlate", reference=0, reference_suffix=" {reference}",
                name="Main", top_left=(0, 0), bottom_right=(100, 100),
                bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=0,
                font_size=8, extra_int=0, procedures=[], block_stream=[dd.BlockGap(["nil"])],
                diagnostic_marker="0 0  diagnostic marker", title="Main",
                children=[], declared_child_count=0, defined_data=[],
            )
        ],
        footer=dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
    )
    hw_rep = hw_proj.validate(auto_fix=False)
    hw_warns = [w for w in hw_rep.warnings]
    assert sum(1 for w in hw_warns if w.code == "AXIS_GROUP_COLLISION") == 1, hw_warns
    assert sum(1 for w in hw_warns if w.code == "UNMAPPED_NAMED_IO" and "UnmappedIn" in w.location) == 1, hw_warns
    assert not any(w.code == "UNMAPPED_NAMED_IO" and "MappedIn" in w.location for w in hw_warns), hw_warns

    # Move CollideAx -> Responder1 axis 1 and map UnmappedIn -> channel 2: zero warnings & proper distributed codegen
    hw_proj.axis_groups[1].name = "RemoteAx"
    hw_proj.axis_groups[1].int_params[1] = 1
    hw_proj.named_ios[0].param_1 = 16
    hw_proj.named_ios[0].channel = 2
    hw_rep_ok = hw_proj.validate(auto_fix=False)
    assert not any(w.code in ("AXIS_GROUP_COLLISION", "UNMAPPED_NAMED_IO") for w in hw_rep_ok.warnings), hw_rep_ok.warnings
    src_aut = generate_source_aut(hw_proj)
    assert "var Responder1:TDistributedController;" in src_aut
    assert "var RemoteAx:TDistributedT1Axis;" in src_aut
    assert src_aut.count("var Responder1:TDistributedController;") == 1
    assert "  RemoteAx.Initialize(Responder1,1);" in src_aut
    assert "  RemoteAx.SetMicrostepsPerStep(256);" in src_aut
    assert "  SetMicrostepsPerStep(LocalAx1,256);" in src_aut

    # 4. Multi-plate synthetic JSON <-> DSM roundtrip with auto-fixed child count
    with tempfile.TemporaryDirectory(prefix="s2m_rt_") as td:
        j_path = Path(td) / "demo.json"
        d_path = Path(td) / "demo_rt.dsm"
        child_btn = dd.ControlButton(
            "TControlButton", 0, " {reference}", "UnusedBtn",
            (10, 10), (90, 40), -16777211, "Tahoma", 1, -16777208, 8, 0,
            [], [dd.BlockGap(["nil"])], "0 0  diagnostic marker", "Unused", False,
        )
        sub_plate = dd.ControlPlate(
            class_name="TControlPlate", reference=0, reference_suffix=" {reference}",
            name="SubPlate", top_left=(10, 50), bottom_right=(210, 180),
            bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
            font_size=8, extra_int=0, procedures=[], block_stream=[dd.BlockGap(["nil"])],
            diagnostic_marker="0 0  diagnostic marker", title="Sub",
            children=[], declared_child_count=0,
            defined_data=[
                dd.UserCodeBlock("TUserProcedure", 0, " {reference}", True, "procedure Ping;\n  begin\n  end;", True, "procedure", "Ping"),
            ],
        )
        demo_main = dd.ControlPlate(
            class_name="TControlPlate", reference=0, reference_suffix=" {reference}",
            name="Main", top_left=(0, 0), bottom_right=(400, 300),
            bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
            font_size=8, extra_int=0, procedures=[], block_stream=[dd.BlockGap(["nil"])],
            diagnostic_marker="0 0  diagnostic marker", title="Main",
            children=[sub_plate, child_btn], declared_child_count=2,
            defined_data=[],
        )
        demo_proj = dd.DouloiProject(
            header="Douloi Block Program", version="Version 1.41",
            axis_groups=[], named_ios=[], controls=[demo_main],
            footer=dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
        )
        demo_proj.dump_json(j_path, validate=True, auto_fix=False)
        lp2 = dd.DouloiProject.load_json(j_path)
        # Simulate deleting an unused control from JSON without updating declared_child_count
        lp2.controls[0].children.pop()
        rep_rt = lp2.dump(d_path, validate=True, auto_fix=True, verify_roundtrip=True)
        assert rep_rt is not None and any(f.code == "CHILD_COUNT_MISMATCH" for f in rep_rt.fixed)
        reloaded_rt = dd.DouloiProject.load(d_path, strict=True)
        assert reloaded_rt.controls[0].declared_child_count == len(reloaded_rt.controls[0].children)

    print("[PASS] DSM decompiler validator, auto-fixer & JSON<->DSM roundtrip checks")


def test_split_merge_and_new_classes() -> None:
    """Test TBlock_OnEvent, TBitmapPart, --split/--merge workspace editing, verify_project.py & s2m CLI."""
    import tempfile
    import dsm_decompiler as dd
    import s2m
    from verify_project import verify_project

    examples = [
        SNAP_DIR / "For_Cub" / "Resources" / "Examples" / "Blocks" / "Button Joystick of One Motor using Block OnEvents.DSM",
        SNAP_DIR / "For_Cub" / "Resources" / "Examples" / "Blocks" / "Horizontal On-Screen Joystick.DSM",
        SNAP_DIR / "For_MMC" / "Resources" / "Utility Programs" / "MMC_Responder.dsm",
        SNAP_DIR / "For_MMC" / "Resources" / "Software Packages" / "Modbus Communication" / "Modbus RTU Serial Communication for OEM-2T and MMC.DSM",
    ]
    for ex in examples:
        if not ex.is_file():
            continue
        raw = ex.read_bytes()
        proj = dd.DouloiProject.load(ex, strict=True)
        dumped = proj.dumps(validate=False, verify_roundtrip=True).encode("latin-1")
        assert raw == dumped, f"Byte-exact roundtrip mismatch on {ex.name}"
        proj_json = dd.DouloiProject.from_json(proj.to_json())
        assert proj_json.dumps(validate=False, verify_roundtrip=True).encode("latin-1") == raw
        if ex.name in ("Button Joystick of One Motor using Block OnEvents.DSM", "Horizontal On-Screen Joystick.DSM"):
            rep = proj.validate(auto_fix=False)
            assert rep.ok, f"Validation failed on {ex.name}: {rep.format()}"
        else:
            # Verify parsed TControlListBox records round-trip with expected tail fields
            def _find_lbs(ctrls):
                out = []
                for c in ctrls:
                    if isinstance(c, dd.ControlListBox):
                        out.append(c)
                    elif isinstance(c, dd.ControlPlate):
                        out.extend(_find_lbs(c.children))
                return out
            lbs = _find_lbs(proj.controls)
            assert lbs and all((lb.list_style, lb.flag_1, lb.flag_2) == (1, False, True) for lb in lbs)

    # Verify ControlListBox defaults (list_style=1, flag_1=False, flag_2=True) and strict validation
    lb_default = dd.ControlListBox(
        class_name="TControlListBox", reference=0, reference_suffix=" {reference}",
        name="LogList", top_left=(10, 10), bottom_right=(160, 110),
        bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
        font_size=8, extra_int=0, procedures=[], block_stream=[dd.BlockGap(["nil"])],
        diagnostic_marker="0 0  diagnostic marker",
    )
    assert (lb_default.list_style, lb_default.flag_1, lb_default.flag_2) == (1, False, True)
    lb_parsed = dd.ControlListBox.parse(dd.LineReader("\n".join(lb_default.to_lines())))
    assert isinstance(lb_parsed, dd.ControlListBox)
    assert lb_parsed.to_lines() == lb_default.to_lines()
    lb_bad = dd.ControlListBox(
        class_name="TControlListBox", reference=0, reference_suffix=" {reference}",
        name="BadList", top_left=(10, 10), bottom_right=(160, 110),
        bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
        font_size=8, extra_int=0, procedures=[], block_stream=[dd.BlockGap(["nil"])],
        diagnostic_marker="0 0  diagnostic marker", list_style=0,
    )
    lb_plate = dd.ControlPlate(
        class_name="TControlPlate", reference=0, reference_suffix=" {reference}",
        name="Main", top_left=(0, 0), bottom_right=(200, 200),
        bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
        font_size=8, extra_int=0, procedures=[], block_stream=[dd.BlockGap(["nil"])],
        diagnostic_marker="0 0  diagnostic marker", title="Main",
        children=[lb_bad], declared_child_count=1, defined_data=[],
    )
    lb_bad_rep = dd.DouloiProject(
        "Douloi Block Program", "Version 1.41", [], [], [lb_plate],
        dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
    ).validate(auto_fix=False)
    assert any(e.code == "INVALID_LIST_STYLE" for e in lb_bad_rep.errors)

    # Split / edit .pas / merge roundtrip + verify_project + s2m CLI on a self-contained multi-plate .DSM
    with tempfile.TemporaryDirectory(prefix="s2m_ws_") as td:
        tmp = Path(td)
        dsm_in = tmp / "sample_app.dsm"
        ws = tmp / "sample_ws"
        merged_dsm = tmp / "sample_merged.dsm"
        edited_dsm = tmp / "sample_edited.dsm"

        sub = dd.ControlPlate(
            class_name="TControlPlate", reference=0, reference_suffix=" {reference}",
            name="MotorPanel", top_left=(10, 10), bottom_right=(260, 180),
            bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
            font_size=8, extra_int=0, procedures=[], block_stream=[dd.BlockGap(["nil"])],
            diagnostic_marker="0 0  diagnostic marker", title="Motor Panel",
            children=[
                dd.ControlButton(
                    "TControlButton", 0, " {reference}", "GoBtn",
                    (20, 20), (120, 55), -16777211, "Tahoma", 1, -16777208, 8, 0,
                    [dd.UserCodeBlock("TUserProcedure", 0, " {reference}", False, "procedure Click;\n  begin\n  Main.MotorPanel.StepOnce;\n  end;", True, "procedure", "Click")],
                    [dd.BlockGap(["nil"])], "0 0  diagnostic marker", "Go", False,
                ),
            ],
            declared_child_count=1,
            defined_data=[
                dd.UserVariable("TUserVariable", 0, " {reference}", True, "StepCount", "longint", False, "0", 1, 0),
                dd.UserCodeBlock("TUserProcedure", 0, " {reference}", True, "procedure StepOnce;\n  begin\n  StepCount := StepCount + 1;\n  end;", True, "procedure", "StepOnce"),
            ],
        )
        root_plate = dd.ControlPlate(
            class_name="TControlPlate", reference=0, reference_suffix=" {reference}",
            name="Main", top_left=(0, 0), bottom_right=(320, 240),
            bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
            font_size=8, extra_int=0,
            procedures=[
                dd.UserCodeBlock("TUserProcedure", 0, " {reference}", False, "procedure Setup;\n  begin\n  end;", True, "procedure", "Setup"),
            ],
            block_stream=[dd.BlockGap(["nil"])],
            diagnostic_marker="0 0  diagnostic marker", title="Main",
            children=[sub], declared_child_count=1, defined_data=[],
        )
        sample_proj = dd.DouloiProject(
            header="Douloi Block Program", version="Version 1.41",
            axis_groups=[], named_ios=[], controls=[root_plate],
            footer=dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
        )
        sample_proj.dump(dsm_in, validate=True, auto_fix=False, verify_roundtrip=True)
        orig_bytes = dsm_in.read_bytes()

        # Test unified s2m CLI: split -> check -> merge
        assert s2m.main(["split", str(dsm_in), str(ws)]) == 0
        assert (ws / "project.json").is_file()
        assert (ws / "code" / "Main.MotorPanel.pas").is_file()
        assert s2m.main(["check", str(ws), "--strict"]) == 0
        assert s2m.main(["merge", str(ws), str(merged_dsm)]) == 0
        assert merged_dsm.read_bytes() == orig_bytes

        # Edit a .pas file, merge back, and verify the edited code persisted & passes strict checks
        panel_pas = ws / "code" / "Main.MotorPanel.pas"
        txt = panel_pas.read_text(encoding="utf-8")
        panel_pas.write_text(txt.replace("StepCount + 1;", "StepCount + 2; {edited}"), encoding="utf-8")
        assert s2m.main(["merge", str(ws), str(edited_dsm), "--strict"]) == 0
        assert b"{edited}" in edited_dsm.read_bytes()

        # Pre-flight verify_project() on both .dsm and split workspace directory
        ok_dsm, stages_dsm = verify_project(dsm_in, target="cub", strict=True, skip_dll=True)
        assert ok_dsm and all(s.status in ("PASS", "SKIP") for s in stages_dsm)
        ok_ws, stages_ws = verify_project(ws, target="cub", strict=True, skip_dll=True)
        assert ok_ws and all(s.status in ("PASS", "SKIP") for s in stages_ws)

    print("[PASS] TBlock_OnEvent, TBitmapPart, --split/--merge workspace, verify_project & s2m CLI")


def test_dsm_trimmer() -> None:
    """Test heuristic .DSM trimmer (empty stubs, DCE, dead vars/consts, call-pair factoring, CLI)."""
    import tempfile
    import dsm_decompiler as dd
    import s2m

    base = dict(
        reference=0, reference_suffix=" {reference}",
        bg_color=-16777211, font_name="Tahoma", font_flag=1, font_color=-16777208,
        font_size=8, extra_int=0, block_stream=[dd.BlockGap(["nil"])],
        diagnostic_marker="0 0  diagnostic marker",
    )
    mk_proc = lambda nm, src, cls="TUserProcedure": dd.UserCodeBlock(
        cls, 0, " {reference}", True, src, True,
        "function" if cls == "TUserFunction" else "procedure", nm,
    )
    mk_var = lambda nm, vt="longint", arr=False, init="10": dd.UserVariable(
        "TUserVariable", 0, " {reference}", True, nm, vt, arr, init, 0 if arr else 1, 0,
    )

    go_btn = dd.ControlButton(
        class_name="TControlButton", name="GoBtn",
        top_left=(10, 10), bottom_right=(100, 40),
        procedures=[
            mk_proc("Click", "procedure Click;\n  begin\n  Main.Sub.LoadCfg;\n  Main.Sub.LiveWork;\n  end;"),
            mk_proc("MouseDown", "procedure MouseDown;\n  begin\n  {your program goes here}\n  end;"),
            mk_proc("MouseUp", "procedure MouseUp;\n  begin\n  end;"),
        ],
        caption="Go", checked_flag=False, **base,
    )
    sub_plate = dd.ControlPlate(
        class_name="TControlPlate", name="Sub",
        top_left=(10, 50), bottom_right=(250, 200), title="Sub",
        procedures=[
            mk_proc("Setup", "procedure Setup;\n  begin\n  end;"),
            mk_proc("CanClose", "function CanClose:boolean;\n  begin\n  end;", cls="TUserFunction"),
        ],
        children=[go_btn], declared_child_count=1,
        defined_data=[
            dd.UserConstant("TUserConstant", 0, " {reference}", True, "ArrMax", "4"),
            dd.UserConstant("TUserConstant", 0, " {reference}", True, "UnusedConst", "99"),
            mk_var("V1", "double"), mk_var("V2", "double"), mk_var("V3", "double"),
            mk_var("V4", "double"), mk_var("V5", "double"), mk_var("V6", "double"),
            mk_var("Buf", "longint", arr=True, init="ArrMax"),
            mk_var("DeadVar1", "double"),
            mk_var("DeadVar2", "longint"),
            mk_proc("LiveHelper", "procedure LiveHelper;\n  begin\n  Buf[0]:=1;\n  Delay(round(250));\n  end;"),
            mk_proc("LiveWork", "procedure LiveWork;\n  begin\n  {user comment}\n  {$IFDEF ct_Cub}\n  LiveHelper;\n  {$ENDIF}\n  LiveHelper;\n  end;"),
            mk_proc("LoadCfg", (
                "procedure LoadCfg;\n  begin\n"
                "  V1:=FileReadDouble(BlockFile1);\n  FileAdvanceToNextLine(BlockFile1);\n"
                "  V2:=FileReadDouble(BlockFile1);\n  FileAdvanceToNextLine(BlockFile1);\n"
                "  V3:=FileReadDouble(BlockFile1);\n  FileAdvanceToNextLine(BlockFile1);\n"
                "  V4:=FileReadDouble(BlockFile1);\n  FileAdvanceToNextLine(BlockFile1);\n"
                "  V5:=FileReadDouble(BlockFile1);\n  FileAdvanceToNextLine(BlockFile1);\n"
                "  V6:=FileReadDouble(BlockFile1);\n  FileAdvanceToNextLine(BlockFile1);\n"
                "  end;"
            )),
            mk_proc("DeadTransitiveLeaf", "procedure DeadTransitiveLeaf;\n  begin\n  DeadVar2:=42;\n  end;"),
            mk_proc("DeadTop", "procedure DeadTop;\n  begin\n  DeadTransitiveLeaf;\n  end;"),
            mk_proc("KeptByUser", "procedure KeptByUser;\n  begin\n  V1:=0;\n  end;"),
        ],
        **base,
    )
    main_plate = dd.ControlPlate(
        class_name="TControlPlate", name="Main",
        top_left=(0, 0), bottom_right=(300, 260), title="Main",
        procedures=[
            mk_proc("Setup", "procedure Setup;\n  begin\n  end;"),
            mk_proc("CanClose", "function CanClose:boolean;\n  begin\n  end;", cls="TUserFunction"),
        ],
        children=[sub_plate], declared_child_count=1,
        defined_data=[
            # Duplicate name of Main.Sub.LoadCfg on Main — must be pruned because only Main.Sub.LoadCfg is called!
            mk_proc("LoadCfg", "procedure LoadCfg;\n  begin\n  end;"),
        ],
        **base,
    )
    proj = dd.DouloiProject(
        "Douloi Block Program", "Version 1.41", [], [], [main_plate],
        dd.ProjectFooter(2, 1000, False, 0, [], 1, ""),
    )

    with tempfile.TemporaryDirectory(prefix="s2m_trim_") as td:
        in_dsm = Path(td) / "demo.dsm"
        out_dsm = Path(td) / "demo_slim.dsm"
        proj.dump(in_dsm, validate=True, auto_fix=False, verify_roundtrip=True)

        # Run via unified s2m CLI with --target cub, --aggressive, and --keep
        rc = s2m.main([
            "trim", str(in_dsm), str(out_dsm),
            "--target", "cub", "--aggressive", "--keep", "KeptByUser", "--strict",
        ])
        assert rc == 0 and out_dsm.is_file()

        slim = dd.DouloiProject.load(out_dsm, strict=True)
        vrep = slim.validate(auto_fix=False, strict_refs=True)
        assert vrep.ok, vrep.format()

        slim_main = slim.controls[0]
        slim_sub = slim_main.children[0]
        slim_btn = slim_sub.children[0]

        # 1. Empty button stubs removed, Click kept; plate Setup/CanClose kept
        assert [p.defined_name for p in slim_btn.procedures] == ["Click"]
        assert {p.defined_name for p in slim_sub.procedures} == {"Setup", "CanClose"}

        # 2. Dead procs (including duplicate Main.LoadCfg & transitive DeadTop -> DeadTransitiveLeaf) removed;
        #    live procs & --keep KeptByUser preserved; _TrimRead1 helper synthesized
        main_pnames = {d.defined_name for d in slim_main.defined_data if isinstance(d, dd.UserCodeBlock)}
        sub_pnames = {d.defined_name for d in slim_sub.defined_data if isinstance(d, dd.UserCodeBlock)}
        assert "LoadCfg" not in main_pnames
        assert {"LiveHelper", "LiveWork", "LoadCfg", "KeptByUser", "_TrimRead1"}.issubset(sub_pnames)
        assert "DeadTop" not in sub_pnames and "DeadTransitiveLeaf" not in sub_pnames

        # 3. Dead vars & aggressive dead const removed; live vars & array-bound ArrMax preserved
        sub_vnames = {d.name for d in slim_sub.defined_data if isinstance(d, dd.UserVariable)}
        sub_cnames = {d.name for d in slim_sub.defined_data if isinstance(d, dd.UserConstant)}
        assert "DeadVar1" not in sub_vnames and "DeadVar2" not in sub_vnames
        assert {"V1", "V6", "Buf"}.issubset(sub_vnames)
        assert "ArrMax" in sub_cnames and "UnusedConst" not in sub_cnames

        # 4. Delay(round(250)) simplified; {$IFDEF} directive preserved while {user comment} stripped
        live_helper = next(d for d in slim_sub.defined_data if getattr(d, "defined_name", "") == "LiveHelper")
        live_work = next(d for d in slim_sub.defined_data if getattr(d, "defined_name", "") == "LiveWork")
        assert "Delay(250);" in live_helper.source_code
        assert "{$IFDEF ct_Cub}" in live_work.source_code and "{user comment}" not in live_work.source_code

        # 5. Compiled binary actually shrank in both SRAM code and Data RAM
        sz_before = dd.measure_compiled_size(dd.DouloiProject.load(in_dsm), target="cub", compile_to_flash=False)
        sz_after = dd.measure_compiled_size(slim, target="cub", compile_to_flash=False)
        assert sz_after.sram_code_used < sz_before.sram_code_used
        assert sz_after.data_used < sz_before.data_used

        # 6. Also verify direct `python dsm_decompiler.py ... --trim` invocation (__main__ path)
        import subprocess
        out_cli = Path(td) / "demo_cli.dsm"
        res = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent.parent / "dsm_decompiler.py"),
             str(in_dsm), str(out_cli), "--trim", "--strict"],
            capture_output=True, text=True, check=False,
        )
        assert res.returncode == 0 and out_cli.is_file(), res.stdout + res.stderr
        assert "Dead procedures removed   : 4" in res.stdout, res.stdout

    print("[PASS] Heuristic .DSM trimmer (empty stubs, DCE, dead vars/consts, call-pair factoring & s2m trim)")


if __name__ == "__main__":
    test_enc_cipher()
    test_thumb2_encodings()
    test_language_features()
    test_snap2motion_quirk_warnings()
    test_dsm_decompiler_validation()
    test_split_merge_and_new_classes()
    test_dsm_trimmer()
    test_real_snap2motion_files()
    print("\nALL TESTS PASSED!")
