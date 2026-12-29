# Calibration and deployment

## Portal

Use [the AUT student portal](https://portal.aut.ac.ir/browser/fa/#/auth/login) and choose **ورود از درگاه سامانه یکپارچه**. It opens [AUT Single Sign-On](https://accounts.aut.ac.ir/cas/login). AUTopilot recognizes the public CAS login form and submits saved credentials only there. When a challenge or an unrecognized form appears, open local browser setup and complete it yourself.

For a stable weekly timetable, use **Import Open Report** whenever you want to replace the saved timetable. Navigate to the weekly Behestan report in the dedicated Chrome window, leave the report open, then select **Finish Browser Setup**. The report's structured title attributes supply exact times, course codes and groups. This setup keeps periodic refresh disabled by default.

To automate opening the report later, inspect the signed-in weekly schedule in Chrome DevTools. Enter only stable DOM selectors. An element that exists on the sign-in page is unsuitable as a signed-in marker.

- `schedule_url` is an optional stable portal URL. Leave it blank when the schedule must be reached through menu clicks.
- `ready` identifies a visible signed-in state before those clicks. When using a direct schedule URL, the marker can be on the schedule page.
- `navigation` is a list of click targets after sign-in.
- `rows` selects the timetable rows. A target uses `{"selector":"…"}`; add `"frames":["…"]` when the element lives inside an iframe.
- `layout` is `behestan` for the observed AUT report 1857. If it opens a new window, set `report_popup` to the final report-opening control. Other supported layouts are `grid` for a cell layout with weekdays in the first DOM column and paired start/end labels in the header, or `rows` for a schedule with one class per row.
- In `grid` mode include the header. Horizontal spans are used to derive time ranges. Class names and groups come from the first line in each class cell. Additional room or exam lines do not determine class times.
- In `rows` mode omit the header and supply zero-based `columns` for `name`, `day`, `start`, and `end`. Optional columns are `code`, `group`, `instructor`, and `semester`.
- `semester` is an optional stable semester label. `semester_target` can read it from an element containing only the semester label.

A failed, empty, or malformed import keeps the previous schedule. Refresh preserves mappings and corrections for stable class identities. Imported classes missing from the new schedule become inactive. A confirmed course mapping applies to all meetings of the same course and group in the same semester. Each meeting has its own date override. A change in course identity may require mapping review.

## Course mappings and classroom validation

Each mapping contains `platform`, `course_url`, `ready`, and `workflow`. Use a stable URL on the selected LMS host, with session parameters removed. `ready` identifies the authenticated course page. An optional `login` target opens CAS from the LMS. An optional `available` target identifies an enabled classroom launch control.

Record a workflow from the Configuration tab, add known classroom hosts before recording, then choose **Finish Browser Setup** and **Review Recording**. The recorder proposes clicks on elements with stable IDs and select-box choices. Add steps by hand when a control lacks a stable ID or when the workflow needs explicit waits or tab switches. Review identifiers and labels before saving or sharing. Authentication fields and form interactions are excluded. Course discovery requires a calibrated signed-in course-list URL and selector on each platform. Suggestions use normalized exact titles or course codes when available. Confirm the intended course before saving.

A course mapping can be saved before its first live session. Without a recorded workflow, the worker opens the course on schedule for manual joining and closes its window at the end of the class.

A workflow contains:

- `classroom_hosts`, a list of exact HTTPS classroom hostnames observed during setup.
- `steps`, a list of `{"action":"click","target":{"selector":"…"}}`, `wait`, `select` with an `option` label, or `{"action":"tab"}` for a newly opened tab. Targets can contain an ordered `frames` selector list.
- `connected`, a specific indicator that shows the classroom is connected. A course title, join button, or loading screen is insufficient.
- Optional `disconnected`, an explicit lost-connection indicator.

For BigBlueButton, review the visible **Listen Only** control and select it directly when available. Chrome's dedicated profile defaults to blocking microphone and camera access. Configure the workflow around the legitimate classroom UI. Exclude participation, attendance confirmation, and quiz controls.

A dry run opens the selected course through its calibrated login flow and validates the saved workflow structure without clicking the join steps. A live test runs for up to three minutes. Use **Stop Current Session** to cancel retries and close the automated session. When classes overlap, the earlier run has priority and the other run is recorded as cancelled with a conflict event. Use date overrides to resolve conflicts in advance.

## OS scheduling

Use **Automatic joining** on the Dashboard or in the tray menu to turn automatic classroom sessions on or off. The saved schedule repeats until the next import.

On macOS, AUTopilot registers a per-user LaunchAgent and uses `caffeinate` for active sessions. A sleeping Mac requires a separate supported wake mechanism. Automatic sleep is available only on Windows.

On Windows, Task Scheduler runs the worker as the signed-in user, with one maintenance task and a separate wake task for mapped class sessions. The physical PC, firmware and power plan determine which sleep states and wake timers work. Check the schedule and available sleep states with Power Diagnostics, then test a mapped class from sleep under your normal lock-screen settings. Keep the deployment directory in place while tasks are registered.

Automatic sleep is opt-in. It requires the Windows wake trigger to match the class wake time, sufficiently long input inactivity, and a confirmed next wake trigger when another class is scheduled. A worker started manually or from routine maintenance leaves the machine awake. Windows wake support applies to compatible sleep states.

## Transfer and support

Use **Export Mappings** and **Import Mappings** to move reviewed mappings and workflows. Import the university schedule on both machines so stable course identities match. Keep the transfer file outside Git and review selectors for personal labels. The transfer excludes the portal cache, browser profile, credentials, and Telegram configuration.

After cloning on Windows, configure credentials again and establish a fresh Chrome session. Validate the portal refresh and both real LMS workflows on each machine before relying on unattended operation.
