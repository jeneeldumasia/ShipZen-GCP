# Cluster Operators
# External Secrets Operator, Gateway API, Envoy Gateway, ExternalDNS.
# All depend on GKE being ready. (KEDA was installed here but nothing used it.)

# ── External Secrets Operator ────────────────────────────────────────────────
resource "google_service_account" "eso_sa" {
  account_id   = "shipzen-eso-sa"
  display_name = "ShipZen External Secrets Operator Service Account"
}

# The platform store (gcp-secret-manager) syncs a fixed set of platform secrets
# into shipzen-system and observability. Its identity used to be able to read
# EVERY secret in the project, so anyone able to create an ExternalSecret there
# (e.g. an ArgoCD admin) could read anything. Now it can read only these.
# Adding a platform ExternalSecret for another Secret Manager secret? Add its
# name here too.
locals {
  eso_platform_secrets = [
    "shipzen-github",
    "shipzen-github-app",
    "shipzen-auth-secret",
    "shipzen-data-key",
    "shipzen-cloudflare-origin-cert",
    "shipzen-telegram",
  ]
}

resource "google_project_iam_member" "eso_secrets_accessor" {
  project = var.gcp_project
  role    = "roles/secretmanager.secretAccessor"
  member  = "serviceAccount:${google_service_account.eso_sa.email}"

  condition {
    title       = "ShipZen platform secrets only"
    description = "Secrets synced by the gcp-secret-manager ClusterSecretStore"
    expression = join(" || ", [
      for name in local.eso_platform_secrets :
      "resource.name.startsWith(\"projects/${data.google_project.this.number}/secrets/${name}/\")"
    ])
  }
}

resource "google_service_account_iam_binding" "eso_workload_identity" {
  service_account_id = google_service_account.eso_sa.name
  role               = "roles/iam.workloadIdentityUser"
  members = [
    "serviceAccount:${var.gcp_project}.svc.id.goog[external-secrets/external-secrets-sa]"
  ]
}

# Tenant ExternalSecrets use their own store and identity: it can read shipzen-project-* secrets and nothing else, so even a
# tenant manifest naming shipzen-github-app gets nothing. The platform store
# (gcp-secret-manager, identity eso_sa) only serves platform namespaces.
resource "google_service_account" "eso_tenant_sa" {
  account_id   = "shipzen-eso-tenant-sa"
  display_name = "ShipZen ESO for tenant namespaces (shipzen-project-* only)"
}

resource "google_project_iam_member" "eso_tenant_accessor" {
  project = var.gcp_project
  role    = "roles/secretmanager.secretAccessor"
  member  = "serviceAccount:${google_service_account.eso_tenant_sa.email}"

  condition {
    title      = "shipzen-project secrets only"
    expression = "resource.name.startsWith(\"projects/${data.google_project.this.number}/secrets/shipzen-project-\")"
  }
}

resource "google_service_account_iam_binding" "eso_tenant_workload_identity" {
  service_account_id = google_service_account.eso_tenant_sa.name
  role               = "roles/iam.workloadIdentityUser"
  members = [
    "serviceAccount:${var.gcp_project}.svc.id.goog[external-secrets/eso-tenant]"
  ]
}

resource "kubernetes_service_account" "eso_tenant" {
  metadata {
    name      = "eso-tenant"
    namespace = "external-secrets"
    annotations = {
      "iam.gke.io/gcp-service-account" = google_service_account.eso_tenant_sa.email
    }
  }
  automount_service_account_token = false
  depends_on                      = [helm_release.external_secrets]
}

resource "helm_release" "external_secrets" {
  name             = "external-secrets"
  repository       = "https://charts.external-secrets.io"
  chart            = "external-secrets"
  version          = "0.9.20"
  namespace        = "external-secrets"
  create_namespace = true
  wait             = true

  set {
    name  = "installCRDs"
    value = "true"
  }

  set {
    name  = "serviceAccount.create"
    value = "true"
  }

  set {
    name  = "serviceAccount.name"
    value = "external-secrets-sa"
  }

  set {
    name  = "serviceAccount.annotations.iam\\.gke\\.io/gcp-service-account"
    value = google_service_account.eso_sa.email
  }

  depends_on = [time_sleep.wait_for_cluster_auth]
}

# ── Gateway API CRDs ─────────────────────────────────────────────────────────
resource "null_resource" "gateway_api_crds" {
  triggers = {
    cluster_name = google_container_cluster.primary.name
  }
  provisioner "local-exec" {
    command = "gcloud container clusters get-credentials ${google_container_cluster.primary.name} --zone ${var.gcp_zone} --project ${var.gcp_project} && kubectl apply -f https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.2.0/standard-install.yaml"
  }
  depends_on = [time_sleep.wait_for_cluster_auth]
}

# ── Envoy Gateway ────────────────────────────────────────────────────────────
resource "helm_release" "envoy_gateway" {
  name             = "eg"
  repository       = "oci://docker.io/envoyproxy"
  chart            = "gateway-helm"
  version          = "v1.1.2"
  namespace        = "envoy-gateway-system"
  create_namespace = true

  depends_on = [time_sleep.wait_for_cluster_auth, null_resource.gateway_api_crds]
}

# ── ClusterSecretStore (ESO) ──────────────────────────────────────────────────
resource "time_sleep" "wait_for_eso_crds" {
  depends_on      = [helm_release.external_secrets]
  create_duration = "60s"
}

resource "null_resource" "cluster_secret_store" {
  triggers = {
    always_run = "${timestamp()}"
  }
  provisioner "local-exec" {
    command = <<EOT
      gcloud container clusters get-credentials ${google_container_cluster.primary.name} --zone ${var.gcp_zone} --project ${var.gcp_project}
      
      echo "Waiting for ClusterSecretStore CRD to be registered..."
      until kubectl get crd clustersecretstores.external-secrets.io >/dev/null 2>&1; do
        echo "Waiting for CRD..."
        sleep 5
      done
      kubectl wait --for condition=established --timeout=120s crd/clustersecretstores.external-secrets.io

      echo "Waiting for API server to serve the new CRD endpoint..."
      until kubectl get clustersecretstores.external-secrets.io >/dev/null 2>&1; do
        echo "Waiting for endpoint..."
        sleep 5
      done

      echo "Waiting for external-secrets webhook pod to be Ready..."
      kubectl wait --for=condition=Ready pod \
        -l app.kubernetes.io/name=external-secrets-webhook \
        -n external-secrets \
        --timeout=300s || true

      echo "Waiting 10s for webhook endpoint to register..."
      sleep 10

      rm -rf ~/.kube/cache

      MAX_RETRIES=36
      RETRY_COUNT=0
      until cat <<EOF | kubectl apply --server-side -f -
apiVersion: external-secrets.io/v1beta1
kind: ClusterSecretStore
metadata:
  name: gcp-secret-manager
spec:
  # Platform secrets: only for the platform's own namespaces.
  conditions:
    - namespaces: ["shipzen-system", "observability"]
  provider:
    gcpsm:
      projectID: "${var.gcp_project}"
---
apiVersion: external-secrets.io/v1beta1
kind: ClusterSecretStore
metadata:
  name: gcp-secret-manager-tenants
spec:
  conditions:
    - namespaceSelector:
        matchLabels:
          shipzen.jeneeldumasia.codes/tenant: "true"
  provider:
    gcpsm:
      projectID: "${var.gcp_project}"
      auth:
        workloadIdentity:
          clusterLocation: "${var.gcp_zone}"
          clusterName: "${google_container_cluster.primary.name}"
          clusterProjectID: "${var.gcp_project}"
          serviceAccountRef:
            name: eso-tenant
            namespace: external-secrets
EOF
      do
        RETRY_COUNT=$((RETRY_COUNT+1))
        if [ $RETRY_COUNT -eq $MAX_RETRIES ]; then
          echo "Failed to apply ClusterSecretStore after $MAX_RETRIES attempts."
          exit 1
        fi
        echo "Retrying kubectl apply (attempt $RETRY_COUNT/$MAX_RETRIES)..."
        sleep 5
      done
EOT
  }
  depends_on = [time_sleep.wait_for_eso_crds]
}

# ── ExternalDNS ──────────────────────────────────────────────────────────────
# The Cloudflare token lives in its own Secret. It used to be passed as a helm
# value, which put it in plain text in the helm release record (readable by
# anyone who can read Secrets in external-dns, or run `helm get values`).
resource "kubernetes_namespace_v1" "external_dns" {
  metadata {
    name = "external-dns"
  }
  depends_on = [time_sleep.wait_for_cluster_auth]
}

resource "kubernetes_secret_v1" "cloudflare_api_token" {
  metadata {
    name      = "cloudflare-api-token"
    namespace = kubernetes_namespace_v1.external_dns.metadata[0].name
  }
  data = {
    token = var.cloudflare_api_token
  }
}

resource "helm_release" "external_dns" {
  name             = "external-dns"
  repository       = "https://kubernetes-sigs.github.io/external-dns/"
  chart            = "external-dns"
  version          = "1.14.3"
  namespace        = kubernetes_namespace_v1.external_dns.metadata[0].name
  create_namespace = false

  values = [
    yamlencode({
      env = [{
        name = "CF_API_TOKEN"
        valueFrom = {
          secretKeyRef = {
            name = kubernetes_secret_v1.cloudflare_api_token.metadata[0].name
            key  = "token"
          }
        }
      }]
    })
  ]

  set {
    name  = "provider"
    value = "cloudflare"
  }

  set {
    name  = "sources[0]"
    value = "service"
  }

  set {
    name  = "sources[1]"
    value = "ingress"
  }

  set {
    name  = "sources[2]"
    value = "gateway-httproute"
  }

  set {
    name  = "domainFilters[0]"
    value = "jeneeldumasia.codes"
  }

  # Ensure it doesn't conflict with other deployments on the same domain
  set {
    name  = "txtOwnerId"
    value = "shipzen-cluster"
  }

  set {
    name  = "extraArgs[0]"
    value = "--cloudflare-proxied"
  }

  depends_on = [time_sleep.wait_for_cluster_auth, null_resource.gateway_api_crds]
}
