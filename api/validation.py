"""Input rules shared by the API's request models and endpoints."""
import re

# Repo URL allowlist — same pattern used in builder/main.py
# Use \A and \Z anchors to prevent newline injection
_REPO_URL_RE = re.compile(
    r'\A(https://[a-zA-Z0-9._/:\-@]+\.git'
    r'|https://[a-zA-Z0-9._/:\-@]+'
    r'|git@[a-zA-Z0-9._\-]+:[a-zA-Z0-9._/\-]+\.git)\Z'
)

# Branch names: the worker re-checks with the same pattern before it clones.
# Slashes are allowed (feature/x); git's own forbidden shapes are rejected too,
# so a name can't look like an option (-x) or walk paths (a/../b).
_BRANCH_RE = re.compile(r'^[a-zA-Z0-9_.\-/]{1,200}$')


def valid_branch(name) -> bool:
    return (isinstance(name, str) and bool(_BRANCH_RE.match(name))
            and not name.startswith(("-", "/", "."))
            and not name.endswith(("/", ".", ".lock"))
            and ".." not in name and "//" not in name and "/." not in name)


def check_branch(v):
    """pydantic field validator body: None passes, anything else must be a valid branch."""
    if v is not None and not valid_branch(v):
        raise ValueError("branch must be a valid git branch name (letters, digits, '.', '_', '-', '/')")
    return v

# Namespace reservation: tenants cannot claim any name used by the platform at
# the cluster level. Prefixes cover Kubernetes system namespaces; exact names
# cover every infra namespace that Terraform/Helm installs into this cluster.
# This list must be updated whenever a new cluster-level namespace is added.
_RESERVED_NS_PREFIXES: tuple[str, ...] = (
    'kube-',       # Kubernetes system (kube-system, kube-public, kube-node-lease)
    'shipzen-',    # Platform core  (shipzen-system, shipzen-build)
    'gke-',        # GKE managed    (gke-managed-*, gmp-*)
    'gmp-',        # GKE monitoring
    'envoy-',      # Envoy gateway system
)
_RESERVED_NS_EXACT: frozenset[str] = frozenset({
    # Kubernetes system
    'default', 'kube-system', 'kube-public', 'kube-node-lease',
    # Platform infrastructure
    'argocd', 'observability', 'kyverno', 'keda',
    'external-secrets', 'external-dns',
    'velero',
})

# Kubernetes namespace name rules: lowercase alphanumeric and hyphens, 3–63 chars
_NAMESPACE_RE = re.compile(r'^[a-z0-9][a-z0-9\-]{1,61}[a-z0-9]$')
# Display names: no quotes, colons, newlines or other YAML-significant characters
_PROJECT_NAME_RE = re.compile(r'\A[A-Za-z0-9][A-Za-z0-9 ._\-]{0,62}\Z')

# Env var key validation: standard POSIX env var names (uppercase, digits, underscore)
_ENV_KEY_RE = re.compile(r'^[A-Z_][A-Z0-9_]{0,254}$')
_ENV_VALUE_MAX = 32 * 1024  # 32 KB — well within Secret Manager's 64 KB limit
