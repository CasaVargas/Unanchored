# Install the Windows app for real, use it, and uninstall it. For the throwaway
# build machine only: it installs for every user and makes a test account.
#
#   try_installer.ps1 -Msi FILE.msi -Screenshot OUT.png
#
# Checks: the silent install, the self-test, the self-test as a user whose name
# has a non-ASCII letter, the window and the core behind it, that closing the
# window leaves nothing running, and that uninstalling removes the app but keeps
# the data folder. Never contacts a printer.
param(
    [Parameter(Mandatory)] [string] $Msi,
    [Parameter(Mandatory)] [string] $Screenshot
)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'Runs on GitHub Actions only' }

$app = Join-Path $env:ProgramFiles 'Unanchored'
$exe = Join-Path $app 'unanchored.exe'
$data = Join-Path $env:LOCALAPPDATA 'Unanchored'
$log = Join-Path $env:RUNNER_TEMP 'msi.log'

function Invoke-Msi([string[]] $Options) {
    $run = Start-Process msiexec.exe -ArgumentList ($Options + @('/qn', '/norestart', '/l*v', "`"$log`"")) -Wait -PassThru
    if ($run.ExitCode -ne 0) {
        Get-Content $log -Tail 60
        throw "msiexec $($Options[0]) failed with exit code $($run.ExitCode)"
    }
}

function Test-Self([string] $Label, [hashtable] $As = @{}) {
    $out = Join-Path $env:PUBLIC "$Label-out.txt"
    $err = Join-Path $env:PUBLIC "$Label-err.txt"
    $run = Start-Process $exe -ArgumentList '--self-test' -WorkingDirectory $app -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err @As
    $null = $run.Handle     # keeps the exit code readable after the process ends
    if (-not $run.WaitForExit(120000)) { throw "self-test ($Label) did not finish" }
    $text = (Get-Content $out -Raw) + (Get-Content $err -Raw)
    Write-Host "self-test ($Label): exit code $($run.ExitCode)`n$text"
    if ($run.ExitCode -ne 0 -or $text -notmatch 'self-test ok') { throw "self-test ($Label) failed" }
}

function Get-AppProcess {
    Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like "$app\*" }
}

function Wait-Until([string] $What, [int] $Seconds, [scriptblock] $Check) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        if (& $Check) { return }
        Start-Sleep -Seconds 1
    }
    throw "Timed out: $What"
}

Write-Host '== Install'
Invoke-Msi @('/i', "`"$Msi`"")
if (-not (Test-Path $exe)) { throw "$exe is missing after the install" }

Write-Host '== Self-test'
Test-Self 'installed'
if (-not (Test-Path $data)) { throw "No data folder at $data" }

Write-Host '== Self-test as a user with a non-ASCII name'
$name = "J$([char]0xF6)rg"
$password = ConvertTo-SecureString "Aa1!$([guid]::NewGuid())" -AsPlainText -Force
$null = New-LocalUser -Name $name -Password $password
Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $name
$login = @{ Credential = [pscredential]::new($name, $password); LoadUserProfile = $true }
# The first program makes the profile folder. A real login points these variables
# into it; a program started from this account would keep this account's folders.
Start-Process cmd.exe -ArgumentList '/c', 'exit' -WorkingDirectory $app -Wait @login
$sid = (Get-LocalUser $name).SID.Value
$profileFolder = (Get-CimInstance Win32_UserProfile | Where-Object SID -eq $sid).LocalPath
if (-not $profileFolder) { throw 'Windows made no profile folder' }
Write-Host "Profile folder: $profileFolder"
$local = Join-Path $profileFolder 'AppData\Local'
Test-Self 'non-ascii' ($login + @{ Environment = @{
    USERNAME = $name; USERPROFILE = $profileFolder; HOMEPATH = $profileFolder.Substring(2)
    LOCALAPPDATA = $local; APPDATA = Join-Path $profileFolder 'AppData\Roaming'
    TEMP = Join-Path $local 'Temp'; TMP = Join-Path $local 'Temp'
} })
if (-not (Test-Path (Join-Path $profileFolder 'AppData\Local\Unanchored'))) { throw 'No data folder for that user' }

Write-Host '== Open the window'
$window = Start-Process $exe -PassThru
Wait-Until 'the window and the core' 60 {
    $window.Refresh()
    $window.MainWindowTitle -like '*Unanchored*' -and
        (Get-AppProcess | Where-Object Name -eq 'python.exe')
}
$core = (Get-AppProcess | Where-Object Name -eq 'python.exe' | Select-Object -First 1).ProcessId
Wait-Until 'the core listening' 60 { Get-NetTCPConnection -State Listen -OwningProcess $core -ErrorAction Ignore }
$listening = @(Get-NetTCPConnection -State Listen -OwningProcess $core)
$listening | ForEach-Object { Write-Host "The core listens on $($_.LocalAddress)" }
if ($listening | Where-Object LocalAddress -ne '127.0.0.1') { throw 'The core listens beyond this computer' }
Start-Sleep -Seconds 10     # let the dashboard draw
Add-Type -AssemblyName System.Drawing, System.Windows.Forms
$area = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$picture = [System.Drawing.Bitmap]::new($area.Width, $area.Height)
[System.Drawing.Graphics]::FromImage($picture).CopyFromScreen($area.Location, [System.Drawing.Point]::Empty, $area.Size)
$picture.Save($Screenshot)

Write-Host '== Close the window'
if (-not $window.CloseMainWindow()) { throw 'The window did not take the close request' }
Wait-Until 'everything stopped' 30 { -not (Get-AppProcess) }

Write-Host '== Uninstall'
Invoke-Msi @('/x', "`"$Msi`"")
if (Test-Path $exe) { throw 'The app is still there after the uninstall' }
if (-not (Test-Path $data)) { throw 'The uninstall removed the data folder' }
Write-Host 'All installer checks passed'
