// MotionBridge32.cs - 32-bit x86 JSON-RPC stdio bridge for MotionLib32.dll
// Compile on Windows with:
//   C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe /nologo /platform:x86 /optimize+ /reference:System.Web.Extensions.dll /out:MotionBridge32.exe MotionBridge32.cs

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;

namespace LoaderMotionBridge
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

    internal static class MotionProtocolConstants
    {
        public const short ServoInitOpenPort = 0x55AA;
        public const short ServoInitReadVectors = 0x55AB;
        public const short ServoInitSimulation = 0x55AC;
        public const short ServoErrNoHardware = -200;

        public const int Imc16MailboxOffset = 0x930;
        public const int Arm32MailboxOffset = 0x934;
        public const int MailboxSlotCount = 64;
        public const int StringBufferChars = 1024;
        public const int CompileErrorBufferChars = 512;

        // Shared-memory mailbox field byte offsets
        public const int MbOffsetHandle = 0x04;
        public const int MbOffsetErrWord = 0x08;
        public const int MbOffsetArg1 = 0x0A;
        public const int MbOffsetArg2 = 0x0C;
        public const int MbOffsetArg3 = 0x0E;
        public const int TaskOffsetProcAddr = 0x10;
        public const int MbOffsetValue32Or64 = 0x1C;
        public const int MbOffsetFloatX1 = 0x1C;
        public const int MbOffsetFloatY1 = 0x20;
        public const int MbOffsetFloatX2 = 0x24;
        public const int MbOffsetFloatY2 = 0x28;
        public const int MbOffsetBitmapPathPtr = 0x2C;
        public const int MbOffsetIoFlags = 0x30;

        // Mailbox opcodes
        public const ushort OpcodeIdle = 0x00;
        public const ushort OpcodeNoop = 0xC8;
        public const ushort OpcodeShowEscape = 0x01;
        public const ushort OpcodeSetDecimalPlace = 0x02;
        public const ushort OpcodeUnhandledEscape = 0x09;
        public const ushort OpcodeWrite = 0x0D;
        public const ushort OpcodeRead = 0x0E;
        public const ushort OpcodeDrawLine = 0x1E;
        public const ushort OpcodeDrawDiamond = 0x1F;
        public const ushort OpcodeDrawRectangle = 0x20;
        public const ushort OpcodeDrawEllipse = 0x21;
        public const ushort OpcodeDrawRoundedRectangle = 0x22;
        public const ushort OpcodeDrawBitmap = 0x24;
        public const ushort OpcodePaintBitmap = 0x25;
        public const ushort OpcodeDrawText = 0x26;
        public const ushort OpcodeSetTextHeight = 0x27;
        public const ushort OpcodeSaveDialog = 0x75;
        public const ushort OpcodeOpenDialog = 0x76;
        public const ushort OpcodeFileAssign = 0x77;
        public const ushort OpcodeSetLineStyle = 0x7D;
        public const ushort OpcodeSetLineColorIndex = 0x7E;
        public const ushort OpcodeSetCoordinateFrame = 0x80;
        public const ushort OpcodeSetBodyColorIndex = 0x82;
        public const ushort OpcodeSetBodyColorRgb = 0x83;
        public const ushort OpcodeSetLineColorRgb = 0x84;
        public const ushort OpcodeSetSelectionIndex = 0xB4;
        public const ushort OpcodeGetVariableAddr = 0xE6;
        public const ushort OpcodeGetTaskAddr = 0xE7;
        public const ushort OpcodeSetCaption = 0xE9;

        // Douloi value type masks
        public const int TypeMask = 0xFF00;
        public const int TypeLongint = 0x0100;
        public const int TypeSmallInt = 0x0200;
        public const int TypeBoolean = 0x0300;
        public const int TypeString = 0x0400;
        public const int TypeSingle = 0x0500;
        public const int TypeDouble = 0x0600;
    }

    internal sealed class MotionLibApi : IDisposable
    {
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnInitializeServoSystem(short port, short flags, out short err);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int FnInt0();
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnVoid0();
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnVoidInt(int value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate short FnCompile(
            [MarshalAs(UnmanagedType.LPWStr)] string sourcePath,
            [MarshalAs(UnmanagedType.LPWStr)] StringBuilder errorFile,
            out short errorLine,
            out short errorCol,
            out short errorCode,
            [MarshalAs(UnmanagedType.LPWStr)] StringBuilder errorMsg);
        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnVoidWStr([MarshalAs(UnmanagedType.LPWStr)] string text);
        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate int FnIntWStr([MarshalAs(UnmanagedType.LPWStr)] string text);
        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnLinkUpControlAtName([MarshalAs(UnmanagedType.LPWStr)] string controlName, int handle);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnTaskOp(int taskAddress, ref short escapeCode);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnExecuteTask(int taskAddress, int timeoutOrFlag, ref short escapeCode);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        [return: MarshalAs(UnmanagedType.U1)]
        public delegate bool FnTaskPresent(int taskAddress, ref short escapeCode);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate byte FnPeekByte(int address);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate ushort FnPeekWord(int address);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate short FnPeekSmallInt(int address);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int FnPeekLongint(int address);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate float FnPeekSingle(int address);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate double FnPeekDouble(int address);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeByte(int address, byte value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeWord(int address, ushort value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeSmallInt(int address, short value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeLongint(int address, int value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeSingle(int address, float value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void FnPokeDouble(int address, double value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnGetString(int address, [MarshalAs(UnmanagedType.LPWStr)] StringBuilder outBuffer);
        [UnmanagedFunctionPointer(CallingConvention.StdCall, CharSet = CharSet.Unicode)]
        public delegate void FnSetString(int address, [MarshalAs(UnmanagedType.LPWStr)] string text);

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
        public FnVoidWStr WriteOutAssemblyToCStringFilename;
        public FnVoidWStr WriteOutObjectCodeToCStringFilename;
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

        public int MailboxStatus1Addr;
        public int MailboxStatus2Addr;
        public int MailboxReset1Addr;
        public int MailboxReset2Addr;
        public int Task1Addr;
        public int TaskStride;
        public int MailboxOffset = MotionProtocolConstants.Arm32MailboxOffset;

        private T Bind<T>(string exportName, bool required = true) where T : class
        {
            IntPtr procAddress = NativeWin32.GetProcAddress(Handle, exportName);
            if (procAddress == IntPtr.Zero)
            {
                if (required)
                    throw new EntryPointNotFoundException("Missing export in MotionLib32.dll: " + exportName);
                return null;
            }
            return (T)(object)Marshal.GetDelegateForFunctionPointer(procAddress, typeof(T));
        }

        public List<string> Load(string dllPath)
        {
            Unload();
            if (!File.Exists(dllPath))
                throw new FileNotFoundException("MotionLib32.dll not found", dllPath);

            string dllDirectory = Path.GetDirectoryName(Path.GetFullPath(dllPath));
            if (!string.IsNullOrEmpty(dllDirectory))
                NativeWin32.SetDllDirectory(dllDirectory);

            string parentDirectory = Path.GetDirectoryName(dllDirectory ?? "");
            if (!string.IsNullOrEmpty(parentDirectory))
            {
                string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
                if (pathEnv.IndexOf(parentDirectory, StringComparison.OrdinalIgnoreCase) < 0)
                    Environment.SetEnvironmentVariable("PATH", parentDirectory + ";" + dllDirectory + ";" + pathEnv);
            }

            Handle = NativeWin32.LoadLibrary(dllPath);
            if (Handle == IntPtr.Zero)
                throw new InvalidOperationException(
                    "LoadLibrary failed for " + dllPath + " (Win32 error " + Marshal.GetLastWin32Error() + ")"
                );
            DllPath = dllPath;

            var boundExports = new List<string>();
            Action<string, Action> bindExport = (exportName, bindAction) =>
            {
                bindAction();
                boundExports.Add(exportName);
            };

            bindExport("InitializeServoSystem", () => InitializeServoSystem = Bind<FnInitializeServoSystem>("InitializeServoSystem"));
            bindExport("ReportControllerIdentity", () => ReportControllerIdentity = Bind<FnInt0>("ReportControllerIdentity"));
            bindExport("ReportErrorCode", () => ReportErrorCode = Bind<FnInt0>("ReportErrorCode", false));
            bindExport("PortRelease", () => PortRelease = Bind<FnVoid0>("PortRelease"));
            bindExport("InitializeCompiler", () => InitializeCompiler = Bind<FnVoid0>("InitializeCompiler"));
            bindExport("Compile", () => Compile = Bind<FnCompile>("Compile"));
            bindExport("WriteOutSymbolTreeToCStringFilename", () => WriteOutSymbolTreeToCStringFilename = Bind<FnVoidWStr>("WriteOutSymbolTreeToCStringFilename"));
            WriteOutAssemblyToCStringFilename = Bind<FnVoidWStr>("WriteOutAssemblyToCStringFilename", false);
            WriteOutObjectCodeToCStringFilename = Bind<FnVoidWStr>("WriteOutObjectCodeToCStringFilename", false);
            bindExport("VariableAddr", () => VariableAddr = Bind<FnIntWStr>("VariableAddr"));
            bindExport("TaskAddr", () => TaskAddr = Bind<FnIntWStr>("TaskAddr"));
            bindExport("LinkUpControlAtName", () => LinkUpControlAtName = Bind<FnLinkUpControlAtName>("LinkUpControlAtName"));
            bindExport("InformDLLThatHostIsPresent", () => InformDLLThatHostIsPresent = Bind<FnVoid0>("InformDLLThatHostIsPresent"));
            bindExport("BeginTask", () => BeginTask = Bind<FnTaskOp>("BeginTask"));
            bindExport("ExecuteTask", () => ExecuteTask = Bind<FnExecuteTask>("ExecuteTask"));
            bindExport("AbortTask", () => AbortTask = Bind<FnTaskOp>("AbortTask"));
            bindExport("TaskPresent", () => TaskPresent = Bind<FnTaskPresent>("TaskPresent"));
            bindExport("ShutdownTasks", () => ShutdownTasks = Bind<FnVoid0>("ShutdownTasks"));
            bindExport("MailboxStatus1", () => MailboxStatus1 = Bind<FnInt0>("MailboxStatus1"));
            bindExport("MailboxStatus2", () => MailboxStatus2 = Bind<FnInt0>("MailboxStatus2"));
            bindExport("MailboxReset1", () => MailboxReset1 = Bind<FnInt0>("MailboxReset1"));
            bindExport("MailboxReset2", () => MailboxReset2 = Bind<FnInt0>("MailboxReset2"));
            bindExport("Task1", () => Task1 = Bind<FnInt0>("Task1"));
            bindExport("Task2", () => Task2 = Bind<FnInt0>("Task2"));
            bindExport("PeekByte", () => PeekByte = Bind<FnPeekByte>("PeekByte"));
            bindExport("PeekWord", () => PeekWord = Bind<FnPeekWord>("PeekWord"));
            bindExport("PeekSmallInt", () => PeekSmallInt = Bind<FnPeekSmallInt>("PeekSmallInt"));
            bindExport("PeekLongint", () => PeekLongint = Bind<FnPeekLongint>("PeekLongint"));
            bindExport("PeekSingle", () => PeekSingle = Bind<FnPeekSingle>("PeekSingle"));
            bindExport("PeekDouble", () => PeekDouble = Bind<FnPeekDouble>("PeekDouble"));
            bindExport("PokeByte", () => PokeByte = Bind<FnPokeByte>("PokeByte"));
            bindExport("PokeWord", () => PokeWord = Bind<FnPokeWord>("PokeWord"));
            bindExport("PokeSmallInt", () => PokeSmallInt = Bind<FnPokeSmallInt>("PokeSmallInt"));
            bindExport("PokeLongint", () => PokeLongint = Bind<FnPokeLongint>("PokeLongint"));
            bindExport("PokeSingle", () => PokeSingle = Bind<FnPokeSingle>("PokeSingle"));
            bindExport("PokeDouble", () => PokeDouble = Bind<FnPokeDouble>("PokeDouble"));
            bindExport("GetString", () => GetString = Bind<FnGetString>("GetString"));
            bindExport("SetString", () => SetString = Bind<FnSetString>("SetString"));
            MakeSymbolTableMark = Bind<FnVoidInt>("MakeSymbolTableMark", false);
            ReleaseSymbolTableToMark = Bind<FnVoidInt>("ReleaseSymbolTableToMark", false);

            MailboxOffset = dllPath.IndexOf("For_IMC", StringComparison.OrdinalIgnoreCase) >= 0
                ? MotionProtocolConstants.Imc16MailboxOffset
                : MotionProtocolConstants.Arm32MailboxOffset;
            return boundExports;
        }

        public void RefreshLayout()
        {
            MailboxStatus1Addr = MailboxStatus1();
            MailboxStatus2Addr = MailboxStatus2();
            MailboxReset1Addr = MailboxReset1();
            MailboxReset2Addr = MailboxReset2();
            Task1Addr = Task1();
            TaskStride = Task2() - Task1Addr;
        }

        public string ReadControllerString(int address)
        {
            var stringBuffer = new StringBuilder(MotionProtocolConstants.StringBufferChars);
            GetString(address, stringBuffer);
            return stringBuffer.ToString();
        }

        public void Unload()
        {
            if (Handle != IntPtr.Zero)
            {
                try { if (Connected && PortRelease != null) PortRelease(); } catch { }
                Connected = false;
                SimulationMode = false;
                NativeWin32.FreeLibrary(Handle);
                Handle = IntPtr.Zero;
            }
        }

        public void Dispose() { Unload(); }
    }

    internal static class Program
    {
        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };

        private static int GetInt(Dictionary<string, object> request, string key, int defaultValue = 0)
        {
            object rawValue;
            return (!request.TryGetValue(key, out rawValue) || rawValue == null)
                ? defaultValue
                : Convert.ToInt32(rawValue, CultureInfo.InvariantCulture);
        }

        private static double GetDouble(Dictionary<string, object> request, string key, double defaultValue = 0.0)
        {
            object rawValue;
            return (!request.TryGetValue(key, out rawValue) || rawValue == null)
                ? defaultValue
                : Convert.ToDouble(rawValue, CultureInfo.InvariantCulture);
        }

        private static bool GetBool(Dictionary<string, object> request, string key, bool defaultValue = false)
        {
            object rawValue;
            return (!request.TryGetValue(key, out rawValue) || rawValue == null)
                ? defaultValue
                : Convert.ToBoolean(rawValue, CultureInfo.InvariantCulture);
        }

        private static string GetStr(Dictionary<string, object> request, string key, string defaultValue = "")
        {
            object rawValue;
            return (!request.TryGetValue(key, out rawValue) || rawValue == null)
                ? defaultValue
                : Convert.ToString(rawValue, CultureInfo.InvariantCulture);
        }

        private static Dictionary<string, object> Ok(Dictionary<string, object> data = null)
        {
            var response = data ?? new Dictionary<string, object>();
            response["ok"] = true;
            return response;
        }

        private static Dictionary<string, object> Err(string message)
        {
            return new Dictionary<string, object> { { "ok", false }, { "error", message } };
        }

        private static void EnsureLoaded(MotionLibApi api)
        {
            if (api.Handle == IntPtr.Zero)
                throw new InvalidOperationException("MotionLib32.dll is not loaded");
        }

        private static Dictionary<string, object> ReadMailboxEntry(MotionLibApi api, int bitIndex)
        {
            int taskBaseAddress = api.Task1Addr + bitIndex * api.TaskStride;
            int mailboxAddress = taskBaseAddress + api.MailboxOffset;
            ushort opcode = api.PeekWord(mailboxAddress);

            var entry = new Dictionary<string, object>
            {
                { "bit", bitIndex },
                { "task_base", taskBaseAddress },
                { "mb_base", mailboxAddress },
                { "opcode", (int)opcode },
            };

            if (opcode == MotionProtocolConstants.OpcodeIdle || opcode == MotionProtocolConstants.OpcodeNoop)
                return entry;

            entry["handle"] = api.PeekLongint(mailboxAddress + MotionProtocolConstants.MbOffsetHandle);
            if (opcode == MotionProtocolConstants.OpcodeWrite || opcode == MotionProtocolConstants.OpcodeRead)
            {
                ushort ioFlags = api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetIoFlags);
                entry["flags"] = (int)ioFlags;
                int valueTypeCode = ioFlags & MotionProtocolConstants.TypeMask;
                if (opcode == MotionProtocolConstants.OpcodeWrite)
                {
                    if (valueTypeCode == MotionProtocolConstants.TypeLongint)
                        entry["val_i32"] = api.PeekLongint(mailboxAddress + MotionProtocolConstants.MbOffsetValue32Or64);
                    else if (valueTypeCode == MotionProtocolConstants.TypeSmallInt)
                        entry["val_i16"] = (int)api.PeekSmallInt(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                    else if (valueTypeCode == MotionProtocolConstants.TypeBoolean)
                        entry["val_u16"] = (int)api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                    else if (valueTypeCode == MotionProtocolConstants.TypeString)
                    {
                        int stringAddress = api.PeekLongint(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                        entry["str_ptr"] = stringAddress;
                        entry["str_val"] = api.ReadControllerString(stringAddress);
                    }
                    else if (valueTypeCode == MotionProtocolConstants.TypeSingle)
                        entry["val_f32"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetValue32Or64);
                    else if (valueTypeCode == MotionProtocolConstants.TypeDouble)
                        entry["val_f64"] = api.PeekDouble(mailboxAddress + MotionProtocolConstants.MbOffsetValue32Or64);
                }
                else
                {
                    entry["dst_ptr"] = api.PeekLongint(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                }
            }
            else if (opcode == MotionProtocolConstants.OpcodeSetDecimalPlace)
            {
                entry["arg1_u16"] = (int)api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                entry["arg2_u16"] = (int)api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetArg2);
            }
            else if (opcode == MotionProtocolConstants.OpcodeShowEscape
                  || opcode == MotionProtocolConstants.OpcodeUnhandledEscape
                  || opcode == MotionProtocolConstants.OpcodeSetSelectionIndex
                  || opcode == MotionProtocolConstants.OpcodeSetLineStyle
                  || opcode == MotionProtocolConstants.OpcodeSetLineColorIndex
                  || opcode == MotionProtocolConstants.OpcodeSetBodyColorIndex)
            {
                entry["arg1_u16"] = (int)api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                if (opcode == MotionProtocolConstants.OpcodeUnhandledEscape)
                    entry["task_proc_addr"] = api.PeekLongint(taskBaseAddress + MotionProtocolConstants.TaskOffsetProcAddr);
            }
            else if (opcode == MotionProtocolConstants.OpcodeSaveDialog
                  || opcode == MotionProtocolConstants.OpcodeOpenDialog
                  || opcode == MotionProtocolConstants.OpcodeFileAssign
                  || opcode == MotionProtocolConstants.OpcodeGetVariableAddr
                  || opcode == MotionProtocolConstants.OpcodeGetTaskAddr
                  || opcode == MotionProtocolConstants.OpcodeSetCaption)
            {
                int stringAddress = api.PeekLongint(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                entry["str_ptr"] = stringAddress;
                entry["str_val"] = api.ReadControllerString(stringAddress);
            }
            else if (opcode == MotionProtocolConstants.OpcodeSetBodyColorRgb
                  || opcode == MotionProtocolConstants.OpcodeSetLineColorRgb)
            {
                entry["r"] = (int)api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetArg1);
                entry["g"] = (int)api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetArg2);
                entry["b"] = (int)api.PeekWord(mailboxAddress + MotionProtocolConstants.MbOffsetArg3);
            }
            else if (opcode == MotionProtocolConstants.OpcodeDrawLine
                  || opcode == MotionProtocolConstants.OpcodeDrawDiamond
                  || opcode == MotionProtocolConstants.OpcodeDrawRectangle
                  || opcode == MotionProtocolConstants.OpcodeDrawEllipse
                  || opcode == MotionProtocolConstants.OpcodeDrawRoundedRectangle
                  || opcode == MotionProtocolConstants.OpcodeSetCoordinateFrame)
            {
                entry["x1"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatX1);
                entry["y1"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatY1);
                entry["x2"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatX2);
                entry["y2"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatY2);
            }
            else if (opcode == MotionProtocolConstants.OpcodeDrawBitmap
                  || opcode == MotionProtocolConstants.OpcodePaintBitmap)
            {
                entry["x1"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatX1);
                entry["y1"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatY1);
                entry["x2"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatX2);
                entry["y2"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatY2);
                int stringAddress = api.PeekLongint(mailboxAddress + MotionProtocolConstants.MbOffsetBitmapPathPtr);
                entry["str_ptr"] = stringAddress;
                entry["str_val"] = api.ReadControllerString(stringAddress);
            }
            else if (opcode == MotionProtocolConstants.OpcodeDrawText)
            {
                entry["x1"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatX1);
                entry["y1"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatY1);
                int stringAddress = api.PeekLongint(mailboxAddress + MotionProtocolConstants.MbOffsetArg2);
                entry["str_ptr"] = stringAddress;
                entry["str_val"] = api.ReadControllerString(stringAddress);
            }
            else if (opcode == MotionProtocolConstants.OpcodeSetTextHeight)
            {
                entry["height"] = (double)api.PeekSingle(mailboxAddress + MotionProtocolConstants.MbOffsetFloatX1);
            }

            return entry;
        }

        private static Dictionary<string, object> HandleCommand(MotionLibApi api, Dictionary<string, object> request)
        {
            string command = GetStr(request, "cmd");
            switch (command)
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
                    string dllPath = GetStr(request, "dll_path");
                    var boundExports = api.Load(dllPath);
                    return Ok(new Dictionary<string, object>
                    {
                        { "dll_path", dllPath },
                        { "exports_bound", boundExports.Count },
                        { "mailbox_offset", api.MailboxOffset },
                    });
                }

                case "connect":
                {
                    EnsureLoaded(api);
                    short port = (short)GetInt(request, "port", 0);
                    bool useSimulation = GetBool(request, "simulation", false);
                    short errorCodeStep1 = 0;
                    int controllerIdentity = 0;

                    if (useSimulation)
                    {
                        api.InitializeServoSystem(port, MotionProtocolConstants.ServoInitSimulation, out errorCodeStep1);
                        api.SimulationMode = true;
                        api.Connected = true;
                    }
                    else
                    {
                        api.InitializeServoSystem(port, MotionProtocolConstants.ServoInitOpenPort, out errorCodeStep1);
                        if (errorCodeStep1 == MotionProtocolConstants.ServoErrNoHardware)
                        {
                            api.SimulationMode = true;
                            api.Connected = true;
                        }
                        else if (errorCodeStep1 != 0)
                        {
                            return Err("InitializeServoSystem(0x55AA) failed with error code " + errorCodeStep1);
                        }
                        else
                        {
                            controllerIdentity = api.ReportControllerIdentity();
                            short errorCodeStep2 = 0;
                            api.InitializeServoSystem(port, MotionProtocolConstants.ServoInitReadVectors, out errorCodeStep2);
                            if (errorCodeStep2 != 0 && errorCodeStep2 != MotionProtocolConstants.ServoErrNoHardware)
                                return Err("InitializeServoSystem(0x55AB) failed with error code " + errorCodeStep2);
                            api.SimulationMode = (errorCodeStep2 == MotionProtocolConstants.ServoErrNoHardware);
                            api.Connected = true;
                        }
                    }

                    api.RefreshLayout();
                    return Ok(new Dictionary<string, object>
                    {
                        { "err", (int)errorCodeStep1 },
                        { "identity", controllerIdentity },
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
                    if (api.Handle != IntPtr.Zero && api.Connected)
                    {
                        try { api.PortRelease(); } catch { }
                        api.Connected = false;
                        api.SimulationMode = false;
                    }
                    return Ok();

                case "initialize_compiler":
                    EnsureLoaded(api);
                    api.InitializeCompiler();
                    return Ok();

                case "compile":
                {
                    EnsureLoaded(api);
                    string sourcePath = GetStr(request, "source_path");
                    string workingDir = GetStr(request, "working_dir", "");
                    string previousDir = null;
                    if (!string.IsNullOrEmpty(workingDir) && Directory.Exists(workingDir))
                    {
                        previousDir = Directory.GetCurrentDirectory();
                        Directory.SetCurrentDirectory(workingDir);
                    }
                    try
                    {
                        var errorFileBuffer = new StringBuilder(MotionProtocolConstants.CompileErrorBufferChars);
                        var errorMessageBuffer = new StringBuilder(MotionProtocolConstants.CompileErrorBufferChars);
                        short errorLine, errorCol, errorCode;
                        short compileReturnCode = api.Compile(
                            sourcePath, errorFileBuffer, out errorLine, out errorCol, out errorCode, errorMessageBuffer
                        );
                        return Ok(new Dictionary<string, object>
                        {
                            { "success", compileReturnCode != 0 },
                            { "ret", (int)compileReturnCode },
                            { "err_file", errorFileBuffer.ToString() },
                            { "err_line", (int)errorLine },
                            { "err_col", (int)errorCol },
                            { "err_code", (int)errorCode },
                            { "err_msg", errorMessageBuffer.ToString() },
                        });
                    }
                    finally
                    {
                        if (previousDir != null) Directory.SetCurrentDirectory(previousDir);
                    }
                }

                case "make_symtab_mark":
                    EnsureLoaded(api);
                    if (api.MakeSymbolTableMark != null) api.MakeSymbolTableMark(GetInt(request, "mark", 1));
                    return Ok();

                case "release_symtab_mark":
                    EnsureLoaded(api);
                    if (api.ReleaseSymbolTableToMark != null) api.ReleaseSymbolTableToMark(GetInt(request, "mark", 1));
                    return Ok();

                case "write_symbol_tree":
                {
                    EnsureLoaded(api);
                    string outputPath = GetStr(request, "path");
                    api.WriteOutSymbolTreeToCStringFilename(outputPath);
                    return Ok(new Dictionary<string, object> { { "path", outputPath } });
                }

                case "write_assembly":
                {
                    EnsureLoaded(api);
                    string outputPath = GetStr(request, "path");
                    if (api.WriteOutAssemblyToCStringFilename != null)
                        api.WriteOutAssemblyToCStringFilename(outputPath);
                    return Ok(new Dictionary<string, object> { { "path", outputPath } });
                }

                case "write_object_code":
                {
                    EnsureLoaded(api);
                    string outputPath = GetStr(request, "path");
                    if (api.WriteOutObjectCodeToCStringFilename != null)
                        api.WriteOutObjectCodeToCStringFilename(outputPath);
                    return Ok(new Dictionary<string, object> { { "path", outputPath } });
                }

                case "variable_addr":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "addr", api.VariableAddr(GetStr(request, "name")) } });

                case "task_addr":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "addr", api.TaskAddr(GetStr(request, "name")) } });

                case "batch_query_symbols":
                {
                    EnsureLoaded(api);
                    var variableMap = new Dictionary<string, object>();
                    var taskMap = new Dictionary<string, object>();
                    object variablesListObj;
                    if (request.TryGetValue("variables", out variablesListObj) && variablesListObj is System.Collections.ArrayList)
                        foreach (object item in (System.Collections.ArrayList)variablesListObj)
                        {
                            string symbolName = Convert.ToString(item, CultureInfo.InvariantCulture);
                            if (!string.IsNullOrEmpty(symbolName)) variableMap[symbolName] = api.VariableAddr(symbolName);
                        }
                    object tasksListObj;
                    if (request.TryGetValue("tasks", out tasksListObj) && tasksListObj is System.Collections.ArrayList)
                        foreach (object item in (System.Collections.ArrayList)tasksListObj)
                        {
                            string symbolName = Convert.ToString(item, CultureInfo.InvariantCulture);
                            if (!string.IsNullOrEmpty(symbolName)) taskMap[symbolName] = api.TaskAddr(symbolName);
                        }
                    return Ok(new Dictionary<string, object> { { "variables", variableMap }, { "tasks", taskMap } });
                }

                case "link_control_name":
                    EnsureLoaded(api);
                    api.LinkUpControlAtName(GetStr(request, "name"), GetInt(request, "handle"));
                    return Ok();

                case "inform_host_present":
                    EnsureLoaded(api);
                    api.InformDLLThatHostIsPresent();
                    return Ok();

                case "begin_task":
                {
                    EnsureLoaded(api);
                    short escapeCode = 0;
                    api.BeginTask(GetInt(request, "addr"), ref escapeCode);
                    return Ok(new Dictionary<string, object> { { "escape_code", (int)escapeCode } });
                }

                case "execute_task":
                {
                    EnsureLoaded(api);
                    short escapeCode = 0;
                    api.ExecuteTask(GetInt(request, "addr"), GetInt(request, "timeout", 0), ref escapeCode);
                    return Ok(new Dictionary<string, object> { { "escape_code", (int)escapeCode } });
                }

                case "abort_task":
                {
                    EnsureLoaded(api);
                    short escapeCode = 0;
                    api.AbortTask(GetInt(request, "addr"), ref escapeCode);
                    return Ok(new Dictionary<string, object> { { "escape_code", (int)escapeCode } });
                }

                case "task_present":
                {
                    EnsureLoaded(api);
                    short escapeCode = 0;
                    bool isPresent = api.TaskPresent(GetInt(request, "addr"), ref escapeCode);
                    return Ok(new Dictionary<string, object> { { "present", isPresent }, { "escape_code", (int)escapeCode } });
                }

                case "shutdown_tasks":
                    EnsureLoaded(api);
                    api.ShutdownTasks();
                    return Ok();

                case "peek_byte":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (int)api.PeekByte(GetInt(request, "addr")) } });
                case "peek_word":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (int)api.PeekWord(GetInt(request, "addr")) } });
                case "peek_smallint":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (int)api.PeekSmallInt(GetInt(request, "addr")) } });
                case "peek_longint":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", api.PeekLongint(GetInt(request, "addr")) } });
                case "peek_single":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", (double)api.PeekSingle(GetInt(request, "addr")) } });
                case "peek_double":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", api.PeekDouble(GetInt(request, "addr")) } });
                case "get_string":
                    EnsureLoaded(api);
                    return Ok(new Dictionary<string, object> { { "value", api.ReadControllerString(GetInt(request, "addr")) } });

                case "batch_peek_words":
                {
                    EnsureLoaded(api);
                    var wordValues = new List<int>();
                    object addressesListObj;
                    if (request.TryGetValue("addrs", out addressesListObj) && addressesListObj is System.Collections.ArrayList)
                        foreach (object item in (System.Collections.ArrayList)addressesListObj)
                            wordValues.Add((int)api.PeekWord(Convert.ToInt32(item, CultureInfo.InvariantCulture)));
                    return Ok(new Dictionary<string, object> { { "values", wordValues } });
                }

                case "poke_byte":
                    EnsureLoaded(api);
                    api.PokeByte(GetInt(request, "addr"), (byte)GetInt(request, "value"));
                    return Ok();
                case "poke_word":
                    EnsureLoaded(api);
                    api.PokeWord(GetInt(request, "addr"), (ushort)GetInt(request, "value"));
                    return Ok();
                case "poke_smallint":
                    EnsureLoaded(api);
                    api.PokeSmallInt(GetInt(request, "addr"), (short)GetInt(request, "value"));
                    return Ok();
                case "poke_longint":
                    EnsureLoaded(api);
                    api.PokeLongint(GetInt(request, "addr"), GetInt(request, "value"));
                    return Ok();
                case "poke_single":
                    EnsureLoaded(api);
                    api.PokeSingle(GetInt(request, "addr"), (float)GetDouble(request, "value"));
                    return Ok();
                case "poke_double":
                    EnsureLoaded(api);
                    api.PokeDouble(GetInt(request, "addr"), GetDouble(request, "value"));
                    return Ok();
                case "set_string":
                    EnsureLoaded(api);
                    api.SetString(GetInt(request, "addr"), GetStr(request, "value"));
                    return Ok();

                case "batch_poke_longint":
                {
                    EnsureLoaded(api);
                    var pairs = request["items"] as System.Collections.ArrayList;
                    int writtenCount = 0;
                    if (pairs != null)
                        foreach (object entryObj in pairs)
                        {
                            var pairDict = entryObj as Dictionary<string, object>;
                            if (pairDict != null)
                            {
                                api.PokeLongint(GetInt(pairDict, "addr"), GetInt(pairDict, "value"));
                                writtenCount++;
                            }
                        }
                    return Ok(new Dictionary<string, object> { { "count", writtenCount } });
                }

                case "poll_mailboxes":
                {
                    EnsureLoaded(api);
                    if (api.TaskStride == 0) api.RefreshLayout();

                    uint statusMaskLow = (uint)api.PeekLongint(api.MailboxStatus1Addr);
                    uint statusMaskHigh = (uint)api.PeekLongint(api.MailboxStatus2Addr);
                    var entries = new List<Dictionary<string, object>>();

                    if (statusMaskLow != 0 || statusMaskHigh != 0)
                    {
                        for (int bitIndex = 0; bitIndex < MotionProtocolConstants.MailboxSlotCount; bitIndex++)
                        {
                            bool isActive = bitIndex < 32
                                ? ((statusMaskLow & (1u << bitIndex)) != 0)
                                : ((statusMaskHigh & (1u << (bitIndex - 32))) != 0);
                            if (!isActive) continue;
                            entries.Add(ReadMailboxEntry(api, bitIndex));
                        }
                    }
                    return Ok(new Dictionary<string, object>
                    {
                        { "mask1", (long)statusMaskLow },
                        { "mask2", (long)statusMaskHigh },
                        { "items", entries },
                    });
                }

                case "ack_mailbox":
                {
                    EnsureLoaded(api);
                    int bitIndex = GetInt(request, "bit");
                    int mailboxAddress = GetInt(request, "mb_base");
                    object rawValue;
                    if (request.TryGetValue("err_word", out rawValue) && rawValue != null)
                        api.PokeSmallInt(
                            mailboxAddress + MotionProtocolConstants.MbOffsetErrWord,
                            (short)Convert.ToInt32(rawValue, CultureInfo.InvariantCulture)
                        );
                    if (request.TryGetValue("arg1_word", out rawValue) && rawValue != null)
                        api.PokeWord(
                            mailboxAddress + MotionProtocolConstants.MbOffsetArg1,
                            (ushort)Convert.ToInt32(rawValue, CultureInfo.InvariantCulture)
                        );
                    if (request.TryGetValue("val_longint", out rawValue) && rawValue != null)
                        api.PokeLongint(
                            mailboxAddress + MotionProtocolConstants.MbOffsetValue32Or64,
                            Convert.ToInt32(rawValue, CultureInfo.InvariantCulture)
                        );
                    if (request.TryGetValue("dst_ptr", out rawValue) && rawValue != null)
                    {
                        int destinationAddress = Convert.ToInt32(rawValue, CultureInfo.InvariantCulture);
                        string destinationType = GetStr(request, "dst_type");
                        if (destinationType == "longint") api.PokeLongint(destinationAddress, GetInt(request, "dst_val"));
                        else if (destinationType == "smallint" || destinationType == "boolean")
                            api.PokeSmallInt(destinationAddress, (short)GetInt(request, "dst_val"));
                        else if (destinationType == "single")
                            api.PokeSingle(destinationAddress, (float)GetDouble(request, "dst_val"));
                        else if (destinationType == "double")
                            api.PokeDouble(destinationAddress, GetDouble(request, "dst_val"));
                        else if (destinationType == "string")
                            api.SetString(destinationAddress, GetStr(request, "dst_val"));
                    }
                    if (bitIndex < 32) api.PokeLongint(api.MailboxReset1Addr, unchecked((int)(1u << bitIndex)));
                    else api.PokeLongint(api.MailboxReset2Addr, unchecked((int)(1u << (bitIndex - 32))));
                    return Ok();
                }

                case "quit":
                    return Ok(new Dictionary<string, object> { { "quit", true } });

                default:
                    return Err("Unknown command: " + command);
            }
        }

        public static int Main(string[] args)
        {
            Console.InputEncoding = Encoding.UTF8;
            Console.OutputEncoding = Encoding.UTF8;

            if (args.Length >= 2 && args[0] == "--selftest")
            {
                try
                {
                    using (var api = new MotionLibApi())
                    {
                        var boundExports = api.Load(args[1]);
                        short errorCode;
                        api.InitializeServoSystem(0, MotionProtocolConstants.ServoInitSimulation, out errorCode);
                        api.RefreshLayout();
                        Console.WriteLine(Json.Serialize(new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "arch", IntPtr.Size == 4 ? "x86" : "x64" },
                            { "dll_path", args[1] },
                            { "exports_bound", boundExports.Count },
                            { "sim_init_err", (int)errorCode },
                            { "task1", api.Task1Addr },
                            { "task_stride", api.TaskStride },
                            { "mb_status1", api.MailboxStatus1Addr },
                            { "mb_status2", api.MailboxStatus2Addr },
                            { "mb_reset1", api.MailboxReset1Addr },
                            { "mb_reset2", api.MailboxReset2Addr },
                            { "mb_offset", api.MailboxOffset },
                        }));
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
                    Dictionary<string, object> response;
                    bool shouldQuit = false;
                    try
                    {
                        var request = Json.Deserialize<Dictionary<string, object>>(line);
                        if (request == null) response = Err("Invalid JSON request");
                        else
                        {
                            response = HandleCommand(api, request);
                            object quitValue;
                            if (response.TryGetValue("quit", out quitValue) && quitValue is bool && (bool)quitValue)
                                shouldQuit = true;
                        }
                    }
                    catch (Exception ex)
                    {
                        response = Err(ex.GetType().Name + ": " + ex.Message);
                    }
                    Console.WriteLine(Json.Serialize(response));
                    Console.Out.Flush();
                    if (shouldQuit) break;
                }
            }
            return 0;
        }
    }
}
