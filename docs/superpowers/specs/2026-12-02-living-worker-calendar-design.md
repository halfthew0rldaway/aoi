# AOI Living Worker and Calendar Design

## Intent

Make AOI’s background work observable and its calendar useful without creating activity that did not happen or copying mutable tasks into a second store. The interface should make active work legible, keep inactive services calm, and let Bleu manage a schedule through AOI or Friday.

## Goals

- Show real execution state, stage, elapsed time, work units, last result, errors, resource deferral, and schedule where the underlying system provides them.
- Inspect real automation stages in a compact workflow view.
- Provide month, week, day, and agenda calendar views with creation, editing, drag/drop, resizing, recurrence, search, and filters.
- Keep PocketDock authoritative for tasks, AOI’s existing event store authoritative for AOI events, and Google authoritative for imported Google events.
- Let calendar actions and Friday use the same schedule and task interfaces.
- Show a 4-week or 12-week activity city derived from persisted execution records. Use counts by operation category; do not present background execution as human focus time.
- Use Asia/Jakarta for new AOI schedule entries and preserve external event time zones.
- Reuse existing schedulers, databases, auth, OAuth, and resource coordination.

## Non-goals

- Creating artificial agents or LLM status messages to populate the worker view.
- Replacing PocketDock or adding a second task database.
- Giving AOI write access to Google Calendar in this project.
- Exposing unsupported pause, resume, cancel, or schedule-edit controls.
- Recreating or redesigning successful AOI surfaces.
- Treating a missing live progress signal as a percentage.

## Anti-goals

- Fake progress, estimated completion without measured history, or continuous animation on idle work.
- Duplicate events or task copies across PocketDock, AOI, and Google.
- Hidden cross-account synchronization or silent external edits.
- Any UI action that bypasses require_auth, require_private_artifact_auth, or require_privileged.
- A new permanent service, scheduler, or heavyweight visualization runtime.

## Existing state and gaps

- Ops Studio already lists scheduled jobs, service health, the last 20 completed manual runs, Run Now controls, and logs. The run table does not retain in-progress state.
- Intel batches and research sessions already persist lifecycle state. Intel’s public percentage includes fixed stage values, so the new display must derive measurable progress from units and show indeterminate progress for the rest.
- ResourceCoordinator exposes admission decisions. Attribution must stay with the job that received a decision.
- OpenClaw exposes discovered cron metadata and per-capability execution telemetry. AOI requires explicit plugin authorization; discovering a plugin is not permission to invoke it.
- AOI’s existing calendar event table supports create/list only. The ICS feed currently reads tasks from the local task overlay, while task API reads and writes may use PocketDock or another fallback. Friday task list/add/complete behavior can also diverge from the UI task source. The feed also contains the existing campus ICS schedule.
- Friday has a campus schedule tool and PocketDock task tool, but no general schedule retrieval tool.
- College Workspace OAuth already requests Google calendar read access and reads only the primary calendar for an overview. Personal Drive does not request calendar access. There is no calendar selection or incremental event sync.
- The linked Focus City page describes a responsive isometric activity city; its public usage example uses deterministic demo sessions. No FocusCity source file is in the repository or attachment. The AOI adaptation will use persisted execution counts and preserve the isometric/heatmap interaction described in the brief.

## Approaches

1. **Reuse existing authoritative sources (selected).** Add a shared task/schedule facade over PocketDock, the AOI event store, and selected Google read-only calendars. Persist actual automation run starts and outcomes in the existing run ledger, and derive worker and city views from those records plus existing Intel and research state. This fixes the source mismatch and keeps data honest.
2. **UI first.** Add the surfaces on the current APIs, then enrich the contracts. This leaves active jobs unobservable, calendar data split, and activity visualization empty or misleading.
3. **Replace the task and schedule systems.** Add a new central store and migrate PocketDock and AOI events. This duplicates existing systems and risks losing their current authority and history.

## Design decisions

### Execution visibility

- Keep operations inside their existing engines. Do not create workers or jobs to fill the UI.
- Record each supported manual run as running, then update that same bounded run record on completion, failure, cancellation, or startup recovery. Add an atomic per-job claim to prevent duplicate runs.
- Build a read-only worker snapshot from the automation ledger, Intel batches/progress, persisted research sessions, OpenClaw schedule metadata, and ResourceCoordinator decisions.
- Emit completed/remaining units only when both counts are real. Use indeterminate progress for unknown totals. A process restart must change an in-flight record to interrupted/stale, never leave it looking active.
- Offer Run Now only for existing handlers. Preserve research cancellation where already supported. The morning brief sends Telegram, so invoking it must pass the operator privilege check.
- Use React Flow for the graph canvas, selected-node details, viewport controls, keyboard support, and mobile pan/zoom. Workflows remain read-only. Use hand-authored positions for the small known graphs; do not add Dagre or ELK until branching makes manual positions a real problem.
- Map only stages confirmed by the code. Show status details in a compact timeline on mobile.

### Calendar and task authority

- Extend the existing AOI event store for AOI-owned events, recurrence, all-day state, reminders, revisions, and linked PocketDock task IDs. Do not copy a linked task into the event store; its title and completion state come from the task source.
- Keep PocketDock authoritative for tasks and due dates. Refactor API reads/writes and Friday tool operations through one repository facade so they resolve the same configured PocketDock and fallback.
- Represent a time block for an existing task as an AOI calendar event linked by task ID. Completing the task updates PocketDock; moving the block updates the linked AOI event. Friday reads the live linked schedule.
- Preserve recurrence rules and per-occurrence exceptions for AOI events. Google events remain read-only and retain external account, calendar, event, revision, recurrence, and source-link identifiers.
- Use the existing Personal OS notification path for AOI reminders; do not add a timer service. Include reminder alarms in the ICS feed for calendar clients. The private feed includes AOI events, PocketDock tasks, existing campus events, and selected Google events; it must use a revocable credential and omit event notes.
- The calendar UI is a lazily loaded FullCalendar Standard surface styled with AOI tokens. Use month grid, time grid week/day, and list/agenda views; enable interaction and recurrence features. Keep resource timeline features out because AOI has no resource scheduling use case.
- Search and layer filters sit alongside the calendar. Tasks, deadlines, AOI events, campus events, and system jobs have distinct source/type labels. System jobs are opt-in.

### Google Calendar

- Reuse GoogleWorkspaceEngine’s server-side OAuth and sealed token storage. Add read-only calendar access for the Personal Drive account; College Workspace already has calendar.readonly.
- Add explicit account/calendar selection, manual sync, last-sync/error state, and incremental sync tokens. Use Google event IDs, ETags/revisions, recurring-event identifiers, original start times, and tombstones to avoid duplicates and preserve cancellation/exception semantics.
- Do not request calendar write scopes or write external events. The existing OpenClaw plugin discovery/authorization model is not used as a substitute for OAuth calendar synchronization.
- When no OAuth connection is configured or institutional approval is missing, the native AOI calendar remains usable and Google layers report disconnected or unavailable.

### Activity city

- Build the city from daily persisted execution counts, split into meaningful categories such as automations, Intel ingestion/curation, and research. Never label counts as focus minutes.
- Provide the linked component’s isometric/heatmap interaction, day inspection, and 4-week/12-week range selection with reduced-motion support.
- Use AOI’s dark surfaces, blue accent, semantic status colors, existing typography, and responsive breakpoints. Do not add a conflicting theme.

## Library evaluation

- **FullCalendar Standard — selected.** Its React implementation supports AOI’s React version, month/day-grid, day/week time-grid, list views, touch interactions, accessible keyboard focus, named time zones, drag/drop, and resize. Standard packages are MIT; premium resource timeline plugins are excluded. Basic recurrence is available, with the RRule connector for richer recurrence. The calendar will be lazy-loaded and the production chunk measured.
  - [React integration](https://fullcalendar.io/docs/react)
  - [Standard and Premium licensing](https://fullcalendar.io/license)
  - [Recurring events](https://fullcalendar.io/docs/recurring-events)
  - [Accessibility](https://fullcalendar.io/docs/accessibility)
  - [Touch support](https://fullcalendar.io/docs/touch)
- **Schedule-X — not selected.** Its responsive views are promising, but documented drag/drop and recurrence plugins are premium; recurrence is also a partial iCalendar implementation.
  - [Views](https://schedule-x.dev/docs/calendar/views)
  - [Plugins](https://schedule-x.dev/docs/calendar/plugins)
  - [Recurrence](https://schedule-x.dev/docs/calendar/plugins/recurrence)
- **React Big Calendar — not selected.** It is MIT and supports React 19, but AOI would need more surrounding date/recurrence and scheduling behavior for this feature set.
  - [Project and current release history](https://github.com/bigcalendar/react-big-calendar)
  - [License](https://github.com/bigcalendar/react-big-calendar/blob/master/LICENSE)
- **DayPilot Lite — not selected.** It is Apache 2.0 and has capable calendar controls, but the keyboard-navigation and advanced editing features needed here are listed in Pro.
  - [React feature matrix](https://www.daypilot.org/react/)
- **React Flow — selected for workflow inspection.** It supports React 18+, keyboard-operable nodes, touch, and pan/zoom; the package is MIT. No layout dependency is needed for the known small workflows.
  - [React Flow accessibility](https://reactflow.dev/learn/advanced-use/accessibility)
  - [React Flow layout options](https://reactflow.dev/learn/layouting/layouting)

## Security, performance, and accessibility

- All new private endpoints use the current auth tiers. Event edits, task mutations, and Google sync never relax require_auth. Telegram delivery remains require_privileged.
- Calendar subscription credentials are read-only, scoped, revocable, and never expose Google OAuth credentials or FRIDAY_API_TOKEN.
- All execution history is bounded in API responses; daily metrics are aggregated in SQLite. No per-worker polling loops or LLM-generated status.
- Poll one worker snapshot only while its panel is visible; pause updates when hidden. Lazy-load graph/calendar code and animate only active work.
- Use keyboard access, visible focus, non-color status labels, touch-sized mobile controls, reduced-motion behavior, and a mobile execution timeline.

## Verification

- Backend tests cover durable lifecycle/restart recovery, duplicate-run prevention, resource deferral attribution, task repository parity, event CRUD/recurrence, calendar auth, Google incremental sync/tombstones/410 recovery, and Friday schedule reads.
- Frontend tests cover honest progress and empty states, workflow node selection/status, month/week/day/agenda navigation, task linking/completion/rescheduling, recurrence exceptions, filters, and mobile timeline fallback.
- Run the requested backend suite, frontend typecheck/tests/build, and capture before/after browser screenshots at mobile and desktop sizes. Measure lazy calendar and graph chunks from the production build.
- Deploy only through the repository CI/CD flow after the implementation passes verification. Do not add Google scopes or write access to an already connected account without showing the consent flow.
