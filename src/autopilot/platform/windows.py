"""Interactive-user tasks and power APIs for Windows."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys

AWAKE_TASK = "AUTopilot-Maintenance"
WAKE_TASK = "AUTopilot-Wake"


def powershell(script, **values):
    return subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
         "$ErrorActionPreference = 'Stop'\n" + script],
        env={**os.environ, **{f"AUTOPILOT_{key}": str(value) for key, value in values.items()}},
        check=True, capture_output=True, text=True, timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout


def worker_command():
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker"]
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    return [str(pythonw if pythonw.exists() else python), "-m", "autopilot.worker"]


def register(store, now, slots):
    command = worker_command()
    next_wakes = [
        slot.wake_at(store.get("wake_minutes")).astimezone().isoformat()
        for slot in slots if slot.wake_at(store.get("wake_minutes")) > now
    ][:24] if store.get("enabled") else []
    signature = [command, next_wakes, store.get("startup")]
    if store.get("windows_registration") == signature:
        return
    powershell(r"""
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$awake = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 12)
$wake = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 12)
$action = New-ScheduledTaskAction -Execute $env:AUTOPILOT_EXE -Argument $env:AUTOPILOT_ARGS
$daily = New-ScheduledTaskTrigger -Daily -At '00:00'
$repeat = New-ScheduledTaskTrigger -Once -At '00:00' `
    -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 1)
$daily.Repetition = $repeat.Repetition
$awakeTriggers = @($daily)
if ($env:AUTOPILOT_START -eq 'True') {
    $awakeTriggers += New-ScheduledTaskTrigger -AtLogOn -User $user
}
if (-not (Get-ScheduledTask -TaskName AUTopilot-Maintenance -ErrorAction SilentlyContinue) -or
    $env:AUTOPILOT_REBUILD -eq 'True') {
    Register-ScheduledTask -TaskName AUTopilot-Maintenance -Action $action -Trigger $awakeTriggers `
        -Principal $principal -Settings $awake -Force | Out-Null
}
$times = ConvertFrom-Json -InputObject $env:AUTOPILOT_TIMES
$wakeTriggers = @($times | ForEach-Object {
    New-ScheduledTaskTrigger -Once -At ([DateTimeOffset]::Parse($_).LocalDateTime)
})
if ($wakeTriggers.Count -gt 0) {
    $wakeAction = New-ScheduledTaskAction -Execute $env:AUTOPILOT_EXE -Argument ($env:AUTOPILOT_ARGS + ' --wake')
    Register-ScheduledTask -TaskName AUTopilot-Wake -Action $wakeAction -Trigger $wakeTriggers `
        -Principal $principal -Settings $wake -Force | Out-Null
} elseif (Get-ScheduledTask -TaskName AUTopilot-Wake -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName AUTopilot-Wake -Confirm:$false
}
""", EXE=command[0], ARGS=subprocess.list2cmdline(command[1:]), TIMES=json.dumps(next_wakes),
        START=store.get("startup"), REBUILD=not store.get("windows_registration") or
        store.get("windows_registration")[::2] != signature[::2])
    store.save(windows_registration=signature)


def wake_registered(when):
    return powershell(r"""
$task = Get-ScheduledTask -TaskName AUTopilot-Wake
$expected = [DateTimeOffset]::Parse($env:AUTOPILOT_EXPECTED)
if (-not $task.Settings.WakeToRun -or $task.State -eq 'Disabled') { return }
foreach ($trigger in $task.Triggers) {
    if ($trigger.Enabled -and [Math]::Abs(
        ([DateTimeOffset]::Parse($trigger.StartBoundary) - $expected).TotalSeconds
    ) -le 1) { 'verified'; break }
}
""", EXPECTED=when.isoformat()).strip() == "verified"


@contextmanager
def keep_awake():
    kernel = ctypes.windll.kernel32
    kernel.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    kernel.SetThreadExecutionState.restype = wintypes.DWORD
    if not kernel.SetThreadExecutionState(0x80000001):
        raise OSError("Could not set the Windows system-required power request")
    try:
        yield
    finally:
        kernel.SetThreadExecutionState(0x80000000)


def idle_seconds():
    class LastInput(ctypes.Structure):
        _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]

    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    ctypes.windll.kernel32.GetTickCount.restype = wintypes.DWORD
    return ((ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000


def suspend():
    if not ctypes.windll.powrprof.SetSuspendState(False, False, False):
        raise OSError("Windows declined the sleep request")


def diagnostics():
    output = []
    for arguments in (["/a"], ["/waketimers"], ["/query", "SCHEME_CURRENT", "SUB_SLEEP", "RTCWAKE"]):
        result = subprocess.run(["powercfg.exe", *arguments], capture_output=True, text=True,
                                timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        output.append(result.stdout + result.stderr)
    output.append(powershell("""
Get-ScheduledTask -TaskName 'AUTopilot-*' | Select-Object TaskName, State,
    @{N='WakeToRun';E={$_.Settings.WakeToRun}} | Format-Table
Get-ScheduledTask -TaskName 'AUTopilot-*' | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime, LastTaskResult | Format-Table
"""))
    return "\n".join(output)
