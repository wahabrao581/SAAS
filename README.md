# SAAS

## Local video-generation app

The application is in [`nexus_ai/`](./nexus_ai). Local development uses SQLite at
`nexus_ai/db.sqlite3`. Database schema changes are managed with Fapix/Aerich
migrations; the app does not create or alter tables implicitly at startup.

## Current features

- JWT sign-in with user/admin roles, account profiles, subscriptions, credits,
  payment history, and user-to-admin support messages.
- Prompt-to-storyboard workflow: projects, automatic or manual scene splitting,
  editable prompts, scene approvals, background generation, and job status.
- Configurable provider/model catalog with Gradio and on-demand Vast.ai workers,
  per-user model access, worker count, and credit estimates/reservations.
- Image media library with image-only uploads, previews, per-scene references,
  first/last-frame roles, scene pinning, and final-frame-to-next-scene linking.
- Clip playback, batch downloads, final-video assembly, and optional realtime
  WebSocket updates with authenticated HTTP polling as a fallback.
- Admin console for user/account management, provider/model/plan configuration,
  user credits and access, payment confirmation, support replies, and Vast.ai
  settings.

```sh
cd nexus_ai
cp .env.example .env
# Replace SECRET_KEY with a random value before starting the API.
../.venv/bin/fapix makemigrations
../.venv/bin/fapix migrate
../.venv/bin/fapix runserver 8000 --host 0.0.0.0 --log-level info
```

Install Redis and FFmpeg for background jobs and video assembly. Start Redis in
its own terminal from `nexus_ai/`:

```sh
redis-server --bind 127.0.0.1 --port 6379
```

Run the Celery worker and Beat process in separate terminals from `nexus_ai/`.
The worker must consume every queue configured by the app:

```sh
../.venv/bin/celery -A celery_app:app worker --loglevel=INFO --queues=default,prompting,providers,subscriptions
../.venv/bin/celery -A celery_app:app beat --loglevel=INFO --schedule=/tmp/framecraft-celerybeat-schedule
```

Create the first administrator interactively (the password is not passed on the
command line):

```sh
../.venv/bin/python manage_admin.py admin@example.com
```

Sign in at `/frontend/`. Administrators are routed to `/frontend/admin`, where
they can manage users, providers, models and plans and import model JSON files.
Only the model configuration's non-secret settings belong in JSON. Put provider
credentials in server environment variables and reference their names with
`api_token_env`.

Direct Gradio workers use wall-clock request time as a usage approximation;
Vast.ai workers are metered from instance readiness until teardown. Exact GPU
kernel time requires telemetry from the hosted model and is not inferred by the
application.

The local `.env` file is loaded relative to `nexus_ai/`, and `DATABASE_URL`
must use a SQLite URL. The checked-in `.env.example` is a template; do not use
its placeholder secret in a deployed environment.