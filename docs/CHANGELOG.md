# Mchariee – changelog

## 1.6.0 (in preparation, on branch v1.6)

### What changes for the people who use Mchariee

- **People on this task.** A task's page shows who works on it: the person it is assigned to ("Responsible"), then
  the people of its subtasks (for a subtask, also the main task's people), each once. On the board, a task's card
  also shows its subtasks' people as small pictures (three at most, then "+N"). Only active accounts are shown.
- **Manager approval before a task is done, in every project.** When the work is finished, the task's person clicks
  "Ask for approval" instead of "Done" (also on My tasks; on the board, they drop the card in the new "Awaiting
  approval" column). The manager, the co-managers and the admins get a notification and an email, and approve the
  task (it becomes Done) or send it back with a reason (it returns to In progress, the reason is added to the
  comments); the task's person is told. Managers, co-managers and admins set Done directly, also on their own
  tasks. Tasks already done stay done. A task awaiting approval
  can't be blocked or changed another way until it is approved or sent back. A task approved later counts as done
  when approval was asked (for the "done on time" figures). Until then it is an open task; it counts as late only if
  approval was asked after its due date, everywhere the app shows late tasks. The daily reminder no longer lists a
  person's own tasks awaiting approval; the people who approve get a "Waiting for your approval" section instead.
- **Archiving.** A project can be archived (by admins and its manager) and a task (by the project's manager,
  co-managers and admins), and restored later. An archived item is read-only and leaves the lists, the board, My
  tasks, the Dashboard, the figures and the reminder; the people who saw it still open it (the project list's new
  "Archived" filter, the "Archived tasks" section of the project's page, links, the Activity), with a banner and a
  "Restore" button for those who may. Archiving a task also archives its subtasks; restoring brings them back. Its
  status stays as it was. Done work in archived items still counts in each person's figures.
- **Notifications from the admin panel.** Changing a task's status in the admin panel now sends the same
  notifications and emails as the app ("unblocked", approval asked, approved, sent back).
- **Email choices.** "A task is given to me" is now called "A task is given to me, or an approval concerns me": the
  approval emails always followed it. Nobody's choice changes.
- **Deleting: archived items by admins, empty items by their managers.** Archiving is now the normal way to remove a
  project or a task. An admin can delete an archived project or task from its page (after the usual confirmation),
  from Administration > Projects, or in the admin panel (also "Delete selected"). A task or project nothing was
  added to yet can be deleted without archiving it, from its page: a task still To do, with no comment, file,
  subtask, link or block, not made from a ticket (by the project's manager, co-managers and admins); a project with
  no task and nobody in its team besides its manager (by its manager and admins). Anything else is archived.
- **Tickets for the IT team.** Everyone (except executives) can open a ticket from "Tickets" in the menu: what they
  need, details, and a file if useful (at most 10 open tickets at a time). A ticket is Open or Closed. Admins handle
  them in the "Ticket queue": they make a task of one (in the project they choose, with its file), or close it with a
  reason; it also closes by itself when its task is done. The person who opened it can close it too, sees where it
  stands, and is told when it is taken in hand or closed. Executives read the queue.
- **External accounts.** An admin can give an account the new role "External (tickets only)": that person opens
  tickets and sees only their own, and nothing else of the app (no projects, tasks, people or reports).
- **Confirmations.** Every change of a task's status (To do, In progress, Done, asking for approval, approving; on the
  task's page, My tasks, the board and the edit form), a project's status or manager changed in its form, restoring,
  closing a ticket, removing someone from a team, changing a manager role, and deleting a comment or a file now ask
  "Are you sure?" in one window first. On the board, "No" puts the card back. Comments, files and the other changes
  of the forms don't ask.
- **Feedback.** A "Feedback" button at the top of every page. You can add a screenshot. Admins are told of each new
  remark and can reply; you read the replies, and whether your remarks were read, under "My feedback".
- **Filter, sort and group lists.** A new "Tasks" page lists every task of the projects you can see: filter by state,
  project, person, status, priority, due date or milestone, search the titles, sort by any column, and group by
  status, project, person or priority. The project list (and its Excel export) and the ticket queue get the same
  controls. The address keeps your choices, so you can bookmark a view.
- **Clickable everywhere it helps.** A whole row of a list opens its project, task or ticket; the Dashboard's numbers
  and each person's workload bar open the matching list; names open people's pages. What can be clicked looks the same
  everywhere (the hand pointer, a light green row, an arrow).
- **Project form.** The budget is now beside the type; the external partner (only for an external project) comes
  below them.
- **Each task's share of its project.** The app now shows how much of its project a task weighs, in %: its weight
  over the weights of the project's tasks (main tasks and subtasks; archived tasks don't count). It is on the task's
  page under the weight, in the task lists of the project's page and of a task's page (a new "Weight" column), beside
  the weight in the task form (it follows the weight you choose), and in the task export (a new "Share of the project
  (%)" column). It is worked out, never typed: the weights stay Small (1), Medium (2), Large (3) and Very large (5).
- **The look of the national graphic charter.** Every page now opens with the charter's header band: the State's
  emblem, "Islamic Republic of Mauritania" with the motto "Honour - Fraternity - Justice", and the ministry's name,
  on the charter's green between two thin red lines (mirrored in Arabic; the directorate's name at its end on wide
  screens). The menu below it is white with a thin green line. Colours and fonts are the charter's:
  Louguiya for titles, buttons and the band, and for French and English text; Arabic text and tables stay in Noto
  Sans Arabic. Buttons and links use a deeper shade of the green, easier to read. The login page shows the band,
  then the app's name and the directorate above the sign-in card. Paper reports print the band at the top, in white
  with green writing (no block of ink). On a task's page, the current status is now a solid green button with a
  check mark, easier to read. Priorities: only High (orange) and Critical (red) are coloured; Low and Medium are
  grey. Nothing else changes: same pages, menus, buttons and words.

### What MTNIMA needs to know

- **This delivery (the live app runs 1.0.2).** The live database was migrated to 1.6.0 on a copy, checked, and comes
  back as a separate SQL file, with the 1.6.0 image: put the file in place, then start the image (it finds nothing
  left to migrate). Steps, checks and the way back: `delivery/MANAGER-README.txt`. Keep the `itpm_media` volume
  (uploaded files are not in the database file), `docker.env`, and the proxy's configuration for the
  `/mchariee/` path as they are.
- **No new settings since 1.0.2.** `docker.env` stays exactly as it is.
- **New files in the image, nothing to configure:** the charter's fonts (Louguiya, in `static/vendor/fonts/`) and
  the State's emblem (`static/img/emblem.svg`).
- **Database migrations: `projects/0013`, `projects/0014`, `accounts/0010`, `projects/0015` and `accounts/0009`.** They apply by themselves when the new version
  starts. Nothing is deleted, renamed or rewritten. From 1.4.0 or earlier, the migrations listed under 1.5.0 come first;
  from 1.0.2 (the live version) that means, in order: `accounts/0008`, `projects/0010`, `projects/0011`,
  `projects/0012`, then the 1.6.0 ones below.
  - `projects/0013` adds one column to the projects and to their history (`requires_approval`, false for every
    existing project; the app no longer reads it, because approval now applies to every project). The new task
    status and the new notification kinds only add choices: no SQL, no data changed.
  - `projects/0014` adds two columns to the projects, the tasks and their history (`archived_at`, `archived_by`),
    empty everywhere: nothing is archived.
  - `projects/0015` creates the tickets table and its history (empty), and adds two empty columns to the
    notifications (the ticket or the feedback they are about); their rule "about a task or a project" becomes
    "about a task, a project, a ticket or feedback" (every
    existing notification meets it).
  - `accounts/0009` only adds the "External (tickets only)" role to the list of roles: no SQL, no data changed.
  - `accounts/0010` adds an optional file and a reply (text, who, when) to the feedback, empty for every
    existing remark.
- **How to update, in general:** back up the database and the `itpm_media` volume first, keep the previous image,
  then start the new image with the same `docker.env` and volumes.
- **Going back to 1.0.2 after this delivery:** stop the app, put back the database file that was sent for the
  migration, and start the 1.0.2 image. Never start 1.0.2 on the migrated database.
- **Going back to 1.5.0** works on the same database (it ignores the new column, and the database fills in "off" when
  1.5.0 creates a project), but first settle every task awaiting approval (approve it or send it back): 1.5.0 doesn't
  know that status, and the board and the printed report of its project would fail to open. Approval notifications
  made meanwhile would read there as task assignments. Archived projects and tasks reappear in 1.5.0 as ordinary,
  editable ones (1.5.0 ignores the new columns); restoring them first avoids surprises. Tickets stay in the database
  but 1.5.0 has no page for them, and their notifications don't show in its bell. Give every external
  account another role first: 1.5.0 doesn't know that role.

## 1.5.0 (2026-11-24)

### What changes for the people who use Mchariee

- **Block records.** When a task is blocked, the app now keeps a record of it: the reason, since when and by whom,
  and when it should end (an optional "Expected end" date, asked for next to the reason in the blocking window and
  in the task forms). The task's page shows "Blocked since … by …", the expected end ("expected end passed" when it
  is past), and the task's earlier blocks (reason, dates, who). The reason is still added to the task's comments,
  as before. Tasks that were already blocked before this version have no record.
- **Nothing else changes.** Every change of a task's status now goes through one place in the code (a technical
  change made for this feature): the buttons, the board, the forms and the admin panel behave exactly as before.

### What MTNIMA needs to know

- **No new settings.** `docker.env` stays exactly as it is.
- **Database migrations, by the version you run now.** They apply by themselves when the new version starts, in
  this order. Nothing is deleted, renamed or rewritten.
  - **From 1.4.0:** only `projects/0012`. It creates one new table for the block records; no existing table is
    touched. Tasks that are already blocked, and their old comments, are not converted: the new table starts empty.
  - **From 1.3.0:** also `projects/0011` first (one new column: the weight of the tasks and of their history,
    default 1).
  - **From 1.2.0:** also `projects/0010` first (three new columns on the projects and their history: type,
    partner, budget).
  - **From 1.1.0:** also `accounts/0008` first (it only adds the "Executive" role to the list of roles: no SQL,
    no data changed).
- **How to update.**
  1. Make a backup first: the PostgreSQL database (`pg_dump`) and the `itpm_media` volume.
  2. Keep the previous image (do not delete it) so that you can go back to it.
  3. Start the 1.5.0 image with the same `docker.env` and the same volumes.
- **Going back one version works on the same database.** 1.4.0 keeps working after `projects/0012`: it doesn't use
  the new table. The block records made meanwhile stay in it and come back with 1.5.0 (blocks started or ended
  under 1.4.0 aren't recorded).
- **Configuration files.** Only the image tag changed in `docker-compose.yml` and `delivery/manifest.yml` (now
  `registry-mtnima.gov.mr/ddirepo/mchariee:1.5.0`).

## 1.4.0 (2026-11-24)

### What changes for the people who use Mchariee

- **Task weights.** A task can weigh 1 (small), 2, 3 or 5 (very large). The project's managers and admins set it
  in the task form; everyone who sees the task sees it, also in the task export. A project's progress and the
  progress expected by today now take the weights into account, so a large task counts more than a small one.

### What MTNIMA needs to know

- **No new settings.** `docker.env` stays exactly as it is.
- **Database migrations, by the version you run now.** They apply by themselves when the new version starts, in
  this order. Nothing is deleted, renamed or rewritten.
  - **From 1.3.0:** only `projects/0011`. It adds two columns, the weight of the tasks and of their history, with
    the default 1 for every existing task.
  - **From 1.2.0:** also `projects/0010` first (three new columns on the projects and their history: type,
    partner, budget).
  - **From 1.1.0:** also `accounts/0008` first (it only adds the "Executive" role to the list of roles: no SQL,
    no data changed).
- **Progress stays the same.** Every existing task gets the weight 1, and with every weight at 1 every progress and
  expected-progress figure is exactly what it was before. Figures only change when someone gives a task another
  weight.
- **How to update.**
  1. Make a backup first: the PostgreSQL database (`pg_dump`) and the `itpm_media` volume.
  2. Keep the previous image (do not delete it) so that you can go back to it.
  3. Start the 1.4.0 image with the same `docker.env` and the same volumes.
- **Going back one version works on the same database.** 1.3.0 keeps working after `projects/0011`: it ignores the
  new column, and the database gives the weight 1 to the tasks 1.3.0 creates. Weights entered meanwhile stay in the
  database and come back with 1.4.0.
- **Configuration files.** Only the image tag changed in `docker-compose.yml` and `delivery/manifest.yml` (now
  `registry-mtnima.gov.mr/ddirepo/mchariee:1.4.0`).

## 1.3.0 (2026-11-24)

### What changes for the people who use Mchariee

- **Project type and partner.** A project can be marked Internal or External (existing projects are "Not specified"),
  and an external project can name its partner. Everyone who sees the project sees them.
- **Budget** (in MRU). The project's manager and admins enter it; co-managers, executives and admins see it too.
  Ordinary team members never see it.
- **For admins and executives:** a budget column in the project list and its export, and the total budget of the
  active projects on the Dashboard, with how many of them have a budget. The project export also gets a "Type"
  column for everyone.

### What MTNIMA needs to know

- **No new settings.** `docker.env` stays exactly as it is.
- **Database migrations.** They apply by themselves when the new version starts.
  - **Updating from 1.2.0:** one migration, `projects/0010`. It adds three columns to the projects and to their
    history (type, partner, budget). Nothing is deleted, renamed or rewritten; existing projects get the type
    "Not specified", no partner and no budget.
  - **Updating from 1.1.0:** two migrations, `accounts/0008` first (it only adds the "Executive" role to the list
    of roles: no SQL, no data changed), then `projects/0010` as above.
- **How to update.**
  1. Make a backup first: the PostgreSQL database (`pg_dump`) and the `itpm_media` volume.
  2. Keep the previous image (do not delete it) so that you can go back to it.
  3. Start the 1.3.0 image with the same `docker.env` and the same volumes.
- **Going back one version works on the same database.**
  - **To 1.2.0:** it keeps working after `projects/0010`. It ignores the three new columns, and the database fills
    in their defaults when 1.2.0 creates or saves a project. The types, partners and budgets entered meanwhile stay
    in the database (1.2.0 doesn't show them) and come back with 1.3.0.
  - **To 1.1.0:** first give every executive another role (Administration > Users): 1.1.0 doesn't know the
    "Executive" role, so an executive would see nothing there.
- **Configuration files.** Only the image tag changed in `docker-compose.yml` and `delivery/manifest.yml` (now
  `registry-mtnima.gov.mr/ddirepo/mchariee:1.3.0`).

## 1.2.0 (2026-11-24)

### What changes for the people who use Mchariee

- **A read-only "Executive" role.** An admin can give it in Administration > Users. An executive sees every project,
  task, team, person page, contribution figure and activity, and can open every report and export, but changes
  nothing: no edits, no status changes, no comments, no files. They are never a manager or a team member and are
  never given tasks.
- **People overview** moved out of Administration to its own page (`/people/overview/`), in the menu of admins and
  executives. The old address still leads there.

### What MTNIMA needs to know

- **No new settings.**
- **One database migration, `accounts/0008`.** It only adds the new role to the list of choices of a user's role:
  it sends no SQL to PostgreSQL (`sqlmigrate` shows "no-op") and changes no data; every account keeps its role.
  It applies by itself when the new version starts, and it was rehearsed on a copy of the live database.
- **How to update.**
  1. Make a backup first: the PostgreSQL database (`pg_dump`) and the `itpm_media` volume.
  2. Keep the 1.1.0 image (do not delete it) so that you can go back to it.
  3. Start the 1.2.0 image with the same `docker.env` and the same volumes.
- **Going back to 1.1.0** works on the same database, but first give every executive another role (Administration >
  Users): 1.1.0 doesn't know the "Executive" role, so an executive would see nothing there.
- **Configuration files.** Only the image tag changed in `docker-compose.yml` and `delivery/manifest.yml` (now
  `registry-mtnima.gov.mr/ddirepo/mchariee:1.2.0`).

## 1.1.0 (prepared on 2026-11-18)

### What changes for the people who use Mchariee

- **Clickable links.** Web addresses written in comments and in task or project descriptions can be clicked; they open in a new tab.
- **Teams in the project list.** The project list shows each project's team as small pictures, so you see who works on a project before opening it.
- **Behind schedule.** A project's page compares its progress with the progress expected by today and says when it is more than 10 points behind.
- **Late projects stand out.** In the project list and on the Dashboard, late projects are marked in red and projects behind schedule in orange, always with a word, not only a colour.
- **Projects at a glance.** The home page counts your projects by status (planned, in progress, on hold, completed) and shows how many are late, behind schedule or have a blocked task. Each number opens the matching list. The Dashboard also counts the projects behind schedule.
- **File previews.** PDFs and pictures (PNG, JPEG, GIF, WebP) attached to a task can be looked at without downloading them: pictures show as thumbnails, PDFs open in the browser's viewer. Other files are downloaded as before.
- **Contribution summary.** A person's page shows their work in figures (tasks done, open and overdue tasks, tasks done on time, comments, files, last activity). Only the person, the admins, and their project managers (limited to their own projects) see these figures. Admins also get a "People overview" in Administration.
- **A reason for blocking.** Setting a task to "Blocked" now asks why. The reason is added to the task's comments with the name of the person who blocked it. Tasks that were already blocked are not affected.

### What MTNIMA needs to know

- **No new settings.** `docker.env` stays exactly as it is.
- **No database migration.** The database structure is the same as in 1.0.2: nothing changes in the database when the new version starts.
- **How to update.**
  1. Make a backup first: the PostgreSQL database (`pg_dump`) and the `itpm_media` volume.
  2. Keep the 1.0.2 image (do not delete it) so that you can go back to it.
  3. Start the 1.1.0 image with the same `docker.env` and the same volumes.
- **Going back to 1.0.2** works on the same database, because 1.1.0 changes nothing in its structure. The only visible trace: the blocking reasons written with 1.1.0 show in 1.0.2 as ordinary comments starting with "[blocked]".
- **Configuration files.** Only the image tag changed in `docker-compose.yml` and `delivery/manifest.yml` (now `registry-mtnima.gov.mr/ddirepo/mchariee:1.1.0`). The French and Arabic comments of `manifest.yml`, which were garbled in the 1.0.2 copy, are readable again; no setting in it changed.
- **Browsers.** The file previews were checked in Edge and Chrome.

## 1.0.2

The version in use at MTNIMA when 1.1.0 was prepared.
