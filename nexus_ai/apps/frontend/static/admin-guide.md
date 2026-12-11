# Framecraft Admin Guide

## Access and roles

Create the first administrator from the `nexus_ai` directory with
`python manage_admin.py admin@example.com`. The command prompts for a password
and promotes or creates that account as a verified superuser. Sign in at
`/frontend/`; administrators are sent to the separate `/frontend/admin` page.
The API validates permissions on every protected request.

The Users panel can create regular accounts and review account activity,
projects, media, credit history, payments, and subscriptions. User details also
let administrators adjust credits, assign plans, and allow all active models or
set a model allowlist.
The overview summarizes active accounts, providers, models, and support messages
awaiting a reply.

## Model configuration

In the Provider models card, upload a JSON object or a list of model objects.
The `id` is the model key used by generation. Use `protocol: "gradio_queue"`
and a public `base_url` for Gradio. `hosting_mode` can be `gradio` (direct) or
`vastai` (on-demand Vast.ai). Re-uploading a model ID updates its configuration.
The model's Edit action also exposes its full capabilities JSON.

The `base_url` can be changed through the associated Provider's Edit action; it
is used by the generation worker. If several models share a `provider_key`,
they share that endpoint. Without a `provider_key`, the importer creates a
separate provider entry for the model.

Never put credentials in the JSON file. Set a server-side environment variable
and refer to its name with `api_token_env`. `auth_type` supports `none`,
`bearer`, `token`, or `header`; header authentication may use `auth_header`.
Uploads containing a non-empty `api_token` are rejected.

Model configuration controls which settings appear in the Studio: resolutions,
aspect ratios, durations, quality presets, languages, LoRAs, and feature flags.
`input_fields` selects the values sent to Gradio. `defaults` provides model
defaults; additional scalar defaults become editable controls. Reference-image
limits and start/end frame support are enforced by the backend. Model visibility
can be restricted per account from the user details panel.

Configure Vast.ai from the **Vast.ai setup** section in the administration
console. The API key is encrypted at rest using the application secret and is
never returned to the browser. Choose a template hash or Docker image, then
configure the GPU query, disk size, startup timeout, port, and container
arguments. The launched image/template must start Gradio on that port.
Reference images must be reachable by the worker; configure
`MEDIA_PUBLIC_BASE_URL` to the public API origin.

## Credits and media

The estimate and initial reservation are 11 credits per generated output
second, multiplied by scene duration. When a job finishes or is stopped, the
reservation is settled against measured GPU uptime and unused credits are
refunded. Worker count divides scenes into contiguous batches. Final-video
assembly reserves and consumes a flat 20 credits. The final video is available
to the project owner after assembly completes.

The application stores user media under the configured media root, enforces a
1 GiB per-user quota, and schedules deletion after 48 hours. Media is delivered
through signed, owner-scoped URLs rather than a public static-file mount.
`python start.py` starts the API, Redis, Celery worker, and Celery Beat together;
service output is written to `logs/redis.log` and `logs/celery.log`. The API
also starts managed services when run directly, and protects write endpoints
with Redis-backed rate limits.

Direct Gradio mode measures request wall time, which is an approximation and
includes queue/network delay. Vast.ai mode measures the worker lease from
readiness through teardown; exact GPU kernel time requires telemetry from the
model host.

## Studio

- Auto split detects numbered scenes, blank-line paragraphs, and otherwise
  treats each non-empty line as a scene. The explicit Each line and Blank lines
  modes are available as well.
- Drop image files from your computer into the media library or onto a scene,
  or use Attach. Set an image's role to reference, first frame, or last frame.
  Pinning adds an image to all scenes in the current project; pins are stored
  in the browser session.
- Use the **Project & settings** and **Timeline** buttons to switch the left
  sidebar; resize the clip grid to fit your workspace. **Profile** and **Media
  library** share the right sidebar.
- Prompt history includes text search, status filtering, and sorting. Projects
  can be permanently deleted after confirmation; active generation must stop
  first.
- The profile panel shows measured GPU uptime and lets users contact support.
  New support messages appear in the admin inbox and administrators can reply.
- Use **Use last frame as next start** on a generated clip to capture its final
  frame and upload it as the next scene's first-frame reference.
- **Play all** plays available clips as a playlist. **Download clips** downloads
  a ZIP of generated clips and any assembled video. **Create video · 20
  credits** assembles a single downloadable video.
- Generation status uses authenticated HTTP polling; WebSockets are optional.
