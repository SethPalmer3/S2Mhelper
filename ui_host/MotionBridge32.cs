// MotionBridge32.cs - 32-bit x86 bridge process between 64-bit Python UI and 32-bit MotionLib32.dll
// Compile with:
//   C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe /nologo /platform:x86 /optimize+ /reference:System.Web.Extensions.dll /out:MotionBridge32.exe MotionBridge32.cs

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;

namespace Snap2MotionBridge
{
    internal static class NativeWin32
    {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr LoadLibrary(string lpFileName);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        public static extern IntPtr GetProcAddress(IntPtr hModule, string procName);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool FreeLibrary(IntPtr hModule);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool SetDllDirectory(string lpPathName);
    }

    internal sealed class MotionLibApi : IDisposable
    {
        // Verified stdcall signatures from For_OEM-2T\MotionLib32.dll & Snap2Motion.exe disassembly
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnInitializeServoSystem(short port, short flags, out short err);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int FnInt0();

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnVoid0();

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnVoidInt(int a);

        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate short FnCompile(
            [MarshalAs(UnmanagedType.LPWStr)] string srcPath,
            [MarshalAs(UnmanagedType.LPWStr)] StringBuilder errFile,
            out short errLine,
            out short errCol,
            out short errCode,
            [MarshalAs(UnmanagedType.LPWStr)] StringBuilder errMsg);

        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnVoidWStr([MarshalAs(UnmanagedType.LPWStr)] string s);

        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate int FnIntWStr([MarshalAs(UnmanagedType.LPWStr)] string s);

        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnLinkUpControlAtName([MarshalAs(UnmanagedType.LPWStr)] string name, int handle);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnTaskOp(int addr, ref short escapeCode);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnExecuteTask(int addr, int timeoutOrFlag, ref short escapeCode);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        [return: MarshalAs(UnmanagedType.U1)]
        public delegate bool FnTaskPresent(int addr, ref short escapeCode);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate byte FnPeekByte(int addr);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate ushort FnPeekWord(int addr);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate short FnPeekSmallInt(int addr);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int FnPeekLongint(int addr);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate float FnPeekSingle(int addr);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate double FnPeekDouble(int addr);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeByte(int addr, byte val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeWord(int addr, ushort val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeSmallInt(int addr, short val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeLongint(int addr, int val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeSingle(int addr, float val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeDouble(int addr, double val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnGetString(int addr, [MarshalAs(UnmanagedType.LPWStr)] StringBuilder outBuf);

        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnSetString(int addr, [MarshalAs(UnmanagedType.LPWStr)] string text);

        public IntPtr Handle { get; private set; }
        public string DllPath { get; private set; }
        public bool Connected { get; set; }
        public bool SimulationMode { get; set; }

        public FnInitializeServoSystem InitializeServoSystem;
        public FnInt0 ReportControllerIdentity;
        public FnInt0 ReportErrorCode;
        public FnVoid0 PortRelease;
        public FnVoid0 InitializeCompiler;
        public FnCompile Compile;
        public FnVoidWStr WriteOutSymbolTreeToCStringFilename;
        public FnIntWStr VariableAddr;
        public FnIntWStr TaskAddr;
        public FnLinkUpControlAtName LinkUpControlAtName;
        public FnVoid0 InformDLLThatHostIsPresent;
        public FnTaskOp BeginTask;
        public FnExecuteTask ExecuteTask;
        public FnTaskOp AbortTask;
        public FnTaskPresent TaskPresent;
        public FnVoid0 ShutdownTasks;
        public FnInt0 MailboxStatus1;
        public FnInt0 MailboxStatus2;
        public FnInt0 MailboxReset1;
        public FnInt0 MailboxReset2;
        public FnInt0 Task1;
        public FnInt0 Task2;
        public FnPeekByte PeekByte;
        public FnPeekWord PeekWord;
        public FnPeekSmallInt PeekSmallInt;
        public FnPeekLongint PeekLongint;
        public FnPeekSingle PeekSingle;
        public FnPeekDouble PeekDouble;
        public FnPokeByte PokeByte;
        public FnPokeWord PokeWord;
        public FnPokeSmallInt PokeSmallInt;
        public FnPokeLongint PokeLongint;
        public FnPokeSingle PokeSingle;
        public FnPokeDouble PokeDouble;
        public FnGetString GetString;
        public FnSetString SetString;
        public FnVoidInt MakeSymbolTableMark;
        public FnVoidInt ReleaseSymbolTableToMark;
        public FnVoid0 ResetWatchdog;

        // Cached controller layout
        public int MailboxStatus1Addr;
        public int MailboxStatus2Addr;
        public int MailboxReset1Addr;
        public int MailboxReset2Addr;
        public int Task1Addr;
        public int TaskStride;
        public int MailboxOffset = 0x934; // 0x934 for 32-bit ARM (OEM-2T/Cub/MMC), 0x930 for 16-bit IMC

        private T Bind<T>(string name, bool required = true) where T : class
        {
            IntPtr p = NativeWin32.GetProcAddress(Handle, name);
            if (p == IntPtr.Zero)
            {
                if (required)
                    throw new EntryPointNotFoundException("Missing export in MotionLib32.dll: " + name);
                return null;
            }
            return (T)(object)Marshal.GetDelegateForFunctionPointer(p, typeof(T));
        }

        public List<string> Load(string dllPath)
        {
            Unload();
            if (!File.Exists(dllPath))
                throw new FileNotFoundException("MotionLib32.dll not found", dllPath);

            string dllDir = Path.GetDirectoryName(Path.GetFullPath(dllPath));
            if (!string.IsNullOrEmpty(dllDir))
                NativeWin32.SetDllDirectory(dllDir);

            // Also ensure parent Snap2Motion dir is in PATH so wsc32.dll is found
            string parentDir = Path.GetDirectoryName(dllDir ?? "");
            if (!string.IsNullOrEmpty(parentDir))
            {
                string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
                if (pathEnv.IndexOf(parentDir, StringComparison.OrdinalIgnoreCase) < 0)
                    Environment.SetEnvironmentVariable("PATH", parentDir + ";" + dllDir + ";" + pathEnv);
            }

            Handle = NativeWin32.LoadLibrary(dllPath);
            if (Handle == IntPtr.Zero)
            {
                int err = Marshal.GetLastWin32Error();
                throw new InvalidOperationException("LoadLibrary failed for " + dllPath + " (Win32 error " + err + ")");
            }
            DllPath = dllPath;

            var bound = new List<string>();
            Action<string, Action> bindLog = (name, act) => { act(); bound.Add(name); };

            bindLog("InitializeServoSystem", () => InitializeServoSystem = Bind<FnInitializeServoSystem>("InitializeServoSystem"));
            bindLog("ReportControllerIdentity", () => ReportControllerIdentity = Bind<FnInt0>("ReportControllerIdentity"));
            bindLog("ReportErrorCode", () => ReportErrorCode = Bind<FnInt0>("ReportErrorCode", false));
            bindLog("PortRelease", () => PortRelease = Bind<FnVoid0>("PortRelease"));
            bindLog("InitializeCompiler", () => InitializeCompiler = Bind<FnVoid0>("InitializeCompiler"));
            bindLog("Compile", () => Compile = Bind<FnCompile>("Compile"));
            bindLog("WriteOutSymbolTreeToCStringFilename", () => WriteOutSymbolTreeToCStringFilename = Bind<FnVoidWStr>("WriteOutSymbolTreeToCStringFilename"));
            bindLog("VariableAddr", () => VariableAddr = Bind<FnIntWStr>("VariableAddr"));
            bindLog("TaskAddr", () => TaskAddr = Bind<FnIntWStr>("TaskAddr"));
            bindLog("LinkUpControlAtName", () => LinkUpControlAtName = Bind<FnLinkUpControlAtName>("LinkUpControlAtName"));
            bindLog("InformDLLThatHostIsPresent", () => InformDLLThatHostIsPresent = Bind<FnVoid0>("InformDLLThatHostIsPresent"));
            bindLog("BeginTask", () => BeginTask = Bind<FnTaskOp>("BeginTask"));
            bindLog("ExecuteTask", () => ExecuteTask = Bind<FnExecuteTask>("ExecuteTask"));
            bindLog("AbortTask", () => AbortTask = Bind<FnTaskOp>("AbortTask"));
            bindLog("TaskPresent", () => TaskPresent = Bind<FnTaskPresent>("TaskPresent"));
            bindLog("ShutdownTasks", () => ShutdownTasks = Bind<FnVoid0>("ShutdownTasks"));
            bindLog("MailboxStatus1", () => MailboxStatus1 = Bind<FnInt0>("MailboxStatus1"));
            bindLog("MailboxStatus2", () => MailboxStatus2 = Bind<FnInt0>("MailboxStatus2"));
            bindLog("MailboxReset1", () => MailboxReset1 = Bind<FnInt0>("MailboxReset1"));
            bindLog("MailboxReset2", () => MailboxReset2 = Bind<FnInt0>("MailboxReset2"));
            bindLog("Task1", () => Task1 = Bind<FnInt0>("Task1"));
            bindLog("Task2", () => Task2 = Bind<FnInt0>("Task2"));
            bindLog("PeekByte", () => PeekByte = Bind<FnPeekByte>("PeekByte"));
            bindLog("PeekWord", () => PeekWord = Bind<FnPeekWord>("PeekWord"));
            bindLog("PeekSmallInt", () => PeekSmallInt = Bind<FnPeekSmallInt>("PeekSmallInt"));
            bindLog("PeekLongint", () => PeekLongint = Bind<FnPeekLongint>("PeekLongint"));
            bindLog("PeekSingle", () => PeekSingle = Bind<FnPeekSingle>("PeekSingle"));
            bindLog("PeekDouble", () => PeekDouble = Bind<FnPeekDouble>("PeekDouble"));
            bindLog("PokeByte", () => PokeByte = Bind<FnPokeByte>("PokeByte"));
            bindLog("PokeWord", () => PokeWord = Bind<FnPokeWord>("PokeWord"));
            bindLog("PokeSmallInt", () => PokeSmallInt = Bind<FnPokeSmallInt>("PokeSmallInt"));
            bindLog("PokeLongint", () => PokeLongint = Bind<FnPokeLongint>("PokeLongint"));
            bindLog("PokeSingle", () => PokeSingle = Bind<FnPokeSingle>("PokeSingle"));
            bindLog("PokeDouble", () => PokeDouble = Bind<FnPokeDouble>("PokeDouble"));
            bindLog("GetString", () => GetString = Bind<FnGetString>("GetString"));
            bindLog("SetString", () => SetString = Bind<FnSetString>("SetString"));
            MakeSymbolTableMark = Bind<FnVoidInt>("MakeSymbolTableMark", false);
            ReleaseSymbolTableToMark = Bind<FnVoidInt>("ReleaseSymbolTableToMark", false);
            ResetWatchdog = Bind<FnVoid0>("ResetWatchdog", false);

            // Detect 16-bit IMC vs 32-bit ARM mailbox offset
            if (dllPath.IndexOf("For_IMC", StringComparison.OrdinalIgnoreCase) >= 0)
                MailboxOffset = 0x930;
            else
                MailboxOffset = 0x934;

            return bound;
        }

        public void RefreshLayout()
        {
            MailboxStatus1Addr = MailboxStatus1();
            MailboxStatus2Addr = MailboxStatus2();
            MailboxReset1Addr = MailboxReset1();
            MailboxReset2Addr = MailboxReset2();
            Task1Addr = Task1();
            int t2 = Task2();
            TaskStride = t2 - Task1Addr;
        }

        public string ReadControllerString(int addr)
        {
            var sb = new StringBuilder(1024);
            GetString(addr, sb);
            return sb.ToString();
        }

        public void Unload()
        {
            if (Handle != IntPtr.Zero)
            {
                try
                {
                    if (Connected && PortRelease != null)
                        PortRelease();
                }
                catch { }
                Connected = false;
                SimulationMode = false;
                NativeWin32.FreeLibrary(Handle);
                Handle = IntPtr.Zero;
            }
        }

        public void Dispose()
        {
            Unload();
        }
    }

    internal static class Program
    {
        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };

        private static int GetInt(Dictionary<string, object> req, string key, int def = 0)
        {
            object v;
            if (!req.TryGetValue(key, out v) || v == null) return def;
            return Convert.ToInt32(v, CultureInfo.InvariantCulture);
        }

        private static uint GetUInt(Dictionary<string, object> req, string key, uint def = 0)
        {
            object v;
            if (!req.TryGetValue(key, out v) || v == null) return def;
            return Convert.ToUInt32(v, CultureInfo.InvariantCulture);
        }

        private static double GetDouble(Dictionary<string, object> req, string key, double def = 0.0)
        {
            object v;
            if (!req.TryGetValue(key, out v) || v == null) return def;
            return Convert.ToDouble(v, CultureInfo.InvariantCulture);
        }

        private static bool GetBool(Dictionary<string, object> req, string key, bool def = false)
        {
            object v;
            if (!req.TryGetValue(key, out v) || v == null) return def;
            return Convert.ToBoolean(v, CultureInfo.InvariantCulture);
        }

        private static string GetStr(Dictionary<string, object> req, string key, string def = "")
        {
            object v;
            if (!req.TryGetValue(key, out v) || v == null) return def;
            return Convert.ToString(v, CultureInfo.InvariantCulture);
        }

        private static Dictionary<string, object> Ok(Dictionary<string, object> data = null)
        {
            var res = data ?? new Dictionary<string, object>();
            res["ok"] = true;
            return res;
        }

        private static Dictionary<string, object> Err(string msg)
        {
            return new Dictionary<string, object> { { "ok", false }, { "error", msg } };
        }

        private static void EnsureLoaded(MotionLibApi api)
        {
            if (api.Handle == IntPtr.Zero)
                throw new InvalidOperationException("MotionLib32.dll is not loaded");
        }

        private static Dictionary<string, object> HandleCommand(MotionLibApi api, Dictionary<string, object> req)
        {
            string cmd = GetStr(req, "cmd");
            switch (cmd)
            {
                case "ping":
                    return Ok(new Dictionary<string, object>
                    {
                        { "arch", IntPtr.Size == 4 ? "x86" : "x64" },
                        { "loaded", api.Handle != IntPtr.Zero },
                        { "connected", api.Connected },
                        { "simulation", api.SimulationMode },
                        { "dll_path", api.DllPath ?? "" },
                    });

                case "load_dll":
                {
                    string path = GetStr(req, "dll_path");
                    var bound = api.Load(path);
                    return Ok(new Dictionary<string, object>
                    {
                        { "dll_path", path },
                        { "exports_bound", bound.Count },
                        { "mailbox_offset", api.MailboxOffset },
                    });
                }

                case "connect":
                {
                    EnsureLoaded(api);
                    short port = (short)GetInt(req, "port", 0);
                    bool sim = GetBool(req, "simulation", false);
                    short err1 = 0;
                    int identity = 0;

                    if (sim)
                    {
                        // 0x55AC = MotionLib32 offline/simulation mode (verified @ 0x005ffd75)
                        api.InitializeServoSystem(port, 0x55AC, out err1);
                        api.SimulationMode = true;
                        api.Connected = true;
                        api.RefreshLayout();
                        return Ok(new Dictionary<string, object>
                        {
                            { "err", (int)err1 },
                            { "identity", 0 },
                            { "simulation", true },
                            { "task1", api.Task1Addr },
                            { "task_stride", api.TaskStride },
                            { "mb_status1", api.MailboxStatus1Addr },
                            { "mb_status2", api.MailboxStatus2Addr },
                            { "mb_reset1", api.MailboxReset1Addr },
                            { "mb_reset2", api.MailboxReset2Addr },
                            { "mb_offset", api.MailboxOffset },
                        });
                    }

                    // Follow Snap2Motion.exe exact 2-step sequence (@ 0x00799e97 & 0x0079a34e):
                    // Step 1: InitializeServoSystem(port, 0x55AA, out err) -> opens port
                    api.InitializeServoSystem(port, 0x55AA, out err1);
                    if (err1 == -200) // 0xFF38 = no hardware / simulation fallback
                    {
                        api.SimulationMode = true;
                        api.Connected = true;
                    }
                    else if (err1 != 0)
                    {
                        return Err("InitializeServoSystem(0x55AA) failed with error code " + err1);
                    }
                    else
                    {
                        identity = api.ReportControllerIdentity();
                        // Step 2: InitializeServoSystem(port, 0x55AB, out err2) -> completes handshake
                        short err2 = 0;
                        api.InitializeServoSystem(port, 0x55AB, out err2);
                        if (err2 != 0 && err2 != -200)
                            return Err("InitializeServoSystem(0x55AB) failed with error code " + err2);
                        api.SimulationMode = (err2 == -200);
                        api.Connected = true;
                    }

                    api.RefreshLayout();
                    return Ok(new Dictionary<string, object>
                    {
                        { "err", (int)err1 },
                        { "identity", identity },
                        { "simulation", api.SimulationMode },
                        { "task1", api.Task1Addr },
                        { "task_stride", api.TaskStride },
                        { "mb_status1", api.MailboxStatus1Addr },
                        { "mb_status2", api.MailboxStatus2Addr },
                        { "mb_reset1", api.MailboxReset1Addr },
                        { "mb_reset2", api.MailboxReset2Addr },
                        { "mb_offset", api.MailboxOffset },
                    });
                }

                case "disconnect":
                {
                    if (api.Handle != IntPtr.Zero && api.Connected)
                    {
                        try { api.PortRelease(); } catch { }
                        api.Connected = false;
                        api.SimulationMode = false;
                    }
                    return Ok();
                }

                case "initialize_compiler":
                {
                    EnsureLoaded(api);
                    api.InitializeCompiler();
                    return Ok();
                }

                case "compile":
                {
                    EnsureLoaded(api);
                    string src = GetStr(req, "source_path");
                    string workDir = GetStr(req, "working_dir", "");
                    string prevDir = null;
                    if (!string.IsNullOrEmpty(workDir) && Directory.Exists(workDir))
                    {
                        prevDir = Directory.GetCurrentDirectory();
                        Directory.SetCurrentDirectory(workDir);
                    }
                    try
                    {
                        var errFile = new StringBuilder(512);
                        var errMsg = new StringBuilder(512);
                        short errLine, errCol, errCode;
                        short res = api.Compile(src, errFile, out errLine, out errCol, out errCode, errMsg);
                        return Ok(new Dictionary<string, object>
                        {
                            { "success", res != 0 },
                            { "ret", (int)res },
                            { "err_file", errFile.ToString() },
                            { "err_line", (int)errLine },
                            { "err_col", (int)errCol },
                            { "err_code", (int)errCode },
                            { "err_msg", errMsg.ToString() },
                        });
                    }
                    finally
                    {
                        if (prevDir != null)
                            Directory.SetCurrentDirectory(prevDir);
                    }
                }

                case "batch_query_symbols":
                {
                    EnsureLoaded(api);
                    var varMap = new Dictionary<string, object>();
                    var taskMap = new Dictionary<string, object>();
                    object vObj;
                    if (req.TryGetValue("variables", out vObj) && vObj is System.Collections.ArrayList)
                    {
                        foreach (object item in (System.Collections.ArrayList)vObj)
                        {
                            string nm = Convert.ToString(item, CultureInfo.InvariantCulture);
                            if (!string.IsNullOrEmpty(nm))
                                varMap[nm] = api.VariableAddr(nm);
                        }
                    }
                    object tObj;
                    if (req.TryGetValue("tasks", out tObj) && tObj is System.Collections.ArrayList)
                    {
                        foreach (object item in (System.Collections.ArrayList)tObj)
                        {
                            string nm = Convert.ToString(item, CultureInfo.InvariantCulture);
                            if (!string.IsNullOrEmpty(nm))
                                taskMap[nm] = api.TaskAddr(nm);
                        }
                    }
                    return Ok(new Dictionary<string, object>
                    {
                        { "variables", varMap },
                        { "tasks", taskMap },
                    });
                }

                case "make_symtab_mark":
                {
                    EnsureLoaded(api);
                    if (api.MakeSymbolTableMark != null)
                        api.MakeSymbolTableMark(GetInt(req, "mark", 1));
                    return Ok();
                }

                case "release_symtab_mark":
                {
                    EnsureLoaded(api);
                    if (api.ReleaseSymbolTableToMark != null)
                        api.ReleaseSymbolTableToMark(GetInt(req, "mark", 1));
                    return Ok();
                }

                case "write_symbol_tree":
                {
                    EnsureLoaded(api);
                    string outPath = GetStr(req, "path");
                    api.WriteOutSymbolTreeToCStringFilename(outPath);
                    return Ok(new Dictionary<string, object> { { "path", outPath } });
                }

                case "variable_addr":
                {
                    EnsureLoaded(api);
                    int addr = api.VariableAddr(GetStr(req, "name"));
                    return Ok(new Dictionary<string, object> { { "addr", addr } });
                }

                case "task_addr":
                {
                    EnsureLoaded(api);
                    int addr = api.TaskAddr(GetStr(req, "name"));
                    return Ok(new Dictionary<string, object> { { "addr", addr } });
                }

                case "link_control_name":
                {
                    EnsureLoaded(api);
                    api.LinkUpControlAtName(GetStr(req, "name"), GetInt(req, "handle"));
                    return Ok();
                }

                case "inform_host_present":
                {
                    EnsureLoaded(api);
                    api.InformDLLThatHostIsPresent();
                    return Ok();
                }

                case "begin_task":
                {
                    EnsureLoaded(api);
                    short esc = 0;
                    api.BeginTask(GetInt(req, "addr"), ref esc);
                    return Ok(new Dictionary<string, object> { { "escape_code", (int)esc } });
                }

                case "execute_task":
                {
                    EnsureLoaded(api);
                    short esc = 0;
                    api.ExecuteTask(GetInt(req, "addr"), GetInt(req, "timeout", 0), ref esc);
                    return Ok(new Dictionary<string, object> { { "escape_code", (int)esc } });
                }

                case "abort_task":
                {
                    EnsureLoaded(api);
                    short esc = 0;
                    api.AbortTask(GetInt(req, "addr"), ref esc);
                    return Ok(new Dictionary<string, object> { { "escape_code", (int)esc } });
                }

                case "task_present":
                {
                    EnsureLoaded(api);
                    short esc = 0;
                    bool present = api.TaskPresent(GetInt(req, "addr"), ref esc);
                    return Ok(new Dictionary<string, object> { { "present", present }, { "escape_code", (int)esc } });
                }

                case "shutdown_tasks":
                {
                    EnsureLoaded(api);
                    api.ShutdownTasks();
                    return Ok();
                }

                case "peek_byte":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (int)api.PeekByte(GetInt(req, "addr")) } });

                case "peek_word":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (int)api.PeekWord(GetInt(req, "addr")) } });

                case "peek_smallint":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (int)api.PeekSmallInt(GetInt(req, "addr")) } });

                case "peek_longint":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", api.PeekLongint(GetInt(req, "addr")) } });

                case "peek_single":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (double)api.PeekSingle(GetInt(req, "addr")) } });

                case "peek_double":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", api.PeekDouble(GetInt(req, "addr")) } });

                case "get_string":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", api.ReadControllerString(GetInt(req, "addr")) } });

                case "poke_byte":
                    EnsureLoaded(api);
                    api.PokeByte(GetInt(req, "addr"), (byte)GetInt(req, "value"));
                    return Ok();

                case "poke_word":
                    EnsureLoaded(api);
                    api.PokeWord(GetInt(req, "addr"), (ushort)GetInt(req, "value"));
                    return Ok();

                case "poke_smallint":
                    EnsureLoaded(api);
                    api.PokeSmallInt(GetInt(req, "addr"), (short)GetInt(req, "value"));
                    return Ok();

                case "poke_longint":
                    EnsureLoaded(api);
                    api.PokeLongint(GetInt(req, "addr"), GetInt(req, "value"));
                    return Ok();

                case "poke_single":
                    EnsureLoaded(api);
                    api.PokeSingle(GetInt(req, "addr"), (float)GetDouble(req, "value"));
                    return Ok();

                case "poke_double":
                    EnsureLoaded(api);
                    api.PokeDouble(GetInt(req, "addr"), GetDouble(req, "value"));
                    return Ok();

                case "set_string":
                    EnsureLoaded(api);
                    api.SetString(GetInt(req, "addr"), GetStr(req, "value"));
                    return Ok();

                case "batch_poke_longint":
                {
                    EnsureLoaded(api);
                    var pairs = req["items"] as System.Collections.ArrayList;
                    int count = 0;
                    if (pairs != null)
                    {
                        foreach (object obj in pairs)
                        {
                            var item = obj as Dictionary<string, object>;
                            if (item != null)
                            {
                                api.PokeLongint(GetInt(item, "addr"), GetInt(item, "value"));
                                count++;
                            }
                        }
                    }
                    return Ok(new Dictionary<string, object> { { "count", count } });
                }

                case "poll_mailboxes":
                {
                    EnsureLoaded(api);
                    if (api.TaskStride == 0)
                        api.RefreshLayout();

                    uint m1 = (uint)api.PeekLongint(api.MailboxStatus1Addr);
                    uint m2 = (uint)api.PeekLongint(api.MailboxStatus2Addr);
                    var items = new List<Dictionary<string, object>>();

                    if (m1 != 0 || m2 != 0)
                    {
                        for (int bit = 0; bit < 64; bit++)
                        {
                            bool active = bit < 32
                                ? ((m1 & (1u << bit)) != 0)
                                : ((m2 & (1u << (bit - 32))) != 0);
                            if (!active) continue;

                            int taskBase = api.Task1Addr + bit * api.TaskStride;
                            int mb = taskBase + api.MailboxOffset;
                            ushort opcode = api.PeekWord(mb);

                            var entry = new Dictionary<string, object>
                            {
                                { "bit", bit },
                                { "task_base", taskBase },
                                { "mb_base", mb },
                                { "opcode", (int)opcode },
                            };

                            if (opcode != 0 && opcode != 0xC8)
                            {
                                int handle = api.PeekLongint(mb + 0x04);
                                entry["handle"] = handle;

                                // Read opcode-specific fields in one batch to avoid extra IPC round-trips
                                if (opcode == 0x0D || opcode == 0x0E)
                                {
                                    ushort flags = api.PeekWord(mb + 0x30);
                                    entry["flags"] = (int)flags;
                                    int typeCode = flags & 0xFF00;
                                    if (opcode == 0x0D)
                                    {
                                        if (typeCode == 0x0100)
                                            entry["val_i32"] = api.PeekLongint(mb + 0x1C);
                                        else if (typeCode == 0x0200)
                                            entry["val_i16"] = (int)api.PeekSmallInt(mb + 0x0A);
                                        else if (typeCode == 0x0300)
                                            entry["val_u16"] = (int)api.PeekWord(mb + 0x0A);
                                        else if (typeCode == 0x0400)
                                        {
                                            int sptr = api.PeekLongint(mb + 0x0A);
                                            entry["str_ptr"] = sptr;
                                            entry["str_val"] = api.ReadControllerString(sptr);
                                        }
                                        else if (typeCode == 0x0500)
                                            entry["val_f32"] = (double)api.PeekSingle(mb + 0x1C);
                                        else if (typeCode == 0x0600)
                                            entry["val_f64"] = api.PeekDouble(mb + 0x1C);
                                    }
                                    else // 0x0E Read/Readln: destination pointer is at +0x0A
                                    {
                                        entry["dst_ptr"] = api.PeekLongint(mb + 0x0A);
                                    }
                                }
                                else if (opcode == 0x02) // SetDecimalPlace(width=+0x0c, decimals=+0x0a)
                                {
                                    entry["arg1_u16"] = (int)api.PeekWord(mb + 0x0A);
                                    entry["arg2_u16"] = (int)api.PeekWord(mb + 0x0C);
                                }
                                else if (opcode == 0x01 || opcode == 0x09 || opcode == 0xB4 || opcode == 0x7D || opcode == 0x7E || opcode == 0x82)
                                {
                                    entry["arg1_u16"] = (int)api.PeekWord(mb + 0x0A);
                                    if (opcode == 0x09)
                                        entry["task_proc_addr"] = api.PeekLongint(taskBase + 0x10);
                                }
                                else if (opcode == 0x75 || opcode == 0x76 || opcode == 0x77 || opcode == 0xE6 || opcode == 0xE7 || opcode == 0xE9)
                                {
                                    int sptr = api.PeekLongint(mb + 0x0A);
                                    entry["str_ptr"] = sptr;
                                    entry["str_val"] = api.ReadControllerString(sptr);
                                }
                                else if (opcode == 0x83 || opcode == 0x84)
                                {
                                    entry["r"] = (int)api.PeekWord(mb + 0x0A);
                                    entry["g"] = (int)api.PeekWord(mb + 0x0C);
                                    entry["b"] = (int)api.PeekWord(mb + 0x0E);
                                }
                                else if (opcode == 0x1E || opcode == 0x1F || opcode == 0x20 || opcode == 0x21 || opcode == 0x22 || opcode == 0x80)
                                {
                                    // 4-Single geometry: DrawLine, DrawDiamond, DrawRectangle, DrawEllipse, DrawRoundedRectangle, SetCoordinateFrame
                                    entry["x1"] = (double)api.PeekSingle(mb + 0x1C);
                                    entry["y1"] = (double)api.PeekSingle(mb + 0x20);
                                    entry["x2"] = (double)api.PeekSingle(mb + 0x24);
                                    entry["y2"] = (double)api.PeekSingle(mb + 0x28);
                                }
                                else if (opcode == 0x24 || opcode == 0x25)
                                {
                                    // DrawBitMap / PaintBitMap: 4 Singles + filename string ptr at +0x2c
                                    entry["x1"] = (double)api.PeekSingle(mb + 0x1C);
                                    entry["y1"] = (double)api.PeekSingle(mb + 0x20);
                                    entry["x2"] = (double)api.PeekSingle(mb + 0x24);
                                    entry["y2"] = (double)api.PeekSingle(mb + 0x28);
                                    int sptr = api.PeekLongint(mb + 0x2C);
                                    entry["str_ptr"] = sptr;
                                    entry["str_val"] = api.ReadControllerString(sptr);
                                }
                                else if (opcode == 0x26)
                                {
                                    // DrawText: (x=+0x1c, y=+0x20, string ptr at +0x0c)
                                    entry["x1"] = (double)api.PeekSingle(mb + 0x1C);
                                    entry["y1"] = (double)api.PeekSingle(mb + 0x20);
                                    int sptr = api.PeekLongint(mb + 0x0C);
                                    entry["str_ptr"] = sptr;
                                    entry["str_val"] = api.ReadControllerString(sptr);
                                }
                                else if (opcode == 0x27)
                                {
                                    // SetTextHeight: Single at +0x1c
                                    entry["height"] = (double)api.PeekSingle(mb + 0x1C);
                                }
                            }
                            items.Add(entry);
                        }
                    }

                    return Ok(new Dictionary<string, object>
                    {
                        { "mask1", (long)m1 },
                        { "mask2", (long)m2 },
                        { "items", items },
                    });
                }

                case "ack_mailbox":
                {
                    EnsureLoaded(api);
                    int bit = GetInt(req, "bit");
                    int mb = GetInt(req, "mb_base");

                    // Apply optional write-backs before acknowledging the mailbox bit
                    object v;
                    if (req.TryGetValue("err_word", out v) && v != null)
                        api.PokeSmallInt(mb + 0x08, (short)Convert.ToInt32(v, CultureInfo.InvariantCulture));
                    if (req.TryGetValue("arg1_word", out v) && v != null)
                        api.PokeWord(mb + 0x0A, (ushort)Convert.ToInt32(v, CultureInfo.InvariantCulture));
                    if (req.TryGetValue("val_longint", out v) && v != null)
                        api.PokeLongint(mb + 0x1C, Convert.ToInt32(v, CultureInfo.InvariantCulture));

                    if (req.TryGetValue("dst_ptr", out v) && v != null)
                    {
                        int dst = Convert.ToInt32(v, CultureInfo.InvariantCulture);
                        string dstType = GetStr(req, "dst_type");
                        if (dstType == "longint")
                            api.PokeLongint(dst, GetInt(req, "dst_val"));
                        else if (dstType == "smallint" || dstType == "boolean")
                            api.PokeSmallInt(dst, (short)GetInt(req, "dst_val"));
                        else if (dstType == "single")
                            api.PokeSingle(dst, (float)GetDouble(req, "dst_val"));
                        else if (dstType == "double")
                            api.PokeDouble(dst, GetDouble(req, "dst_val"));
                        else if (dstType == "string")
                            api.SetString(dst, GetStr(req, "dst_val"));
                    }

                    if (bit < 32)
                        api.PokeLongint(api.MailboxReset1Addr, unchecked((int)(1u << bit)));
                    else
                        api.PokeLongint(api.MailboxReset2Addr, unchecked((int)(1u << (bit - 32))));

                    return Ok();
                }

                case "quit":
                    return Ok(new Dictionary<string, object> { { "quit", true } });

                default:
                    return Err("Unknown command: " + cmd);
            }
        }

        public static int Main(string[] args)
        {
            Console.InputEncoding = Encoding.UTF8;
            Console.OutputEncoding = Encoding.UTF8;

            // Optional CLI selftest: MotionBridge32.exe --selftest <path_to_MotionLib32.dll>
            if (args.Length >= 2 && args[0] == "--selftest")
            {
                try
                {
                    using (var api = new MotionLibApi())
                    {
                        var bound = api.Load(args[1]);
                        short err;
                        api.InitializeServoSystem(0, 0x55AC, out err);
                        api.RefreshLayout();
                        var report = new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "arch", IntPtr.Size == 4 ? "x86" : "x64" },
                            { "dll_path", args[1] },
                            { "exports_bound", bound.Count },
                            { "sim_init_err", (int)err },
                            { "task1", api.Task1Addr },
                            { "task_stride", api.TaskStride },
                            { "mb_status1", api.MailboxStatus1Addr },
                            { "mb_status2", api.MailboxStatus2Addr },
                            { "mb_reset1", api.MailboxReset1Addr },
                            { "mb_reset2", api.MailboxReset2Addr },
                            { "mb_offset", api.MailboxOffset },
                        };
                        Console.WriteLine(Json.Serialize(report));
                        return 0;
                    }
                }
                catch (Exception ex)
                {
                    Console.WriteLine(Json.Serialize(Err(ex.Message)));
                    return 1;
                }
            }

            using (var api = new MotionLibApi())
            {
                string line;
                while ((line = Console.ReadLine()) != null)
                {
                    line = line.Trim();
                    if (line.Length == 0) continue;
                    Dictionary<string, object> resp;
                    bool shouldQuit = false;
                    try
                    {
                        var req = Json.Deserialize<Dictionary<string, object>>(line);
                        if (req == null)
                            resp = Err("Invalid JSON request");
                        else
                        {
                            resp = HandleCommand(api, req);
                            object q;
                            if (resp.TryGetValue("quit", out q) && q is bool && (bool)q)
                                shouldQuit = true;
                        }
                    }
                    catch (Exception ex)
                    {
                        resp = Err(ex.GetType().Name + ": " + ex.Message);
                    }
                    Console.WriteLine(Json.Serialize(resp));
                    Console.Out.Flush();
                    if (shouldQuit) break;
                }
            }
            return 0;
        }
    }
}
