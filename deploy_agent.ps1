<#
.SYNOPSIS
    CyberSentinel Agent — Enterprise IT Deployment Script

.DESCRIPTION
    Deploys the CyberSentinel monitoring agent to an employee's Windows machine.
    This script is designed to be run by the client's IT Administrator.

    What this script does:
      1. Prompts for the backend server IP address
      2. Patches config.json with the correct server IP
      3. Copies the agent to C:\Program Files\SentinelX_Agent\
      4. Creates a Scheduled Task for silent auto-start at boot
      5. Launches the agent immediately

    The employee will see a one-time consent dialog on first run.
    After consent, the agent runs invisibly in the background.

.NOTES
    PREREQUISITES:
      - The compiled agent folder (from build_agent.bat) must be in
        the same directory as this script
      - Must be run as Administrator (the script self-elevates if needed)
      - Windows 10 / 11 (64-bit)

    USAGE:
      Right-click this file → "Run with PowerShell"
      Or from an elevated terminal:
        powershell -ExecutionPolicy Bypass -File deploy_agent.ps1

.EXAMPLE
    PS C:\> .\deploy_agent.ps1
    ====================================================
     CyberSentinel Agent — IT Deployment Tool
    ====================================================
    Enter the internal IP address of the SentinelX Backend Server: 192.168.1.100
    [OK] config.json patched: backend_url = http://192.168.1.100:8000
    [OK] Agent installed to C:\Program Files\SentinelX_Agent\
    [OK] Scheduled Task created: SentinelX_Agent (runs at boot as SYSTEM)
    [OK] Agent launched. Deployment complete.
#>

# ==============================================================
# REQUIRE ADMINISTRATOR PRIVILEGES
# ==============================================================
# If the script was launched without admin rights, it re-launches
# itself in an elevated PowerShell window automatically.
# ==============================================================

#Requires -RunAsAdministrator

$ErrorActionPreference = "Stop"

function Write-Banner {
    Write-Host ""
    Write-Host "  ====================================================" -ForegroundColor Cyan
    Write-Host "   CyberSentinel Agent — IT Deployment Tool" -ForegroundColor Cyan
    Write-Host "  ====================================================" -ForegroundColor Cyan
    Write-Host ""
}

function Write-Step {
    param([string]$Message)
    Write-Host "  [OK] " -ForegroundColor Green -NoNewline
    Write-Host $Message
}

function Write-Fail {
    param([string]$Message)
    Write-Host "  [FAIL] " -ForegroundColor Red -NoNewline
    Write-Host $Message
}

# ==============================================================
# CONFIGURATION
# ==============================================================

$AgentFolderName = "SentinelX_Agent"
$InstallPath     = "C:\Program Files\$AgentFolderName"
$ExeName         = "$AgentFolderName.exe"
$TaskName        = "SentinelX_Agent"
$TaskDescription = "CyberSentinel Endpoint Monitoring Agent — starts silently at boot"

# The source folder: either dist\SentinelX_Agent\ in the current dir,
# or the current directory itself if we're already inside it
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition

if (Test-Path "$ScriptDir\dist\$AgentFolderName") {
    $SourcePath = "$ScriptDir\dist\$AgentFolderName"
} elseif (Test-Path "$ScriptDir\$ExeName") {
    $SourcePath = $ScriptDir
} elseif (Test-Path "$ScriptDir\$AgentFolderName") {
    $SourcePath = "$ScriptDir\$AgentFolderName"
} else {
    Write-Banner
    Write-Fail "Cannot find the compiled agent folder."
    Write-Host "  Expected one of:" -ForegroundColor Yellow
    Write-Host "    $ScriptDir\dist\$AgentFolderName\"
    Write-Host "    $ScriptDir\$AgentFolderName\"
    Write-Host "    $ScriptDir\$ExeName"
    Write-Host ""
    Write-Host "  Make sure you ran build_agent.bat first and this script"
    Write-Host "  is in the same directory as the build output."
    Write-Host ""
    Read-Host "Press Enter to exit"
    exit 1
}

# ==============================================================
# STEP 0: DISPLAY BANNER & COLLECT SERVER IP
# ==============================================================

Write-Banner

# Prompt the IT admin for the backend server IP
$ServerIP = Read-Host "  Enter the internal IP address of the SentinelX Backend Server"

# Validate the IP input
if ([string]::IsNullOrWhiteSpace($ServerIP)) {
    Write-Fail "No IP address provided. Aborting."
    Read-Host "Press Enter to exit"
    exit 1
}

# Strip whitespace, protocol prefixes, and port if accidentally included
$ServerIP = $ServerIP.Trim()
$ServerIP = $ServerIP -replace "^https?://", ""
$ServerIP = $ServerIP -replace ":\d+$", ""

# Basic IP format validation (IPv4)
if ($ServerIP -notmatch "^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$") {
    Write-Fail "Invalid IP address format: '$ServerIP'"
    Write-Host "  Expected format: 192.168.1.100" -ForegroundColor Yellow
    Read-Host "Press Enter to exit"
    exit 1
}

Write-Host ""

# ==============================================================
# STEP 1: PATCH config.json WITH THE SERVER IP
# ==============================================================
# Replaces any existing IP in the backend_url field with the
# admin-provided IP. Handles both the default dev IP and 127.0.0.1.
# ==============================================================

$ConfigPath = Join-Path $SourcePath "config.json"

if (-not (Test-Path $ConfigPath)) {
    # If config.json is inside _internal (PyInstaller --onedir puts data there)
    $InternalConfig = Join-Path $SourcePath "_internal\config.json"
    if (Test-Path $InternalConfig) {
        $ConfigPath = $InternalConfig
    } else {
        Write-Fail "config.json not found at: $ConfigPath"
        Read-Host "Press Enter to exit"
        exit 1
    }
}

try {
    $ConfigContent = Get-Content -Path $ConfigPath -Raw -Encoding UTF8
    $ConfigJson = $ConfigContent | ConvertFrom-Json

    # Build the new backend URL
    $NewBackendUrl = "http://${ServerIP}:8000"

    # Store the old URL for the log message
    $OldBackendUrl = $ConfigJson.backend_url

    # Patch the backend_url field
    $ConfigJson.backend_url = $NewBackendUrl

    # Write back with proper JSON formatting
    $ConfigJson | ConvertTo-Json -Depth 10 | Set-Content -Path $ConfigPath -Encoding UTF8

    Write-Step "config.json patched: backend_url = $NewBackendUrl"
    if ($OldBackendUrl -ne $NewBackendUrl) {
        Write-Host "         (was: $OldBackendUrl)" -ForegroundColor DarkGray
    }
}
catch {
    Write-Fail "Failed to patch config.json: $_"
    Read-Host "Press Enter to exit"
    exit 1
}

# ==============================================================
# STEP 2: STOP ANY EXISTING AGENT PROCESS
# ==============================================================
# If an older version is already running, stop it cleanly before
# overwriting the files.
# ==============================================================

$RunningProcess = Get-Process -Name $AgentFolderName -ErrorAction SilentlyContinue
if ($RunningProcess) {
    try {
        $RunningProcess | Stop-Process -Force
        Start-Sleep -Seconds 2
        Write-Step "Stopped existing agent process (PID: $($RunningProcess.Id))"
    }
    catch {
        Write-Host "  [WARN] Could not stop existing process: $_" -ForegroundColor Yellow
    }
}

# ==============================================================
# STEP 3: COPY AGENT TO PROGRAM FILES
# ==============================================================
# Silently copies the entire compiled agent folder to:
#   C:\Program Files\SentinelX_Agent\
# Overwrites any previous installation.
# ==============================================================

try {
    # Remove old installation if it exists
    if (Test-Path $InstallPath) {
        Remove-Item -Path $InstallPath -Recurse -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 1
    }

    # Copy the entire agent folder
    Copy-Item -Path $SourcePath -Destination $InstallPath -Recurse -Force

    # Verify the executable exists in the install path
    $InstalledExe = Join-Path $InstallPath $ExeName
    if (-not (Test-Path $InstalledExe)) {
        throw "Executable not found after copy: $InstalledExe"
    }

    Write-Step "Agent installed to $InstallPath"
}
catch {
    Write-Fail "Failed to install agent: $_"
    Read-Host "Press Enter to exit"
    exit 1
}

# ==============================================================
# STEP 4: CREATE WINDOWS SCHEDULED TASK
# ==============================================================
# Creates a task that:
#   - Runs at system boot (before any user logs in)
#   - Runs as SYSTEM (highest privileges, invisible to the user)
#   - Restarts automatically if the process crashes
#   - Starts with a 30-second delay to let the network come up
# ==============================================================

try {
    # Remove existing task if present (idempotent re-deployment)
    $ExistingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($ExistingTask) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "         Removed previous scheduled task" -ForegroundColor DarkGray
    }

    # Define the task action: run the exe from the install directory
    $Action = New-ScheduledTaskAction `
        -Execute (Join-Path $InstallPath $ExeName) `
        -WorkingDirectory $InstallPath

    # Define the trigger: at system startup with a 30s delay
    # The delay ensures the network stack is fully initialized
    $Trigger = New-ScheduledTaskTrigger -AtStartup
    $Trigger.Delay = "PT30S"

    # Define the principal: run as SYSTEM, invisible
    $Principal = New-ScheduledTaskPrincipal `
        -UserId "NT AUTHORITY\SYSTEM" `
        -LogonType ServiceAccount `
        -RunLevel Highest

    # Define settings: restart on failure, don't stop on idle,
    # allow running on battery (for laptops)
    $Settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit (New-TimeSpan -Days 0) `
        -Hidden

    # Register the task
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Description $TaskDescription `
        -Action $Action `
        -Trigger $Trigger `
        -Principal $Principal `
        -Settings $Settings `
        -Force | Out-Null

    Write-Step "Scheduled Task created: $TaskName (runs at boot as SYSTEM)"
}
catch {
    Write-Fail "Failed to create Scheduled Task: $_"
    Write-Host "  The agent was installed but won't auto-start." -ForegroundColor Yellow
    Write-Host "  You can manually create the task in Task Scheduler." -ForegroundColor Yellow
}

# ==============================================================
# STEP 5: ADD FIREWALL RULE (OUTBOUND)
# ==============================================================
# Ensure the agent can reach the backend server through Windows Firewall.
# ==============================================================

try {
    $FwRuleName = "SentinelX Agent Outbound"
    $ExistingFwRule = Get-NetFirewallRule -DisplayName $FwRuleName -ErrorAction SilentlyContinue
    if (-not $ExistingFwRule) {
        New-NetFirewallRule `
            -DisplayName $FwRuleName `
            -Direction Outbound `
            -Action Allow `
            -Program (Join-Path $InstallPath $ExeName) `
            -Profile Domain,Private `
            -Enabled True | Out-Null
        Write-Step "Firewall rule created: $FwRuleName"
    } else {
        Write-Step "Firewall rule already exists: $FwRuleName"
    }
}
catch {
    Write-Host "  [WARN] Could not create firewall rule: $_" -ForegroundColor Yellow
    Write-Host "         The agent may still work if outbound is not blocked." -ForegroundColor DarkGray
}

# ==============================================================
# STEP 6: LAUNCH THE AGENT IMMEDIATELY
# ==============================================================
# Start the agent right now without waiting for a reboot.
# The consent dialog will appear on the employee's screen on first run.
# ==============================================================

try {
    Start-Process -FilePath (Join-Path $InstallPath $ExeName) `
                  -WorkingDirectory $InstallPath `
                  -WindowStyle Hidden

    Write-Step "Agent launched. Employee will see the consent dialog on first run."
}
catch {
    Write-Host "  [WARN] Could not launch agent: $_" -ForegroundColor Yellow
    Write-Host "         It will start automatically on next reboot." -ForegroundColor DarkGray
}

# ==============================================================
# DEPLOYMENT COMPLETE
# ==============================================================

Write-Host ""
Write-Host "  ====================================================" -ForegroundColor Green
Write-Host "   DEPLOYMENT COMPLETE" -ForegroundColor Green
Write-Host "  ====================================================" -ForegroundColor Green
Write-Host ""
Write-Host "   Installed To:    $InstallPath" -ForegroundColor White
Write-Host "   Backend Server:  http://${ServerIP}:8000" -ForegroundColor White
Write-Host "   Auto-Start:      Scheduled Task '$TaskName' (at boot)" -ForegroundColor White
Write-Host ""
Write-Host "   The agent is now running. On the employee's first" -ForegroundColor DarkGray
Write-Host "   session, they will see a consent dialog. After they" -ForegroundColor DarkGray
Write-Host "   accept, monitoring begins silently." -ForegroundColor DarkGray
Write-Host ""
Write-Host "   To verify on the backend:" -ForegroundColor DarkGray
Write-Host "     http://${ServerIP}:8000  →  Overview tab" -ForegroundColor DarkGray
Write-Host ""
Write-Host "  ====================================================" -ForegroundColor Green
Write-Host ""
Read-Host "  Press Enter to exit"
