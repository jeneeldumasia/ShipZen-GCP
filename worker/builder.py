from abc import ABC, abstractmethod
from typing import Dict, Any
import os

import logging


logger = logging.getLogger('builder')

# Images for the build pods. Each can be overridden (e.g. with a digest-pinned
# reference, "image:tag@sha256:...") through the worker's environment; the
# "Pin build images" workflow resolves the current digests and opens a PR that
# pins these defaults.
GIT_CLONE_IMAGE = os.environ.get("GIT_CLONE_IMAGE", "alpine/git:2.43.0@sha256:76fdb7210689fc26c6ff101c4adacf9d12d3d25a919a7d8ff42ebaef5bedba65")
# Zero-config builds (no Dockerfile in the repo). Cloud Native Buildpacks run
# as an ordinary user with no capabilities, so they work inside gVisor, where
# Nix (and so Nixpacks) can't start its builds.
BUILDPACKS_IMAGE = os.environ.get("BUILDPACKS_IMAGE", "paketobuildpacks/builder-jammy-base:0.4.704@sha256:24e4b88bd61eec81783421bd97c964d3c9c66547eb78b2304820b8e9759cebbd")
KANIKO_IMAGE = os.environ.get("KANIKO_IMAGE", "gcr.io/kaniko-project/executor:v1.23.2@sha256:9e69fd4330ec887829c780f5126dd80edc663df6def362cd22e79bcdf00ac53f")

# The clone, setup and buildpacks containers don't need root, so they don't get
# it. Kaniko (repos with their own Dockerfile) still runs as root: it has to, to
# unpack base images and run the Dockerfile's RUN steps, which is why builds run
# under gVisor on their own pool.
BUILD_UID = 1000
UNPRIVILEGED = {
    "runAsUser": BUILD_UID,
    "runAsGroup": BUILD_UID,
    "runAsNonRoot": True,
    "allowPrivilegeEscalation": False,
    "capabilities": {"drop": ["ALL"]},
    "seccompProfile": {"type": "RuntimeDefault"},
}
# Kaniko runs as root but not with root's full capability set. Docker's
# default set for `docker build` RUN steps, minus NET_RAW and MKNOD: enough to
# unpack layers (chown, chmod, setuid bits, file caps) and run package
# managers, while raw sockets and device nodes stay unavailable. Before, the
# container kept every capability the runtime grants by default.
KANIKO_CAPABILITIES = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "SETGID", "SETUID",
                       "SETPCAP", "NET_BIND_SERVICE", "SYS_CHROOT", "SETFCAP", "AUDIT_WRITE"]
KANIKO_SECURITY = {
    "runAsUser": 0,
    "allowPrivilegeEscalation": False,
    "capabilities": {"drop": ["ALL"], "add": KANIKO_CAPABILITIES},
    "seccompProfile": {"type": "RuntimeDefault"},
}
# The buildpacks builder image's own user (cnb, 1001, group 1000). The
# lifecycle needs its user in /etc/passwd and can't switch users without root,
# so it runs as this one: unprivileged, no capabilities, like UNPRIVILEGED.
BUILDPACKS_SECURITY = {**UNPRIVILEGED, "runAsUser": 1001, "runAsGroup": 1000}
# The images have no user 1000: give git a writable HOME, and git
# an identity so it never has to look the UID up in /etc/passwd.
UNPRIVILEGED_ENV = [
    {"name": "HOME", "value": "/tmp"},
    {"name": "GIT_COMMITTER_NAME", "value": "shipzen-build"},
    {"name": "GIT_COMMITTER_EMAIL", "value": "build@shipzen.invalid"},
    {"name": "GIT_AUTHOR_NAME", "value": "shipzen-build"},
    {"name": "GIT_AUTHOR_EMAIL", "value": "build@shipzen.invalid"},
]


STATIC_SERVER_JS = r"""const http = require('http');
const fs = require('fs');
const path = require('path');
const PORT = process.env.PORT || 8080;
const dirs = ['dist', 'build', 'out', 'public', '.'];
let DIR = __dirname;
for (const d of dirs) {
    if (fs.existsSync(path.join(__dirname, d, 'index.html'))) {
        DIR = path.join(__dirname, d);
        break;
    }
}
const mimeTypes = {
    '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css',
    '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpg',
    '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.woff': 'application/font-woff',
    '.woff2': 'application/font-woff2', '.ttf': 'application/font-ttf'
};
const INDEX = path.join(DIR, 'index.html');
function sendIndex(res) {
    fs.readFile(INDEX, (err, content) => {
        if (err) { res.writeHead(500); res.end('Error'); }
        else { res.writeHead(200, { 'Content-Type': 'text/html' }); res.end(content, 'utf-8'); }
    });
}
const server = http.createServer((req, res) => {
    let reqUrl;
    try { reqUrl = decodeURIComponent(req.url.split('?')[0]); } catch (e) { res.writeHead(400); res.end(); return; }
    // Only files inside DIR, and never dotfiles or this server itself.
    const filePath = path.resolve(DIR, '.' + path.posix.normalize('/' + reqUrl));
    const rel = path.relative(DIR, filePath);
    if (rel.startsWith('..') || path.isAbsolute(rel) ||
        rel.split(path.sep).some(p => p.startsWith('.')) || filePath === __filename) {
        res.writeHead(404); res.end('Not found'); return;
    }
    const extname = path.extname(filePath);
    if (!extname || reqUrl === '/') { sendIndex(res); return; }
    fs.readFile(filePath, (err, content) => {
        if (err) {
            if (err.code === 'ENOENT' || err.code === 'EISDIR') sendIndex(res);
            else { res.writeHead(500); res.end(`Server Error: ${err.code}`); }
        } else {
            res.writeHead(200, { 'Content-Type': mimeTypes[extname] || 'application/octet-stream' });
            res.end(content, 'utf-8');
        }
    });
});
server.listen(PORT, () => console.log(`Static server listening on port ${PORT} serving ${DIR}`));
"""


# The container that pushes the image, and where it reads the per-build registry
# credential (a Docker config.json). It also writes the pushed digest to its
# termination message, which the worker reads (worker/main.py: _build_digest).
REGISTRY_AUTH_MOUNTS = {"kaniko": "/kaniko/.docker", "buildpacks": "/registry-auth"}

# Build settings that reach a buildpacks build. Retry settings from
# worker/failure_rules.py are only passed on when they are in this list.
BUILDPACKS_ENV_KEYS = ("BP_LAUNCHPOINT", "BP_NODE_RUN_SCRIPTS", "NODE_OPTIONS")


def harden_build_job(job: dict, overrides: dict) -> dict:
    """Lock down a build Job. Builds run untrusted code.

    - No Kubernetes API token in the pod.
    - Kaniko's only registry credential is the per-build Docker config the
      worker creates (overrides["registry_secret_name"]): a 1-hour token that can
      push to shipzen-staging and nothing else. The pod has no Google identity of
      its own, and the build NetworkPolicy blocks the metadata server.
    """
    pod = job["spec"]["template"]["spec"]
    pod["automountServiceAccountToken"] = False
    # Own node pool, sandboxed with gVisor: a kernel or
    # container escape lands in the sandbox on a build-only node, not next to
    # the platform. BUILD_RUNTIME_CLASS="" turns gVisor off (e.g. if a tool
    # misbehaves under it) while keeping the separate pool.
    pod["nodeSelector"] = {"shipzen.jeneeldumasia.codes/node-type": "builder"}
    runtime_class = os.environ.get("BUILD_RUNTIME_CLASS", "gvisor")
    if runtime_class:
        pod["runtimeClassName"] = runtime_class
    # No pod-level fsGroup: the emptyDir volumes are world-writable (0777)
    # already, so the unprivileged containers can write to them without it.
    secret = overrides.get("registry_secret_name")
    if secret:
        pod.setdefault("volumes", []).append({
            "name": "registry-auth",
            "secret": {"secretName": secret, "items": [{"key": "config.json", "path": "config.json"}]},
        })
        for c in pod["containers"]:
            if c["name"] in REGISTRY_AUTH_MOUNTS:
                c.setdefault("volumeMounts", []).append(
                    {"name": "registry-auth", "mountPath": REGISTRY_AUTH_MOUNTS[c["name"]], "readOnly": True})
    return job


def git_auth_env_refs(secret_name):
    """Env for the clone container: git sends the token as a header, read from the
    per-build Secret. Unlike a token in the clone URL, this is never written to
    /workspace/.git/config, so a Dockerfile's `COPY . .` can't bake it into the image."""
    if not secret_name:
        return [{"name": "GIT_TERMINAL_PROMPT", "value": "0"}]
    return [
        {"name": "GIT_TERMINAL_PROMPT", "value": "0"},
        {"name": "GIT_CONFIG_COUNT", "value": "1"},
        {"name": "GIT_CONFIG_KEY_0", "value": "http.https://github.com/.extraheader"},
        {"name": "GIT_CONFIG_VALUE_0", "valueFrom": {"secretKeyRef": {"name": secret_name, "key": "GIT_AUTH_HEADER"}}},
    ]


class Builder(ABC):
    @abstractmethod
    def detect(self, workspace_path: str, overrides: dict = None) -> bool:
        """Return True if this builder can handle the repository."""

    @abstractmethod
    def generate_job_manifest(self, deployment_id: str, repo_url: str, branch: str, image_uri: str, overrides: dict) -> Dict[str, Any]:
        """Generate the Kubernetes Job manifest dictionary."""


class DockerfileBuilder(Builder):
    def detect(self, workspace_path: str, overrides: dict = None) -> bool:
        overrides = overrides or {}
        context_dir = overrides.get("buildContext", "").strip("/")
        return os.path.exists(os.path.join(workspace_path, context_dir, "Dockerfile"))

    def generate_job_manifest(self, deployment_id: str, repo_url: str, branch: str, image_uri: str, overrides: dict) -> Dict[str, Any]:
        # Use environment variables instead of f-string interpolation
        git_clone_env = [
            {"name": "GIT_REPO_URL", "value": repo_url},
            {"name": "GIT_BRANCH", "value": branch},
        ]
        git_clone_env += git_auth_env_refs(overrides.get("github_secret_name"))
        clone_cmd = 'git clone --depth=1 --branch "$GIT_BRANCH" "$GIT_REPO_URL" /workspace'

        context_dir = overrides.get("buildContext", "").strip("/")
        kaniko_context = f"dir:///workspace/{context_dir}" if context_dir else "dir:///workspace"

        return harden_build_job({
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": f"build-{deployment_id[:8]}",
                "namespace": "shipzen-build",
                "labels": {
                    "shipzen.jeneeldumasia.codes/deployment": deployment_id,
                    "shipzen.jeneeldumasia.codes/tier": "dockerfile",
                    "shipzen.jeneeldumasia.codes/trace-id": str(overrides.get("trace_id", deployment_id))
                }
            },
            "spec": {
                "backoffLimit": 0,
                "activeDeadlineSeconds": 1800,  # 30 mins
                "template": {
                    "spec": {
                        "restartPolicy": "Never",
                        "serviceAccountName": "shipzen-builder-sa",
                        "tolerations": [
                            {"key": "shipzen.jeneeldumasia.codes/dedicated",
                                "operator": "Equal", "value": "builder", "effect": "NoSchedule"}
                        ],
                        "initContainers": [
                            {
                                "name": "git-clone",
                                "image": GIT_CLONE_IMAGE,
                                "command": ["sh", "-c"],
                                "args": [clone_cmd],
                                "env": git_clone_env + UNPRIVILEGED_ENV,
                                "volumeMounts": [{"name": "workspace", "mountPath": "/workspace"}],
                                "resources": {
                                    "requests": {"cpu": "500m", "memory": "1Gi"},
                                    "limits": {"cpu": "1", "memory": "2Gi"}
                                },
                                "securityContext": dict(UNPRIVILEGED)
                            }
                        ],
                        "containers": [
                            {
                                "name": "kaniko",
                                "image": KANIKO_IMAGE,
                                "args": [
                                    f"--context={kaniko_context}",
                                    "--dockerfile=Dockerfile",
                                    f"--destination={image_uri}",
                                    # No shared remote layer cache: every build could write it, so one
                                    # tenant could poison another's layers. The digest of what was
                                    # pushed goes to the termination message for the worker.
                                    "--digest-file=/dev/termination-log"
                                ],
                                "resources": {
                                    "requests": {"cpu": "1", "memory": "2Gi"},
                                    "limits": {"cpu": "2", "memory": "4Gi"}
                                },
                                "volumeMounts": [
                                    {"name": "workspace", "mountPath": "/workspace"}
                                ],
                                "securityContext": dict(KANIKO_SECURITY)
                            }
                        ],
                        "volumes": [
                            {"name": "workspace", "emptyDir": {"sizeLimit": "10Gi"}}
                        ]
                    }
                }
            }
        }, overrides)


class BuildpacksBuilder(Builder):
    """Zero-config build with Cloud Native Buildpacks (Paketo).

    The lifecycle's creator detects the app, builds it and pushes the image to
    shipzen-staging, all as user 1000 with no capabilities, under gVisor. A static
    site, or an SPA with no start script, gets ShipZen's small Node server
    (server.cjs) as its start command, through BP_LAUNCHPOINT.
    """
    def detect(self, workspace_path: str, overrides: dict = None) -> bool:
        return True  # Fallback for all other repos

    @staticmethod
    def platform_env(overrides: dict) -> dict:
        env = {}
        if overrides.get("inject_server_js"):
            env["BP_LAUNCHPOINT"] = "server.cjs"
        if overrides.get("bp_node_run_scripts"):
            env["BP_NODE_RUN_SCRIPTS"] = overrides["bp_node_run_scripts"]
        for key, value in (overrides.get("build_env") or {}).items():
            env[key] = value
        return {k: str(v) for k, v in env.items() if k in BUILDPACKS_ENV_KEYS}

    def generate_job_manifest(self, deployment_id: str, repo_url: str, branch: str, image_uri: str, overrides: dict) -> Dict[str, Any]:
        git_clone_env = [
            {"name": "GIT_REPO_URL", "value": repo_url},
            {"name": "GIT_BRANCH", "value": branch},
        ]
        git_clone_env += git_auth_env_refs(overrides.get("github_secret_name"))
        context_dir = overrides.get("buildContext", "").strip("/")
        app_dir = f"/workspace/{context_dir}" if context_dir else "/workspace"
        platform_env = self.platform_env(overrides)

        # Values reach the script as environment variables, never interpolated.
        # .git is removed so the repo's history never ends up in the image.
        setup_script = """
set -e
# Group-writable, so the buildpacks user (same group) can write the app folder.
umask 0002
git clone --depth=1 --branch "$GIT_BRANCH" "$GIT_REPO_URL" /workspace
rm -rf /workspace/.git
cd "$BUILD_DIR"
mkdir -p /platform/env
for key in $PLATFORM_ENV_KEYS; do printf '%s' "$(printenv "PLATFORM_ENV_$key")" > "/platform/env/$key"; done
"""
        if overrides.get("inject_server_js"):
            setup_script += """
cat << 'EOF' > server.cjs
""" + STATIC_SERVER_JS + """EOF
"""
        # creator runs detect, analyze, restore, build and export in one go. It
        # runs as the builder image's own non-root user (BUILDPACKS_SECURITY):
        # it can't switch users without root, and looks its user up in
        # /etc/passwd, so it can't run as 1000 either. It pushes to shipzen-staging with the per-build credential. No shared
        # cache: one tenant could poison another's layers. The digest it pushed
        # goes to the termination message for the worker.
        build_script = r"""
set -euo pipefail
/cnb/lifecycle/creator -app="$APP_DIR" -layers=/layers -platform=/platform \
  -report=/layers/report.toml -log-level=info "$IMAGE"
digest=$(sed -n 's/^ *digest = "\(sha256:[0-9a-f]\{64\}\)".*/\1/p' /layers/report.toml | head -n 1)
if [ -z "$digest" ]; then echo "The build didn't report the digest of the image it pushed" >&2; exit 1; fi
printf '%s' "$digest" > /dev/termination-log
echo "Pushed $digest"
"""
        setup_env = git_clone_env + UNPRIVILEGED_ENV + [
            {"name": "BUILD_DIR", "value": app_dir},
            {"name": "PLATFORM_ENV_KEYS", "value": " ".join(sorted(platform_env))},
        ] + [{"name": f"PLATFORM_ENV_{k}", "value": v} for k, v in sorted(platform_env.items())]

        return harden_build_job({
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": f"build-{deployment_id[:8]}",
                "namespace": "shipzen-build",
                "labels": {
                    "shipzen.jeneeldumasia.codes/deployment": deployment_id,
                    "shipzen.jeneeldumasia.codes/tier": "buildpack",
                    "shipzen.jeneeldumasia.codes/trace-id": str(overrides.get("trace_id", deployment_id))
                }
            },
            "spec": {
                "backoffLimit": 0,
                "activeDeadlineSeconds": 1800,
                "ttlSecondsAfterFinished": 600,
                "template": {
                    "spec": {
                        "restartPolicy": "Never",
                        "serviceAccountName": "shipzen-builder-sa",
                        "tolerations": [
                            {"key": "shipzen.jeneeldumasia.codes/dedicated",
                                "operator": "Equal", "value": "builder", "effect": "NoSchedule"}
                        ],
                        "initContainers": [
                            {
                                "name": "setup",
                                "image": GIT_CLONE_IMAGE,
                                "command": ["sh", "-c", setup_script],
                                "env": setup_env,
                                "volumeMounts": [
                                    {"name": "workspace", "mountPath": "/workspace"},
                                    {"name": "platform", "mountPath": "/platform"},
                                ],
                                "resources": {
                                    "requests": {"cpu": "500m", "memory": "1Gi"},
                                    "limits": {"cpu": "1", "memory": "2Gi"}
                                },
                                "securityContext": dict(UNPRIVILEGED)
                            },
                        ],
                        "containers": [
                            {
                                "name": "buildpacks",
                                "image": BUILDPACKS_IMAGE,
                                "command": ["/bin/bash", "-c", build_script],
                                "env": [
                                    {"name": "APP_DIR", "value": app_dir},
                                    {"name": "IMAGE", "value": image_uri},
                                    {"name": "CNB_PLATFORM_API", "value": "0.12"},
                                    {"name": "DOCKER_CONFIG", "value": "/registry-auth"},
                                    {"name": "HOME", "value": "/tmp"},
                                ],
                                "resources": {
                                    "requests": {"cpu": "1", "memory": "2Gi"},
                                    "limits": {"cpu": "2", "memory": "4Gi"}
                                },
                                "volumeMounts": [
                                    {"name": "workspace", "mountPath": "/workspace"},
                                    {"name": "platform", "mountPath": "/platform"},
                                    {"name": "layers", "mountPath": "/layers"},
                                ],
                                "securityContext": dict(BUILDPACKS_SECURITY)
                            }
                        ],
                        "volumes": [
                            {"name": "workspace", "emptyDir": {"sizeLimit": "10Gi"}},
                            {"name": "platform", "emptyDir": {"sizeLimit": "16Mi"}},
                            {"name": "layers", "emptyDir": {"sizeLimit": "10Gi"}},
                        ]
                    }
                }
            }
        }, overrides)
