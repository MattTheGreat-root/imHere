# AUTopilot

A local desktop scheduler for online classes at Amirkabir University of Technology. AUTopilot uses an installed copy of Google Chrome, keeps credentials in the OS credential vault, and interprets class dates and times in Asia/Tehran.

## Install

On macOS, install Chrome and Python 3.12 or later, clone the repository, and run:

```sh
./scripts/install-macos.sh
.venv/bin/python -m autopilot
```

On Windows, install Chrome and Python 3.12 or later, then open PowerShell under the same Windows account that will run classes:

```powershell
git clone https://github.com/MattTheGreat-root/imHere.git
cd imHere
.\scripts\install-windows.ps1
.\.venv\Scripts\pythonw.exe -m autopilot
```

## First setup

1. In **Configuration**, save your university credentials locally. Open the portal with **Test Portal Login** and complete any sign-in prompt in the dedicated Chrome window. Use **Finish Browser Setup** when done.
2. Use **Import Open Report**, open the Behestan weekly report in Chrome, then select **Finish Browser Setup**. Review the imported schedule and set semester dates in **Settings**. AUTopilot reuses the saved timetable for the semester.
3. Save each course mapping and record a classroom workflow as needed. Review the steps and confirm the in-class connection indicator.
4. Run **Dry Run** to verify the course page and workflow configuration. Run **Test Run** when an actual classroom is available to verify joining and monitoring.
5. Optionally configure Telegram and send a test. Select the desired notification events in **Settings**.
6. Enable automatic scheduling and choose **Save and Register Scheduler**. Use **Power Diagnostics** on Windows and validate sleep and wake on the intended PC.

See the [calibration and deployment guide](docs/calibration.md) for the JSON fields, schedule layouts, and power limits.

## Verification and limits

The public CAS form and both LMS homepages were inspected. The live Behestan weekly report supplied the local timetable. Automatic replay of portal navigation is optional and requires calibration. Real course mappings, classroom selectors, and live connection and reconnection require calibration with the authorized university account. Windows wake and sleep behavior require testing on the target PC. The Mac LaunchAgent runs while the user session is awake.

SQLite, the private Chrome profile, and rotating logs live in the OS application data directory. Configure credentials separately on each computer. Mapping transfer is optional and contains reviewed course URLs and workflow definitions. Keep this transfer file private.

Run tests with `python -m pytest` in the project environment. Build a native distribution with `python -m PyInstaller --noconfirm scripts/packaging.spec` on the target operating system. Keep the entire output directory or macOS application bundle together. Re-register scheduling after moving the installed application.
