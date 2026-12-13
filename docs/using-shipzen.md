# Deploying an app on ShipZen

ShipZen builds your GitHub repository into a container and runs it at its own
HTTPS address. This page covers what your repository needs and what you can do
once it's running.

## 1. Make your repository buildable

ShipZen picks the build method automatically:

| Your repo has | ShipZen uses |
|---|---|
| A `Dockerfile` (at the root, or in the build folder you choose) | **Kaniko** builds exactly that Dockerfile |
| No Dockerfile | **Cloud Native Buildpacks** (Paketo) detect the language and build the image; a plain static site is served by a small Node server |

Whatever the method, **your app must listen on `0.0.0.0` and on the port in the
`PORT` environment variable** (8080 unless you choose another port when
deploying). This is the cause of most "deployed but offline" problems.

**Node.js**: `package.json` with a `start` script.
```json
{ "scripts": { "build": "next build", "start": "next start -p $PORT" } }
```

**Python**: `requirements.txt` (or `pyproject.toml` / `Pipfile`) plus a `Procfile`.
```text
web: uvicorn main:app --host 0.0.0.0 --port $PORT
```

**Go**: `go.mod` and `go.sum` at the root.

**Dockerfile**: any base image.
```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
```

**Optional `shipzen.yaml`** at the repository root:
```yaml
buildContext: services/web      # build this subfolder instead of the root (monorepos)
port: 3000                      # overrides the port chosen in the UI
health_check_path: /healthz     # readiness check path
```

## 2. Deploy

1. Sign in at https://shipzen.jeneeldumasia.codes with GitHub.
2. **New project**: give it a name. ShipZen suggests a namespace (the project's
   own Kubernetes space) from it.
3. **Deploy** on the project page: enter the repository URL, pick the branch,
   and set the container port and, for a monorepo, the build folder. You'll see
   the build log live. The project stays tied to this repository: deploying a
   different one needs a new project. After the first deploy, the form starts
   with the last deployment's repository, branch, port and build folder.
4. When it says **Running**, the app's address is linked at the top of the
   project page and on the deployment page. A release's own address has the
   pattern `<8 chars>-<project>-shipzen.jeneeldumasia.codes`; with a vanity URL
   (below), the project page links that instead.

When a newer release goes live, the one before it is scaled down and shows as
**Standby**. Its release URL stops answering, but it is kept so **Rollback** can
return to it quickly.

With the ShipZen GitHub App installed on the repository, a push to the project's
branch deploys automatically (pushes to other branches are ignored). The branch is
the one the project first deployed; editors can change it under **GitHub
Integration** on the project page. A project
builds one release at a time, so a push that arrives while one is building waits:
the project page shows it, and it deploys as soon as the current release finishes.
If several arrive meanwhile, only the newest is deployed. To push without
deploying (a README fix, say), put `[skip deploy]` in the commit message; only
the newest commit of the push is checked.

**Pull-request previews.** With the App installed, opening or updating a pull
request builds a preview of it at its own URL, which ShipZen comments on the pull
request (the App needs *Pull requests: write* for that). Closing the pull request
removes the preview. Previews are for branches of the same repository only,
never forks, and at most 3 pull requests per project have one at a time.

**Give it a stable, free URL.** Each release gets its own URL, which changes on
every deploy. On the project page, under **Vanity URL**, pick a name such as
`myapp` and the project is reachable at `https://myapp-shipzen.jeneeldumasia.codes`.
That URL always points at the live release, survives redeploys and rollbacks,
and costs nothing. Names are 3–40 lowercase letters, digits and hyphens, unique
across ShipZen. A few names are reserved (`grafana`, `argocd`, `api`, …), and so
is the release-URL shape: a hyphen as the 9th character.

## 3. Configure

- **Environment variables and secrets**: project → Environment. Values are
  stored in Google Secret Manager, never in ShipZen's database, and reach your
  app as normal environment variables on the next deploy or restart. To add
  many at once, use **Paste .env** and paste the file: lines that can't be read
  are listed and skipped, keys you already have are replaced, and the rest stay.
  All of a project's variables together must stay under 64 KB.
- **Members**: project → Members (owners and platform admins). Owners and editors can deploy
  and change settings; viewers can only look. Add people by the email on their
  ShipZen account (capitals don't matter), switch a member between editor and
  viewer with the menu beside their name, and remove them with the bin icon. A
  change of role takes effect on their next request. To hand the project to
  someone else, add them first, then pick **Make owner** in that menu; you stay
  on as an editor.
- **Scaling**: project → Scaling. Pick a size (Small, Medium or Large) and the
  minimum and maximum number of instances; with a maximum above the minimum,
  ShipZen adds instances when CPU use is above 70%. The card shows the hourly
  cost while the platform is up.
- **Emails**: owners and editors get an email when a deploy goes live, fails,
  or its app keeps crashing, and when a pull request preview is ready. A preview
  that fails says so and names the pull request; the live app isn't touched.
  Emails go to the verified address on your GitHub account, only when the
  platform has a Resend key set up. Turn yours off or on with the bell icon in
  the top bar.

## 4. Operate

| You want to | Do this |
|---|---|
| Go back to the previous version | **Roll back** on the project page. It asks first, naming the release it returns to. It's immediate while that release is still running (about 10 minutes after the switch), otherwise its saved image is deployed again without rebuilding |
| Restart after changing env vars | **Restart** |
| Stop a build | **Cancel** |
| Read a finished build's output | **View build log** on the deployment page (copy or download it from the panel's top bar) |
| See who deployed, rolled back or changed a variable | **Activity** on the project page, or **Recent activity** on the dashboard for all your projects |
| See logs, traffic, errors, crashes | **Logs and charts in Grafana** on the project page (Grafana's **ShipZen — Your app** dashboard, with your project picked) |

Keyboard shortcuts (when no text field has focus): **Ctrl/⌘ K** opens the command
palette, **N** starts a new project, **D** opens Deploy on a project page, and
**R** redeploys on a deployment page (after asking).

## When it doesn't work

| Symptom | Check |
|---|---|
| Build fails with "No start command could be found" | Node: add a `start` script. Python: add a `Procfile`. |
| Build succeeds, app shows Offline | It isn't listening on `0.0.0.0:$PORT`, or it crashes at start (look at its logs) |
| App restarts over and over | Memory: the Grafana "How hard the app is working" chart near 100% |
| 502/503 from the URL | The app is still starting, or crashed; look at the Crashes panel |
