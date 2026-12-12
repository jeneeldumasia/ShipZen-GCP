provider "helm" {
  kubernetes {
    host                   = "https://${google_container_cluster.primary.endpoint}"
    token                  = data.google_client_config.default.access_token
    cluster_ca_certificate = base64decode(google_container_cluster.primary.master_auth.0.cluster_ca_certificate)
  }
}

resource "helm_release" "argocd" {
  name             = "argocd"
  repository       = "https://argoproj.github.io/argo-helm"
  chart            = "argo-cd"
  # Pinned (was unpinned, so every fresh cluster pulled whatever was newest).
  # Bump deliberately after reading the chart's upgrade notes.
  version          = "10.20.4"
  namespace        = "argocd"
  create_namespace = true

  # GitHub sign-in through Dex, when configured (sso.tf). Empty list otherwise.
  values = local.argocd_sso_values

  dynamic "set_sensitive" {
    for_each = local.argocd_sso_enabled ? [1] : []
    content {
      name  = "configs.secret.extra.dex\\.github\\.clientSecret"
      value = var.argocd_github_client_secret
    }
  }

  set {
    name  = "configs.cm.timeout\\.reconciliation"
    value = "15s"
  }

  set {
    name  = "server.extraArgs[0]"
    value = "--insecure"
  }

  depends_on = [time_sleep.wait_for_cluster_auth, helm_release.kube_prometheus_stack]
}

# Configure ArgoCD with GitHub App credentials (preferred method)
resource "null_resource" "argocd_github_app" {
  count = var.github_app_id != "" ? 1 : 0

  # Re-run whenever the App's credentials change. Without triggers this only
  # ran when the cluster was created, so after a key rotation ArgoCD kept the
  # old (deleted) key and every sync failed with 401 from GitHub. Only a hash
  # of the key is stored in Terraform state.
  triggers = {
    cluster      = google_container_cluster.primary.id
    app_id       = var.github_app_id
    installation = var.github_app_installation_id
    key_sha256   = sha256(var.github_app_private_key)
  }

  provisioner "local-exec" {
    # Pass the private key via env var to avoid writing it to disk.
    # 'printf' is used (not 'echo') so no trailing newline is appended.
    environment = {
      GITHUB_APP_PRIVATE_KEY = var.github_app_private_key
    }
    command = <<EOT
      gcloud container clusters get-credentials ${google_container_cluster.primary.name} --zone ${var.gcp_zone} --project ${var.gcp_project}
      # Create GitHub App credentials secret for ArgoCD securely without temp files
      printf '%s' "$GITHUB_APP_PRIVATE_KEY" | kubectl create secret generic github-app-repo-creds -n argocd \
        --from-literal=type=git \
        --from-literal=url=https://github.com/jeneeldumasia \
        --from-literal=githubAppID=${var.github_app_id} \
        --from-literal=githubAppInstallationID=${var.github_app_installation_id} \
        --from-file=githubAppPrivateKey=/dev/stdin \
        --dry-run=client -o yaml | kubectl apply -f -
      
      kubectl label secret github-app-repo-creds -n argocd \
        argocd.argoproj.io/secret-type=repo-creds --overwrite
    EOT
  }

  depends_on = [helm_release.argocd]
}

# The image tag each platform service runs, read from infra/kustomization.yaml
# (Build and Push writes it there). The ArgoCD Application below overrides the
# image names to add the registry path, and that override drops newTag from the
# kustomization, so the tag has to be in the override too. Before this the
# override had no tag and pods ran :latest, which can't be pushed more than once
# now that shipzen-platform's tags are immutable.
locals {
  platform_image_tags = {
    for image in yamldecode(file("${path.module}/../infra/kustomization.yaml")).images :
    image.name => image.newTag
  }
  platform_registry = "us-central1-docker.pkg.dev/${var.gcp_project}/shipzen-platform"
}

resource "null_resource" "argocd_apps" {
  # Re-apply when the cluster, the app source path or the pinned image tags change.
  # Previously used timestamp() which caused unnecessary forced syncs on every apply.
  triggers = {
    cluster_name = google_container_cluster.primary.name
    app_source   = "https://github.com/jeneeldumasia/ShipZen-GCP.git@HEAD:infra"
    # Re-apply when the pinned tags change, so the Application never falls back
    # to an older tag than the one committed.
    image_tags = jsonencode(local.platform_image_tags)
  }
  provisioner "local-exec" {
    command = <<EOT
      gcloud container clusters get-credentials ${google_container_cluster.primary.name} --zone ${var.gcp_zone} --project ${var.gcp_project}
      cat <<EOF | kubectl apply -f -
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: shipzen-platform
  namespace: argocd
spec:
  project: default
  source:
    repoURL: "https://github.com/jeneeldumasia/ShipZen-GCP.git"
    targetRevision: HEAD
    path: infra
    kustomize:
      images:
        - shipzen-api=${local.platform_registry}/api:${local.platform_image_tags["shipzen-api"]}
        - shipzen-controller=${local.platform_registry}/controller:${local.platform_image_tags["shipzen-controller"]}
        - shipzen-worker=${local.platform_registry}/worker:${local.platform_image_tags["shipzen-worker"]}
        - shipzen-ui=${local.platform_registry}/ui:${local.platform_image_tags["shipzen-ui"]}
  destination:
    server: https://kubernetes.default.svc
    namespace: shipzen-system
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
EOF
EOT
  }
  depends_on = [
    helm_release.argocd,
    helm_release.envoy_gateway,
    helm_release.external_secrets
  ]
}
