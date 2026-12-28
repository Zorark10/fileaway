# Deploy FileAway for $0/month

This guide uses four free tiers together:

| Layer | Service | Free-tier guardrail |
|---|---|---|
| Frontend | Vercel Hobby | Free, non-commercial, fair use |
| API | Vercel Hobby Python Function | Scales to zero when idle; cold starts and usage caps apply |
| Metadata database | Supabase Free PostgreSQL | 500 MB database; pauses after 7 days of low activity |
| File storage | Backblaze B2 | 10 GB stored; egress allowance is 3x average stored data |

Free allowances can change, and free services have no availability guarantee.
Check the provider pricing pages before relying on this for anything important.

The old Oracle Cloud files are archived in `deployment/legacy-oracle/` and are
not used.

`render.yaml` remains in the repository as a temporary rollback path while
share links created on the former Render API finish their 24-hour lifetime.
The live frontend points to `https://fileaway-api.vercel.app`.

## Architecture

```text
Browser
  |-- POST /uploads/authorize -----------> Vercel API
  |<-- presigned B2 PUT + upload token ----|
  |
  |-- PUT file ---------------------------> Backblaze B2 (host-only signature; size/type checked after)
  |
  |-- POST /uploads/complete ------------> Vercel API
  |                                         |-- HEAD object, verify size and type
  |                                         |-- insert metadata in Supabase
  |<-- share URL ---------------------------|
  |
Recipient
  |-- GET /files/share/{token} ----------> Vercel API (checks expiry)
  |<-- 302 to 5-minute presigned B2 URL ---|
  |-- GET file ---------------------------> Backblaze B2
```

- Uploads and downloads do not flow through the API function; B2 serves file
  bodies directly.
- A 302 redirect sends downloads directly to B2. Signed download URLs remain
  usable for up to 5 minutes after the link expiry time; the API itself rejects
  expired links immediately with `410`.
- Share links are random. There is no file listing endpoint.
- Local development keeps using SQLite and `uploads/`; production uses B2.

## Prerequisites

- A GitHub repository containing this project.
- Accounts at Supabase, Backblaze, Vercel, and GitHub.
- Python 3.10+ locally if you want to test or run helper scripts.

Do not put any secret in the frontend or commit it to the repository.

## 1. Create the Supabase database

1. Create a free Supabase project.
2. Open **Connect** and copy the **Session pooler** connection string. It uses
   port `5432` and an IPv4 host such as
   `aws-0-us-west-1.pooler.supabase.com`.
3. Use a URL shaped like this and add `?sslmode=require`:

```text
postgresql://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres?sslmode=require
```

Percent-encode special characters in the password. The application also accepts
`postgres://` and `postgresql://` URLs and converts them to the psycopg driver.

Use the session pooler rather than the transaction pooler on port `6543`;
psycopg can use prepared statements, which transaction pooling does not preserve.
Do not expose this URL to the frontend.

Run `python -m alembic upgrade head` against the production database before
deploying code that needs a new schema. Vercel Functions do not run a startup
migration command. The database only stores file metadata, so it stays small.

Supabase Free pauses a project after about 7 days of low activity. The cleanup
job in step 5 queries the database every 6 hours, which normally prevents this.
If a pause still happens, resume the project from the Supabase dashboard.

## 2. Create the Backblaze B2 bucket

1. Create a **private** bucket. Pick a region close to the API function, for
   example `us-west-004`.
2. Create an application key restricted to this bucket with these capabilities:
   `listBuckets`, `listFiles`, `readFiles`, `writeFiles`, `deleteFiles`.
   `listFiles` is also required by `ListObjectVersions`, and `deleteFiles` is
   required to permanently remove every version.
3. Note the endpoint, region, bucket name, key ID, and application key. B2's S3
   endpoint looks like `https://s3.us-west-004.backblazeb2.com`.
4. Do not make the bucket public. Downloads use short-lived signed URLs.

The runtime key is used by the API only. It cannot change bucket CORS settings.

### Configure CORS

The browser uploads directly to B2, so B2 must allow the Vercel origin with a
`PUT` preflight and the `content-type` request header. B2 keeps S3-compatible
and Native API CORS rules separately. Once a bucket has dashboard/Native rules,
the S3 `PutBucketCors` API rejects writes with `InvalidRequest: The bucket
contains B2 Native CORS rules. Please use B2 Native API instead.` The helper
therefore reads and updates CORS through the Native API (`b2_list_buckets` and
`b2_update_bucket`), so it sees the same rules the dashboard shows.

Create a temporary setup key with `listBuckets` and `writeBuckets` access. If B2
rejects a bucket-restricted key for the update, use an unrestricted key for this
one-time change. Then run the root helper from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

$env:B2_ENDPOINT_URL = "https://s3.us-west-004.backblazeb2.com"
$env:B2_REGION = "us-west-004"
$env:B2_BUCKET = "your-bucket"
$env:B2_SETUP_KEY_ID = "your-setup-key-id"
$env:B2_SETUP_APP_KEY = "your-setup-application-key"

.\.venv\Scripts\python.exe fix_b2_cors.py
.\.venv\Scripts\python.exe fix_b2_cors.py --apply
```

The first command is a dry run. It authenticates with the setup key, lists the
complete Native API CORS rules, diagnoses the exact origin, `s3_put`
operation, and `content-type` header, and sends a harmless live `OPTIONS` probe
without writing anything. `--apply` sends `b2_update_bucket` with the complete
existing rule list plus one new rule, so every existing rule is preserved. The
update payload only includes `corsRules` (and the bucket revision), leaving
bucket type, info, lifecycle, encryption, and object-lock settings untouched.
The script then re-reads the rules and repeats the probe to verify the result.
It never edits or removes existing rules.

The production defaults are already the FileAway origin, bucket, endpoint, and
region, so the environment variables only need to match your bucket. Override
them with `--origin`, `--bucket`, `--endpoint`, `--region`, or `--max-age` as
needed. Delete the temporary setup key after configuring CORS.

`deployment/configure_b2_cors.py` is the older overwrite helper. Use
`fix_b2_cors.py` for diagnosis and safe repair.

## 3. Deploy the API on Vercel

1. Push the repository to GitHub. The root `.python-version` selects Python
   3.13, and `vercel.json` keeps frontend, tests, and deployment files out of the
   function bundle.
2. Import the repository as a **separate** Vercel project named `fileaway-api`.
   Set **Root Directory** to `./` and **Application Preset** to FastAPI. Select
   the API as a single project if Vercel detects multiple services.
3. Set these variables for Production. Store credentials and signing secrets as
   Vercel **Secret** variables, restricted to Production:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Supabase session pooler URL |
| `PUBLIC_BASE_URL` | `https://fileaway-api.vercel.app` |
| `CORS_ORIGINS` | `https://fileaway-share.vercel.app` |
| `B2_ENDPOINT_URL` | `https://s3.<region>.backblazeb2.com` |
| `B2_REGION` | B2 region, for example `us-west-004` |
| `B2_BUCKET` | Private bucket name |
| `B2_KEY_ID` | Runtime key ID |
| `B2_APP_KEY` | Runtime application key |

Also set `STORAGE_BACKEND=b2`, `B2_UPLOAD_PREFIX=uploads/`,
`SHARE_EXPIRY_HOURS=24`, `ORPHAN_GRACE_SECONDS=3600`, and the existing
`UPLOAD_SIGNING_SECRET` and `CLEANUP_SECRET`. Keep the upload signing secret
stable across deployments so an in-progress upload can complete. Run any pending
Alembic migrations against Supabase before deploying a schema-dependent build.

The API uses temporary storage under `/tmp` on Vercel; production files remain
in B2. The in-process scheduler is disabled on Vercel. GitHub Actions in step 5
handles cleanup. Vercel may scale a function to zero while idle, so an initial
request can have a cold start. The health check is `GET /health`.

If `PUBLIC_BASE_URL` or `CORS_ORIGINS` is wrong, share links or browser API
calls fail. Change the variable and redeploy to apply it.

## 4. Deploy the frontend on Vercel

1. Import the same GitHub repository into Vercel.
2. Set **Root Directory** to `frontend`. The Vite preset builds `npm run build`
   into `dist`.
3. Add this environment variable for Production:

```text
VITE_API_BASE_URL=https://fileaway-api.vercel.app
```

4. Deploy, then add the resulting Vercel origin, for example
   `https://fileaway-share.vercel.app`, to `CORS_ORIGINS` on the API project and
   to the B2 CORS rule. Redeploy the API after changing environment variables.

Vercel Hobby is intended for non-commercial use and is subject to fair-use
limits.

## 5. Schedule cleanup on GitHub Actions

Every six hours GitHub Actions runs cleanup directly against PostgreSQL and B2.
The API function does not run background cleanup.
A PostgreSQL advisory lock prevents overlapping cleanup across workers.

Before enabling the workflow, configure these GitHub Actions secrets using
the same production values as the Vercel API. Check that the database, bucket and
object prefix belong to the same deployment. Pairing an empty database
with a live bucket could cause valid files to be treated as orphans.

- DATABASE_URL (Supabase session pooler, TLS required)
- B2_ENDPOINT_URL, B2_REGION, B2_BUCKET, B2_KEY_ID, B2_APP_KEY
- B2_UPLOAD_PREFIX and ORPHAN_GRACE_SECONDS (explicitly set both)

The job needs no upload signing key or API cleanup secret. Dispatch it
manually on main to verify the scheduled job. The protected HTTP endpoint
remains available for manual checks.

Manual check:

```bash
curl -X POST \
  -H "X-Cleanup-Secret: $CLEANUP_SECRET" \
  https://fileaway-api.vercel.app/internal/cleanup
```

The endpoint returns `503` when `CLEANUP_SECRET` is unset, `401` for a wrong
secret, `409` if another cleanup is already running, and `500` when any expired
file could not be removed. A `500` response includes `expired_failed` and keeps
the metadata row so the next run retries instead of hiding the failure.

## Verify the deployment

1. Open `https://fileaway-api.vercel.app/health` and confirm `{"status":"ok"}`.
2. Upload a small file in the Vercel app.
3. Open the share link in a private window and confirm the download.
4. Confirm the B2 bucket contains an object under `uploads/`.
5. Check that the database row has `storage_backend = 'b2'`.
6. Wait for the link to expire or test a deliberately expired row. The API
   should return `410`, and cleanup should remove the B2 object and row. Confirm
   no old versions or delete markers remain.

## Operational notes

- **Cleanup is not exact-time.** Expired links are rejected immediately by the
  API, but physical deletion waits for the next GitHub Actions run. If the
  scheduled workflow is delayed, objects can remain in B2 temporarily.
- **Orphan cleanup** removes every version of unreferenced B2 objects under
  `uploads/` older than `ORPHAN_GRACE_SECONDS` (1 hour). It never scans local
  storage, so local files are not deleted by the production job.
- **Mixed storage** is supported. Each row records `storage_backend`, so old
  local rows and new B2 rows can coexist.
- **Existing local data does not move automatically.** If you have old files in
  `uploads/`, copy them to B2 and update their rows before switching that
  deployment to B2; otherwise those links will return `404`.
- **Backups:** Supabase Free does not provide backups. Export metadata
  periodically with `pg_dump` if the links matter. Losing the database means the
  share tokens are lost; the orphan sweep will eventually delete unreferenced
  B2 objects.
- **Function storage is temporary.** Production files belong in B2, not on the
  Vercel function filesystem.
- **GitHub can disable scheduled workflows** after a long period of repository
  inactivity. If cleanup stops, open the Actions tab and re-enable the workflow.
- **B2 lifecycle rules are not used for deletion.** B2's S3 lifecycle expiration
  hides objects with delete markers rather than permanently deleting them.
  Application cleanup lists object versions and sends `DeleteObjects` with each
  `VersionId`, including delete markers. This permanently removes versioned
  objects and does not leave recoverable versions behind.
- **B2 file versions are handled.** B2 keeps file versions, so cleanup removes
  every version rather than relying on a name-only delete that would leave older
  versions behind. `DeleteObjects` per-object errors are treated as failures, so
  metadata is retained and retried instead of being reported as a successful
  deletion.

## Free-tier limits and limitations

- 100 MiB (104,857,600 bytes) is the application upload limit. The browser
  rejects larger files before uploading. Each presigned PUT signs only `host`
  because B2 validates signed headers on the OPTIONS preflight, which cannot
  carry `Content-Type` or `Content-Length`; signing either makes the preflight
  fail. The browser still sends the authorized content type on the PUT, and CORS
  allows it. `/uploads/complete` performs a `HEAD` check for both size and
  content type before creating metadata. A mismatched object is deleted
  immediately, and an object that is never completed is removed by the orphan
  sweep after the grace period.
- Because `Content-Length` is not part of the signature, B2 may store an
  oversized body before `/uploads/complete` rejects it. The backend then deletes
  it and does not create a share record. If deletion fails, the unreferenced
  object is retried by orphan cleanup. A hard limit before upload would require
  a proxy upload or a storage upload mechanism that supports a signed
  `content-length-range`; this design does not provide that guarantee.
- The authorize endpoint is public and has no authentication or rate limiting.
  A malicious client can request signed upload URLs and store data in B2 for up
  to 30 minutes, or longer if it never completes and the cleanup job is down.
  Add rate limiting, a CAPTCHA, or authentication before promoting this widely.
- B2 free egress is 3x average monthly stored data. Heavy download traffic can
  exceed the free allowance.
- Vercel Functions can scale to zero when idle and have cold starts. Hobby usage
  is capped; check current Vercel limits before relying on the service.
- Supabase Free has 500 MB database, 5 GB egress, two active projects, and no
  backups. The database is metadata-only, so 500 MB is normally ample.
- Vercel Hobby is free for non-commercial use and subject to fair use.
- There is no malware scanning, password protection, or download analytics.
  Anyone with a link can download until expiry.

## Local development

Local mode needs no cloud accounts:

```dotenv
DATABASE_URL=sqlite:///./fileaway.db
UPLOAD_DIR=./uploads
PUBLIC_BASE_URL=http://127.0.0.1:8000
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
STORAGE_BACKEND=local
```

Install dependencies and run the API:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Run the frontend in a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

The frontend calls `/uploads/authorize`; in local mode the API returns
`{"mode":"proxy"}` and the browser uses the existing multipart `/upload`
endpoint.

## Troubleshooting

**Direct upload fails in the browser.** Run `python fix_b2_cors.py` and then
`python fix_b2_cors.py --apply` as described in the CORS section. Confirm the
result contains the exact origin `https://fileaway-share.vercel.app`, `PUT`, and
`content-type`, and that the live probe is allowed. Check that the runtime B2 key
has `writeFiles`. A `403` saying a header such as `content-length` or
`content-type` "is listed in signed headers, but is not present" is a preflight
failure: the presigned URL was created by older code. Deploy the current
`app/storage.py`, which signs only `host`. The frontend must still send the
`Content-Type` returned by `/uploads/authorize`; a type mismatch is rejected by
`/uploads/complete`.

**Share link returns 503.** The API could not create a presigned download URL.
Check the B2 runtime key, bucket name, region, and endpoint on the API project.

**Share link returns 404.** The metadata row may point to a missing object, or an
old local row has not been moved to B2.

**"Storage is temporarily unavailable".** B2 credentials are missing or wrong,
or B2 rejected the request. Check Vercel runtime logs. Never print the application key.

**Database connection errors.** Use the Supabase session pooler URL on port
`5432`, include `sslmode=require`, and percent-encode the password.

**First request is slow.** The Vercel function may have a cold start. Check
runtime logs and measure the first request separately from warm requests.
