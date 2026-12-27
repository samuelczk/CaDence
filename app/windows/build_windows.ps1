# Build the Windows app on Windows itself, with the C# compiler that is part of Windows.
# Started by build_windows.bat. Makes dist\iNeuron-NetSync.exe. Keep this file plain ASCII.
# (On a Mac, build_windows.sh makes the same program with Mono.)
$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
$Repo = Split-Path -Parent (Split-Path -Parent $Here)
$Out = Join-Path $Repo 'dist'
$Csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $Csc)) { $Csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
if (-not (Test-Path $Csc)) { throw 'The C# compiler that comes with Windows (.NET Framework 4) was not found.' }

$Version = (Get-Content (Join-Path $Repo 'app\VERSION') -Raw).Trim()
$Build = "$Version." + (Get-Date -Format 'yyyyMMddHHmmss')
$Work = Join-Path ([IO.Path]::GetTempPath()) ("cnp_build_" + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $Work, $Out | Out-Null
Write-Host "==> building iNeuron-NetSync for Windows $Version (build $Build)"
try {
    # 1. the pipeline's code, packed with forward slashes in the names
    $skip = @('.git', 'dist', '.github', '.claude', '__pycache__')
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zipPath = Join-Path $Work 'code.zip'
    $zip = [IO.Compression.ZipFile]::Open($zipPath, 'Create')
    try {
        $root = (Resolve-Path $Repo).Path.TrimEnd('\') + '\'
        # Every file git would ship (tracked or new, not ignored), as build_windows.sh does.
        # Without git: every file outside a few folders, so build from a clean download then.
        $names = @()
        if (Get-Command git -ErrorAction SilentlyContinue) {
            $names = @(& git -C $Repo -c core.quotepath=off ls-files --cached --others --exclude-standard)
            if ($LASTEXITCODE -ne 0) { $names = @() }
        }
        if ($names.Count -eq 0) {
            Write-Host '    (git not found here: packing every file in the folder)'
            $names = @(Get-ChildItem -Path $Repo -Recurse -File -Force | ForEach-Object {
                $_.FullName.Substring($root.Length).Replace('\', '/') })
        }
        foreach ($rel in $names) {
            $bad = $false
            foreach ($p in $rel.Split('/')) { if ($skip -contains $p) { $bad = $true } }
            if ($rel -eq 'gui/settings.local.json') { $bad = $true }
            $full = Join-Path $Repo $rel.Replace('/', '\')
            if ($bad -or -not (Test-Path -LiteralPath $full -PathType Leaf)) { continue }
            $entry = $zip.CreateEntry($rel)
            $dst = $entry.Open()
            try {
                if ($rel -eq 'app/VERSION') {
                    $bytes = [Text.Encoding]::ASCII.GetBytes($Build + "`n")
                    $dst.Write($bytes, 0, $bytes.Length)
                } else {
                    $src = [IO.File]::OpenRead($full)
                    try { $src.CopyTo($dst) } finally { $src.Dispose() }
                }
            } finally { $dst.Dispose() }
        }
    } finally { $zip.Dispose() }
    $buildTxt = Join-Path $Work 'build.txt'
    [IO.File]::WriteAllText($buildTxt, $Build)

    # 2. the program
    $exe = Join-Path $Out 'iNeuron-NetSync.exe'
    & $Csc /nologo /optimize+ /target:winexe /platform:anycpu "/out:$exe" `
        "/win32icon:$(Join-Path $Here 'icon.ico')" `
        /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll `
        /r:System.Web.Extensions.dll /r:System.Management.dll `
        "/resource:$zipPath,code.zip" "/resource:$buildTxt,build.txt" (Join-Path $Here 'Launcher.cs')
    if ($LASTEXITCODE -ne 0) { throw 'The program did not compile.' }
    Write-Host "==> done: $exe (not signed)"
} finally {
    Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue
}
