$ErrorActionPreference = "Stop"
$csc = "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
    throw "Could not find .NET Framework 4.x csc.exe at $csc"
}
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$cs = Join-Path $here "MotionBridge32.cs"
$out = Join-Path $here "MotionBridge32.exe"
& $csc /nologo /platform:x86 /optimize+ /reference:System.Web.Extensions.dll "/out:$out" "$cs"
Write-Host "Built $out"
