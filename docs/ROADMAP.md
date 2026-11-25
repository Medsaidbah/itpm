# Mchariee roadmap

Approved on 2026-11-17. It answers the director's 14 suggestions for the versions after 1.0.2.
Update the "Status" columns as work lands; change the plan only with the product owner's approval.

## Why the releases are split this way

The live app (1.0.2) runs at MTNIMA with real data that nobody here has a copy of. MTNIMA receives each new
Docker image and runs it on its own database, and the migrations run automatically at start. So:

- Release 1.1 contains only improvements that need **no database change**.
- Each later release brings **one** database change at a time.
- Every migration is additive: new fields are optional or have a default, existing rows keep working
  unchanged, and no migration deletes or rewrites existing data.
- The test `projects/tests/test_migrations.py` fails when a model changes without its migration.
- Before a release with a migration, rehearse it outside the project folder: a database at the previous
  schema (from `master`), filled with data, then migrated with the new branch.

## Release 1.1: no database change (branch `v1.1`)

One feature per commit, each with its tests, the full test suite passing, and the en/fr/ar translations.

| # | Feature | Idea | Status |
|---|---|---|---|
| 1 | Clickable web addresses in comments and descriptions | 4 | Done (513c22a) |
| 2 | Team pictures in the project list | 10 | Done (9e69d6c) |
| 3 | Delay detection: expected vs actual progress | 7 | Done |
| 4 | Highlight late (red) and behind-schedule (amber) projects | 8 | Done |
| 5 | Project count cards on the home page | 1 | Done |
| 6 | Preview attachments (PDF and images) | 3 | Done |
| 7 | Contribution summary on people's pages | 11 | Done |
| 8 | A reason is required when a task is blocked | 5 (part) | Done |

## Later releases: one database change each

| Release | Feature | Idea |
|---|---|---|
| 1.2 | Read-only executive role: sees every project, indicator, team, activity, delay and blocker; edits nothing (**Done, 1.2.0**) | 14 |
| 1.3 | Project type (internal / external / not specified), external partner and budget (**Done, 1.3.0**) | 12 |
| 1.4 | Task weights (default 1, so today's progress figures don't change) (**Done, 1.4.0**) | 6 |
| 1.5 | Archive instead of delete for projects and tasks; block records (reason, start, expected end) (**block records Done, 1.5.0**; archiving not started, still open) | 5 |
| 1.6 | People on this task: the responsible person and the people of the subtasks, on the task page and the board; no database change (**Done**, on `v1.6`, not released yet) | 2 |
| 1.7 | Manager approval before a task is done, as an option per project, off by default (not started) | 9 |
| 1.8 | Requests / ticketing (not started; needs a written requirements note first: who submits, who sorts, how it becomes work) | 13 |

## Decisions

1. **Indicators (item 5):** the project count cards go on the home page (Planned, In progress, On hold,
   Completed, Late, and "Blocked" = an open project with at least one blocked task). The Dashboard stays,
   and the home page links to it. Each card links to the filtered project list and respects the visibility
   rules: people only count the projects they can see.
2. **Delay margin (item 3):** a project is "behind schedule" when its progress is more than **10 points**
   below the expected progress. The 10 is one named constant in the code. Expected progress is the share of
   tasks due by today; when the tasks have no due dates, it is the share of time elapsed between the
   project's start and end dates. Projects without dates show no delay.
   As built (`projects/schedule.py`, `BEHIND_SCHEDULE_MARGIN`): "due by today" means due *before* today
   (a task due today still has today), and tasks without a due date are not expected yet. The time-based
   measure counts the start day through the end day, so 100 % is reached the day after the end date.
   Projects without tasks are not measured. Only planned and in-progress projects are measured: on hold,
   completed and cancelled projects are never flagged. The comparison uses the rounded percentages shown.
3. **Who sees contribution figures (item 7):** admins see everyone; a project's managers see the members of
   their own projects; everyone else sees only their own figures. The future read-only role (1.2) sees
   everyone.
4. **Blocking reason (item 8):** included in 1.1, as its last item. The reason is saved as a comment on the
   task. It must be tested both on the board (dragging a card to "Blocked") and on the task form and
   status buttons.

Also agreed: for the attachment preview (item 6), the results in the browsers MTNIMA uses are listed
before the feature is committed.

For item 7, also agreed: co-managers see the same limited figures as the project's main manager; the
existing "Open tasks" card on a person's page stays as it is; a manager's figures include past work in the
projects they manage, while the person is in one of their teams.

## Release 1.2 decisions (executive role)

Status: **Done**, release 1.2.0 (2026-11-24), after the migration rehearsal on the live copy and the product
owner's look at the result.

- The role is called "Executive (read-only)" (`executive`); `accounts/0008` only adds that choice (no SQL).
- An executive sees every project, task, team, person page, contribution figure and activity (also of deleted
  projects), reads every export and report, and changes nothing: a middleware refuses every change except their
  own account (logout, language, profile, password, email choices, feedback, their bell).
- Never a project manager, co-manager or team member, never given tasks: they are in none of the lists of people
  (app, Administration, admin panel). Becoming an executive is refused while someone manages or co-manages a
  project or has open tasks; a superuser always stays an admin.
- No Administration page. The People overview moved to `/people/overview/`, for admins and executives (the old
  address leads there); executives aren't listed in it, and their own page has no figures.
- No comments or files; only the account emails (password); no bell notifications; Django's admin panel stays
  closed to them.

## Release 1.3 decisions (project type and budget)

Status: **Done**, release 1.3.0 (2026-11-24), after the migration rehearsal on the live copy and the product
owner's look at the result.

- A project has a type (Internal / External / Not specified, default "Not specified"), an external partner (only for
  an external project: saving another type empties it) and a budget (whole MRU, never negative, optional).
  `projects/0010` only adds these three columns (on the projects and their history), with defaults; the type's and
  the partner's defaults stay in the database, so release 1.2 can still save projects after the migration.
- No "cost so far" in this release (decided after the first build): no cost, no share spent, no "Over budget".
- The type and the partner are seen by everyone who sees the project. The budget is seen only by admins,
  executives, the manager and the co-managers, and changed only by admins and the manager (co-managers see it
  locked). Ordinary team members never see it: not on any page, export, report or Activity line; a save that only
  changed the budget is no Activity event for them.
- Admins and executives get a budget column in the project list and export, and the total budget of the active
  projects on the Dashboard, with how many of them have one. Everyone gets a "Type" column in the project export.
- Amounts use the app's Western digits: 1,250,000 MRU in English, 1 250 000 MRU in French and Arabic.

## Release 1.4 decisions (task weights)

Status: **Done**, release 1.4.0 (2026-11-24), after the migration rehearsal on the live copy and the product
owner's look at the result.

- A task has a weight: 1, 2, 3 or 5 ("Small (1)", "Medium (2)", "Large (3)", "Very large (5)"), default 1, no 0.
  `projects/0011` only adds that column (on the tasks and their history), default 1 kept in the database, so every
  existing task weighs 1 and release 1.3 can still create tasks after the migration.
- A project's progress is weighted: the weights of the done tasks over the weights of all its tasks. The expected
  progress (when tasks have due dates) is weighted the same way: the weights of the tasks due before today over all
  the weights. The time-based expectation (no due dates) doesn't change. The delay flag, home cards, filters and
  Dashboard follow. With every weight at 1, every figure is what it was in 1.3.
- Subtasks carry their own weight; main tasks and subtasks are counted as before (both count).
- The project's editors (admins, manager, co-managers) set the weight in the task form; everyone who sees the task
  sees it, in the task export too, and weight changes appear in the Activity.
- The "N of M tasks done" line stays a count of tasks; only the percentage is weighted.
- No database check limits the weight to 1, 2, 3 or 5 (the forms and the admin panel do), so a later change of
  scale needs no migration.

## Release 1.5 decisions (status changes and block records)

Status: **Done**, release 1.5.0 (2026-11-24), after the migration rehearsal on the live copy and the product
owner's look at the result. Archiving, the other half of the roadmap's 1.5, is not started and stays open.

- Every change of a task's status goes through one function, `change_status` in `projects/status.py`, used by the
  seven paths that change a status (task page buttons, board, new and edit task forms, the admin panel's task page,
  its Revert, and a project's tasks table). A refactor: no database change, nothing behaves differently. A test
  fails if other code sets a status itself.
- Block records: `projects/0012` only creates a new table, TaskBlock (task, reason, since when and by whom, an
  optional expected end, when and by whom it ended). `change_status` opens a record when a task becomes Blocked and
  closes it when it leaves Blocked; no other code writes it (a test checks). One open block per task.
- The "[blocked] " comment stays as before, alongside the record. Nothing is converted: tasks already blocked and
  old comments get no record, and their unblocking closes nothing.
- The expected end is optional, in the blocking dialog and in every form that asks for the reason (also the admin
  panel). Any date is accepted; a past one shows "expected end passed".
- The task page shows the open block ("Blocked since … by …", the expected end, "expected end passed" in orange)
  and the 5 most recent earlier blocks, to everyone who sees the task.
- No reminders, no emails, no new notification. No history table for TaskBlock: the records already are the
  history.

## Release 1.6 decisions (People on this task)

Status: **Done** on branch `v1.6`, not released yet. No database change.

It replaces the earlier "task contributors" idea (several people on one task) unless the director asks for more:
it shows who works on a task through its subtasks, without a new table.

- On the task page, a "People on this task" box: the assignee first, labelled "Responsible", then the people
  assigned to its subtasks; for a subtask, the main task's assignee and the people of its sibling subtasks too.
  Each person once, sorted by name, active accounts only (a deactivated responsible person is left out too).
  Not shown when there is nobody.
- On the board, a main task's card keeps its assignee's picture and adds its subtasks' people after it: at most 3,
  then "+N". A subtask's card keeps only its own person.
- No new permission rule: these people are all in the project's team, so whoever sees the task already sees them;
  links and pictures follow the existing rules.

## Later decisions

- Activity page: any teammate can see a person's actions in shared projects; decide whether to restrict it.
