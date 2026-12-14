Mchariee - update pack, version 1.6.0 (from 1.0.2, the version running now)
===================================================================

Files in this pack
  mchariee-1.6.0.tar      the application image (Docker)
  docker-compose.yml      the app + its PostgreSQL 16 database, as before: only the image tag changed (itpm:1.6.0)
  docker.env.example      the list of settings: unchanged since 1.0.2, so your docker.env stays exactly as it is
  DEPLOY-DOCKER.md, EMAIL-M365-SETUP.md   guides
  CHANGELOG.md            what changed since 1.0.2, for the people who use the app and for you
                          (each version's "What MTNIMA needs to know")
Sent separately: the migrated database (a plain SQL file made with pg_dump, from PostgreSQL 16) and SHA256SUMS.txt
(the checksums of the pack and of the database file). Nothing in this pack contains a password.

What this update is
  The live database you sent was migrated to 1.6.0: every migration since 1.0.2 is applied, and it was checked
  (row counts before and after, the pages, what each role may see and do). The migrations only add tables, columns
  and choices: nothing was deleted, renamed or rewritten.
  The look changes (the national graphic charter: the green band with the State's emblem, new colours and fonts);
  how the app is used does not change. See CHANGELOG.md.

What stays yours, unchanged
  - your docker.env (no new setting; the same email settings);
  - the itpm_media volume (the uploaded files: they are NOT in the database file, so keep the volume as it is);
  - your proxy, its certificate, and the way it serves the app under https://ddi.mtnima.gov.mr/mchariee/
    (the app has no setting for this path: keep doing exactly what you do for 1.0.2);
  - the two scheduled jobs (reminders, outbox) and the nightly backups (see DEPLOY-DOCKER.md).

Before you start
  - Keep the database file you sent us, unchanged, and the 1.0.2 image (do not delete it): together they are the
    way back.
  - The live app stays stopped from the moment you made that database file until step 4: anything typed into the
    old app after that moment would not be in the migrated database.
  - Check the files you received:  sha256sum -c SHA256SUMS.txt   (Windows: Get-FileHash <file> -Algorithm SHA256)

1. Load the image
     docker load -i mchariee-1.6.0.tar

2. Use the new docker-compose.yml, or change the image tag in yours to itpm:1.6.0
   (in the manifest: registry-mtnima.gov.mr/ddirepo/mchariee:1.6.0).

3. Put the migrated database in place, the way you prefer, into PostgreSQL 16 or newer, into an empty database.
   For example, into the stack's own PostgreSQL (use your DB_USER and DB_NAME if you changed them):
     docker compose --env-file docker.env up -d db
     docker compose --env-file docker.env cp <migrated database>.sql db:/tmp/data.sql
     docker compose --env-file docker.env exec -T db psql -U itpm_user -d itpm -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
     docker compose --env-file docker.env exec -T db psql -U itpm_user -d itpm -v ON_ERROR_STOP=1 -f /tmp/data.sql
     docker compose --env-file docker.env exec -T db rm /tmp/data.sql

4. Start the application
     docker compose --env-file docker.env up -d
   Its log says "No migrations to apply": the database is already at 1.6.0.
   Check, through your proxy: https://ddi.mtnima.gov.mr/mchariee/healthz/ answers "ok"; the login page shows the
   green band with the emblem; log in with an existing account and open a project.

Going back to 1.0.2
  Stop the app, put back the database file you sent us (step 3 with that file), and start the 1.0.2 image.
  Anything done in 1.6.0 meanwhile is lost. Never start 1.0.2 on the migrated database.

Logs: docker compose --env-file docker.env logs web --tail 50
NEVER run "docker compose down -v": it deletes the database and the uploaded files.
