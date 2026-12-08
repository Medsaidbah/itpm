# Mchariee roadmap

Approved on 2026-11-17. It answers the director's 14 suggestions for the versions after 1.0.2.
Update the "Status" columns as work lands; change the plan only with the product owner's approval.

## Why the releases are split this way

The live app (1.0.2) runs at MTNIMA with real data that nobody here has a copy of. MTNIMA receives each new
Docker image and runs it on its own database, and the migrations run automatically at start. So:

- Release 1.1 contains only improvements that need **no database change**.
- Each later release brings **at most one** database change. By the product owner's decision, release 1.6 brings
  three (`projects/0013` for approval, `projects/0014` for archiving, `projects/0015` for tickets), in one
  delivery.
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

## Later releases: at most one database change each (1.6: three, by the owner's decision)

| Release | Feature | Idea |
|---|---|---|
| 1.2 | Read-only executive role: sees every project, indicator, team, activity, delay and blocker; edits nothing (**Done, 1.2.0**) | 14 |
| 1.3 | Project type (internal / external / not specified), external partner and budget (**Done, 1.3.0**) | 12 |
| 1.4 | Task weights (default 1, so today's progress figures don't change) (**Done, 1.4.0**) | 6 |
| 1.5 | Archive instead of delete for projects and tasks; block records (reason, start, expected end) (**block records Done, 1.5.0**; archiving **Done**, moved into release 1.6 by the product owner: on `v1.6`, not released yet, `projects/0014`) | 5 |
| 1.6 | People on this task: the responsible person and the people of the subtasks, on the task page and the board; no database change (**Done**, on `v1.6`, not released yet) | 2 |
| 1.7 | Manager approval before a task is done, as an option per project, off by default (**Done**, moved into release 1.6 by the product owner: on `v1.6`, not released yet; `projects/0013`) | 9 |
| 1.8 | Tickets (first built as "requests", then changed to tickets by the owner) (**Done**, moved into release 1.6 by the product owner: on `v1.6`, not released yet; `projects/0015`) | 13 |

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

Status: **Done** on branch `v1.6`, not released yet. No database change for this feature.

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

## Release 1.6 decisions (manager approval)

(Changed on 2026-12-08: approval is mandatory in every project and the option is gone, see the second points,
item 4. What follows describes the option as first built; its rules now apply to every project.)

Status: **Done** on branch `v1.6`, not released yet, in the same release as "People on this task". It brings the
first of the release's three database changes, `projects/0013`: a new column "requires_approval" on the projects and their history
(false for every project, kept in the database too), and new choices for the task status and the notifications (no
SQL). Nothing is deleted, renamed or rewritten.

- An option of each project, "Approval before done", off by default. Admins and the project's manager switch it
  (in the project form; co-managers see it locked; the admin panel has it too); changes appear in the Activity.
  Switching it on or off converts nothing.
- A new task status, "Awaiting approval" (purple). In a project that asks for it, the people who may change a task's
  status today ask for approval (the "Done" button becomes "Ask for approval", also on My tasks and on the board).
  The approvers, the manager, the co-managers and the admins (`Project.can_approve`), approve it (it becomes Done) or
  send it back: the reason is required, saved as a comment ("Reason for sending back"), and the task returns to
  In progress. An approver sets Done directly, also on their own task. Nobody else can set Done there. The
  executive stays read-only.
- A task awaiting approval can only be approved or sent back, by an approver, even after the option is switched off:
  it can't be blocked (send it back first), put back to To do, or reopened another way. Sending back is done on the
  task's page (its dialog asks why); the board, the forms and the admin panel refuse it with a message saying so.
  A new task can't start as awaiting approval.
- The rules are written once (`projects/approval.py`) and checked in `change_status`, so every path follows them: the
  task page, its dialogs and My tasks, the board, the new and edit task forms, the admin panel's task page, its
  Revert and a project's tasks table. The forms and the admin panel show the reason next to the status. There is no
  bulk action that changes a status. `projects/tests/test_status.py` proves it for each path, and fails if a new
  caller of `change_status` or code that sets or creates a status appears.
- The done date of an approved task (`completed_at`, used for the on-time figures) is when approval was asked: the
  start of its latest stretch in "Awaiting approval", read from the task's history. An approver's own Done is now.
- A task awaiting approval is an open task everywhere: not done in the progress figures, shown with its status in
  the exports and the report. It doesn't free the tasks that wait for it: they are told once it is approved, as
  before.
- Late (follow-up): a task awaiting approval is late only if approval was asked after its due date (asked on the due
  date is in time, like the "done on time" figure). One rule, `late_tasks()` in `projects/models.py`, used by every
  count, list, filter, export, report, email and red date that says "late" (Dashboard and its workload, home page,
  project figures and "needs attention", the board and its cards, My tasks, the people overview and person pages,
  Administration's counts and "Late" filter, the admin panel's list). When approval was asked is read from the task's
  history by one SQL expression (`awaiting_start`), also used for the done date of an approved task, inside each
  list's own query: no query per task (tests count them). A task awaiting approval, past its due date but asked in
  time, shows on My tasks under "Due in the next 7 days", not under "Overdue".
- Daily reminder (follow-up): a person's own tasks awaiting approval are no longer in their reminder (they can do
  nothing about them). The people who approve (admins everywhere, managers and co-managers in their projects) get a
  "Waiting for your approval" section with every task waiting for them, due date or not, in open projects, never an
  archived one; a late one also stays in "Late in projects you manage".
- Subtasks need approval too. Finishing (or approving) the last subtask doesn't touch the main task, as today.
- The "Awaiting approval" column of the board, the status in the task form and the line of the printed report only
  appear in a project that asks for approval, or while a task awaits it. With the option off, the pages are as before.
- Bell notifications: "approval asked" to the manager and the co-managers, "approved" and "sent back" to the task's
  person; not to the person who did it. Emails for the same, under the email choice now called "A task is given to
  me, or an approval concerns me" (no new choice). Clean-up after the build: the admin panel (a task's page, its
  Revert, a project's tasks table) now sends the "unblocked" and approval notifications like the app, through the
  same code (`change_status` with `notify`).
- Budget and every existing permission rule stay as they are.

## Release 1.6 decisions (archiving instead of deleting)

Status: archive and restore, and the delete rule, **Done** on branch `v1.6`, not released yet. The product owner put it in release 1.6, so
1.6 brings three database changes (`projects/0013` for approval, `projects/0014` for archiving, `projects/0015`
for tickets), each additive.

The owner's decisions (2026-11-25):
- Archive and restore a project: admins and the project's main manager only (co-managers cannot, the budget's rule).
  A task: any editor of the project (admins, the manager, the co-managers).
- Delete stays possible, for admins only, and only on archived items, with a confirmation, also in the admin panel and
  its bulk delete. Archiving is the normal way to remove something.
- Members still see archived items, read-only. Done work in archived items still counts in the contribution figures.
  Anything can be archived whatever its status. Tasks waiting for an archived task stop waiting, silently.

As built (`projects/archive.py`, the one place for these rules):
- `projects/0014` adds `archived_at` (empty = not archived, `DEFAULT NULL` in the database too) and `archived_by` (empty
  if that account is deleted) to the projects, the tasks and their history. Nothing is archived by the migration.
- An archived project or task is read-only for everyone: no edit, status change, comment, file, team change, date drag
  or link. The permission rules say no, `change_status` refuses it, and a guard refuses any other save of an archived
  item (and any change of the archive fields outside `projects/archive.py`), whatever the path. In the admin panel its
  page is view-only and its Revert is refused; a Revert never archives or restores; the tasks table of a project
  leaves archived tasks out; nothing is added to an archived project or main task.
- Hidden from: the project list (it has an "Archived" filter; "All projects" means all the not archived ones), the
  home cards, My tasks, the Dashboard, the board, the timeline, the project page's task list, the report and the task
  export, the progress and expected progress, the delay and the indicators, the "Late" filters, the daily reminder,
  the open and overdue figures, Administration's lists and counts (its project and task lists have an "Archived"
  filter), a person's lists of projects and open tasks, and the "open tasks" rules (team removal, becoming an
  executive). Still shown, read-only, with a banner ("Archived on … by …") and "Restore" for the people who may: by a
  link, the "Archived" filter, the project page's "Archived tasks" section, the Activity ("archived the task",
  "restored the project"...), notifications already sent. The project export follows the list's filter.
- A main task takes its subtasks with it (at the same moment) and brings back those archived with it; a subtask
  archived on its own before stays archived. A task of an archived project isn't archived itself: it comes back with
  the project. A subtask of an archived main task, or a task of an archived project, isn't restored on its own
  ("restore the main task / the project first").
- Status, block records and links stay as they are and come back with the item (a blocked task stays blocked, a task
  awaiting approval keeps waiting). A task waiting for an archived task stops waiting for it (no notification); no
  task starts waiting for an archived task.
- No notification and no email for archiving or restoring.
- Deleting (as built): only admins, and only an archived project or task (a task of an archived project counts), from
  the archived item's banner, after the existing confirmation (a project's name is typed again; the task's page says
  it is deleted for good). Managers and co-managers no longer delete tasks: they archive them. The project form has no
  Delete button any more, and Administration > Projects shows Delete only for archived projects (and Edit only for
  the others). In the admin panel, the delete page and "Delete selected" are refused when any chosen item isn't
  archived, and the tasks table of a project deletes nothing. `delete_project` and `delete_task` in
  `projects/archive.py` are the only code that deletes them, and a guard refuses deleting anything not archived,
  whatever the path; `projects/tests/test_status.py` fails if other code deletes a project or a task. (Changed on
  2026-12-08: an item nothing was added to yet is deleted by the people who may archive it, see the second points,
  item 3.)

## Release 1.6 decisions (tickets)

Status: **Done** on branch `v1.6`, not released yet. First built as "requests" (2026-11-26), then changed to tickets by
the owner (2026-11-30) before any release: `projects/0015` was rewritten, as it had never left the development PC.

The owner's decisions: admins only handle the tickets, in one queue; every active account except executives can open
one; the person who opened it sees only their own tickets and where they stand, not the task; executives read the
queue; the number of open tickets per person is limited; the ticket's file follows the rules of task files; the task
made from a ticket goes through the normal task path. A ticket is Open or Closed, and can be converted into a task.

As built (`projects/tickets.py`, the one place for these rules):
- `projects/0015` creates the tickets table and its history (empty) and lets a notification be about a ticket: one
  nullable column, three new kinds, and the notifications' rule widened from "a task or a project" to "a task, a
  project or a ticket" (every existing row and an older version still meet it).
- A ticket has a title, details and one optional file (any kind, up to 10 MB, always given out as a download). At most
  10 open tickets per person at a time.
- "Tickets" in the menu: a person's own tickets and a form. Admins and executives also get "Ticket queue" (open tickets
  nobody took in hand yet, the oldest first; filters: open with a task, closed, all); an executive reads it, with no
  forms, and opens no ticket.
- Making a task (admins): the project (never an archived one), the task's title, its person (anyone; someone outside
  the team joins it), due date and priority. The task is made by the new task form's own function (`views.save_new_task`:
  the task form's rules, `change_status`, the person's bell and email), with the ticket's details and a copy of its file.
  Every task rule then applies (approval, archiving, late, blocking). The ticket stays Open ("taken in hand").
- Closing: by itself when its task becomes Done; by an admin (any open ticket) or the person who opened it, with a
  reason they write. A closed ticket stays closed even if its task is reopened.
- Notifications: a new ticket to every admin; "taken in hand" and "closed" (with the reason) to the person who opened
  it, unless they did it; never to the person who did it. These emails have no choice of their own: they always go.
- The person who opened a ticket never sees its task through it (only if they are in the project's team anyway);
  admins and executives see a link to it on the ticket's page.

## Release 1.6 decisions (external accounts)

Status: **Done** on branch `v1.6`, not released yet. Asked by the owner on 2026-11-30, built with the recommended
defaults.

- A new role, "External (tickets only)" (`accounts/0009` only adds the choice: no SQL). Admins create these accounts
  (Administration > Users); there is no sign-up.
- An external account opens tickets, sees only its own, closes them, and reads its bell (ticket notifications only)
  and its own profile and password. It never sees a project, task, person, team, Activity, Dashboard, export or
  report, and gets no daily reminder (it has no task) and no email choices.
- Deny by default: `accounts.middleware.ExternalAccountMiddleware` lets it reach only a short list of addresses (its
  tickets, its bell, its account, logging out, the language); every other address is "Page not found", even a page
  that would show it nothing, so a page added later can't leak anything. Its home page is its tickets.
  `projects/tests/test_external.py` sends every address of the app (the admin panel too) as an external account.
- Never a manager, a team member or an assignee (it is in none of the lists of people). Becoming external is refused
  while the person manages or co-manages a project, has open tasks or is in a team; a superuser always stays an
  admin. The People overview leaves them out.
- Its files follow the task files' rule (any kind, up to 10 MB, always a download), and its open tickets count toward
  the limit of 10, like everyone's.

## Release 1.6: the owner's interface points (2026-11-30)

Asked by the owner, built with the recommended defaults, on branch `v1.6`, not released yet.

- **Confirmations** (**Done**). One confirmation window for the whole app (`static/js/confirm.js`, shown by
  `templates/includes/confirm_dialog.html` on every page), asked only before the actions that are final or tell people:
  Done and Approve (task page, My tasks, dropping a card on Done on the board), restoring a project or a task, closing a
  ticket, removing someone from a team, giving or taking the manager role, changing a project's manager (only when the
  field was changed), deleting a comment or a file (the old browser pop-ups now use the same window). Not before To
  do / In progress, reordering cards, comments, file uploads or the edit forms (their Save button is the step). The
  delete pages and the blocking and send-back dialogs stay as they are. Without JavaScript the actions go through: the
  server's rules don't change. (Changed on 2026-12-08: every status change now asks, see the second points,
  item 2.)
- **Feedback** (**Done**). A "Feedback" button in the top bar of every page (not for external accounts), besides the
  user menu's item. A remark can carry a file (a screenshot; the task files' rule). Every admin gets a bell entry for
  each new remark (not the sender). Admins reply in Administration > Feedback (replying marks it read); the author
  gets a bell entry and an email, and reads the reply under "My feedback" (their remarks sent with their name, with
  "Not read yet", "Read" or "Answered"). Feedback sent without a name gets no reply: nobody would read it.
  `accounts/0010` adds the file and the reply (text, who, when) to the feedback table; the notifications' new column
  for feedback is in `projects/0015` (rewritten before any release).
- **Table controls** (**Done**). One reusable piece (`projects/listing.py`, with `includes/list_controls.html`): a list
  says which filters, sorts and groups it offers; the choices live in the address, so a view can be bookmarked or sent;
  everything runs on the server on what the viewer may see (a filter only narrows it, its choices come from it, a value
  that isn't one of them is ignored); pages of 50, no query per row. First lists: a new "Tasks" page in the menu (every
  task of the projects the person sees, never archived ones; filters: state (open by default, late, done, all),
  project, person, status, priority, due date, milestones, words of the title; sorts by any column; groups by status,
  project, person or priority); the project list (also manager, type and priority; sorts; groups by status, manager,
  type or priority; its Excel export follows the same filters and order); the ticket queue (state, opened by, words;
  groups by status or opener). A project's page links to its tasks on the Tasks page ("Filter and group").
- **Clickable elements** (**Done**). One rule and one look: a row or a card that opens a page carries its address
  (`data-href`, opened by one script of the page frame, anywhere but on its own links, buttons and fields; Ctrl+click
  opens a new tab; its main link stays for the keyboard); it shows the hand pointer, a light green background and an
  arrow; content links are underlined under the pointer; badges are never links. Rows that open their page: the project
  list, the Tasks page, a project's tasks and a task's subtasks, My tasks, the home page's next tasks, the Dashboard's
  late tasks and workload, the ticket lists. The Dashboard's numbers open the lists they count (the Tasks page got an
  "Active projects only" filter so the numbers and the lists agree), and each workload bar opens that person's open
  tasks. A project's late-task number opens those tasks; the manager's and the people's names link to their pages
  (only for the people who may open them, as everywhere).

## Release 1.6: the owner's second points (2026-12-08)

Asked by the owner on 2026-12-08, built with the recommended answers, which the owner accepted, on branch `v1.6`,
not released yet. None of them needs a database change. Built in this order, one commit each:

1. **Budget beside Type** (**Done**). In the project form (new and edit), the budget is on the type's row (for the
   people who see the budget); the external partner, shown only for an external project, has its own row below.
2. **Confirm every status change** (**Done**). Every change of a task's status asks first: To do and In progress too,
   on the task page, My tasks and the board (a drag that is cancelled puts the card back), "Ask for approval", and a
   status changed in the task's edit form. A project's status asks only when its Status field was changed in the edit
   form. The blocking and send-back dialogs stay as they are (they already ask).
   As built: the question names the new status ("Change the status of “…” to “In progress”?"); on the board, each
   column but Blocked carries its question, and a new order inside a column asks nothing. In the edit forms a field
   asks when it was changed (`data-confirm-change` in `static/js/confirm.js`, set by `ask_before_change` in
   `projects/forms.py`); a project form with a changed status and manager asks both in one window. The new task and
   new project forms don't ask (nothing changes), nor does the admin panel (its Save button is the step).
3. **Delete an empty task or project** (**Done**). Without archiving it first, by the people who may archive it (a
   task: admins, the manager, the co-managers; a project: admins and the main manager), with no time limit, after a
   confirmation. Empty means, for a task: no comment, file, subtask or link to another task, never blocked, not made
   from a ticket, and still To do (editing its title or dates adds nothing); for a project: no task (archived ones
   count) and nobody in the team besides the manager. Anything else can only be archived; deleting an archived item
   stays for admins only, as before.
   As built: "still To do" means To do since it was made (its history has no other status, so a task started and
   put back, or made as In progress, isn't empty); a subtask counts even archived, a link either way, a block even
   ended. A "Delete" button beside "Archive" on the item's page opens the existing confirmation page (a project's
   name is typed again; its Cancel now goes back to the project's page, not the edit form). The admin panel follows
   the same rule; Administration > Projects still shows Delete only for archived projects. The rule is written once
   (`empty_tasks`, `empty_projects` and `delete_problem` in `projects/archive.py`, one query each), checked again
   with the item's row locked when it is deleted, and the guard lets only an archived or empty item be deleted,
   whatever the path. Its bell entries go with it; the Activity keeps "deleted the task" as before.
4. **Validation by the manager or a co-manager** (**Done**). Mandatory in every project: the "Approval before done"
   option goes away. Admins still approve, as a backstop. The manager and the co-managers (and admins) set Done
   directly, also on their own tasks; everyone else asks for approval. Tasks already done stay done: nothing is
   converted.
   As built: no database change. The option's column (`requires_approval`) stays, no longer read or shown (a
   migration never deletes data); old changes of it still read in the Activity. Every rule of the manager approval
   section applies to every project (`projects/approval.py`): "Ask for approval" replaces Done for the people who
   don't approve (the task page, which tells them a manager approves the task, and My tasks; on the board, Done
   takes no card from them), the board always has the "Awaiting approval" column and the printed report its line.
   A new task can't start as "Awaiting approval", so the new task form no longer offers it. The project's page,
   its form and the admin panel no longer show the option.
5. **Weight as a share of the project** (**Done**). Shown, not typed: each task's share of its project's weight, in %,
   worked out from its weight (Small, Medium, Large, Very large stay the choices) and its project's other tasks, on the
   task page, the project's task list, the task form (a preview next to the weight) and the task export.
   As built: no database change; one rule (`weight_share` and `Task.share` in `projects/models.py`): the weight over
   the weights of the project's tasks that count in its progress (not archived on their own, main tasks and subtasks
   alike), in % with one decimal when needed (25%, 12.5%), a half rounded up. A task archived on its own counts in
   no progress, so it has no share. The task page shows it under the weight. The task lists of the project's page
   and of the task page (its subtasks) have a "Weight" column with the share (the weight itself on hover). The task
   form shows it beside the weight, for the weight chosen: the page swaps it when another weight is chosen, the
   project's other tasks as they are (a new task counts itself). The task export adds "Share of the project (%)",
   a number (12.5), after the weight. The lists read it in their own query.
6. **The national graphic charter** (**Done**). The design follows the charter of May 2020 (`professionel-design/`, not in
   Git): its colours, the Louguiya fonts (Louguiya FR for French and English; Louguiya Arabic for the header, titles
   and buttons, Noto Sans Arabic kept for Arabic body text and tables; digits stay 0-9), the green band between red
   lines with the emblem, the State's name and motto. Louguiya Bold writes the State's name in Arabic (the charter's
   "Mauritanie" font isn't available). The emblem is converted from the charter's own file. The mock-ups are refreshed
   to today's app, with the login page, for the owner's approval before the build. The owner confirmed on
   2026-12-08 that the app may include the Louguiya font files.
   As built: the owner approved the mock-ups and their six defaults on 2026-12-08. No database change; only the look.
   `static/css/theme.css` is the charter's theme: the charter's green #00A95C for the band, its red #D01C1F and gold
   #FFD700; buttons and links in a deeper green (#007A43) so small white text stays readable. Fonts in
   `static/vendor/fonts/` (Louguiya FR, Louguiya Arabic enlarged 18% to match, Noto Sans Arabic; Inter removed). The
   band (`templates/base.html`) replaces the ministry bar on every page, the login page and the pages around it
   included: the emblem (`static/img/emblem.svg`, converted from `logo_rim.ai`, its unpainted palm and millet in
   gold as in the charter's picture), the State's name and motto (translated: in French and Arabic as the charter
   writes them), the ministry's name; the directorate's name at its end on screens 1400 px wide and more, and on
   paper. The menu below it is white with a thin red, green and gold line. The login page and the pages around it:
   the band, then the app's name, its tagline and the directorate above a centred card (today's green side panel is
   gone; the form is unchanged). `logo.png` and the unused placeholders `logo.svg` and `favicon.svg` are removed.
   Refined after a review of the built pages (agreed on 2026-12-08): the task's current status is a solid button
   with a check mark (it was faded, hard to read); on paper the band is white with green writing between its red
   lines (no block of ink); one thin green line under the menu replaces the red, green and gold line; the login
   page and the pages around it name the directorate once, above the card (not in the band); only high (orange)
   and critical (red) priorities are coloured, low and medium are grey (`PRIORITY_COLORS`).

## Decided later

- Activity page (decided by the product owner on 2026-11-25): it stays as it is. Any teammate sees a person's
  actions in the projects they share; nothing is restricted.

No decision is open.
