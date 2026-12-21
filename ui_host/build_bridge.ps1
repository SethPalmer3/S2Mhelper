$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$csc = "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
    throw "Could not find 32-bit C# compiler at $csc"
}
& $csc /nologo /platform:x86 /optimize+ /reference:System.Web.Extensions.dll "/out:$dir\MotionBridge32.exe" "$dir\MotionBridge32.cs"
if ($LASTEXITCODE -ne 0) {
    throw "Compilation failed with exit code $LASTEXITCODE"
}
Write-Host "Built $dir\MotionBridge32.exe (x86)"
