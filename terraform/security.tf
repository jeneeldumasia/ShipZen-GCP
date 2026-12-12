# ── Runtime Security (Kyverno) ────────────────────────────────────────────────
# Google-level runtime security requires admission controllers.
# Kyverno enforces policies like "No root pods" or "Images must come from ECR".

resource "helm_release" "kyverno" {
  name             = "kyverno"
  repository       = "https://kyverno.github.io/kyverno/"
  chart            = "kyverno"
  # Pinned: Kyverno 1.20 (12 Nov 2026) no longer runs kyverno.io ClusterPolicy
  # or PolicyException, which is everything in infra/system/tenant-policies.yaml
  # and the exceptions. Chart 3.8.1 = Kyverno 1.18.1, the newest line that still
  # enforces them. Unpin only after migrating to policies.kyverno.io (roadmap).
  version          = "3.8.1"
  namespace        = "kyverno"
  create_namespace = true
  wait             = true

  values = [
    yamlencode({
      installCRDs = true
      features = {
        policyExceptions = {
          enabled = true
        }
      }
      config = {
        resourceFilters = [
          "[Event,*,*]",
          "[*/*,kube-system,*]",
          "[*/*,kube-public,*]",
          "[*/*,kube-node-lease,*]",
          "[Node,*,*]"
          # observability and velero used to be listed here, which switched
          # Kyverno off for those namespaces entirely. They are now covered like
          # every other namespace; node-exporter has a narrow PolicyException
          # (infra/system/kyverno-exception.yaml).
        ]
      }
    })
  ]

  depends_on = [time_sleep.wait_for_cluster_auth]
}

resource "helm_release" "kyverno_policies" {
  name       = "kyverno-policies"
  repository = "https://kyverno.github.io/kyverno/"
  chart      = "kyverno-policies"
  version    = "3.8.1" # same release line as the kyverno chart above
  namespace  = "kyverno"

  create_namespace = true

  values = [
    yamlencode({
      # Global: enforce all policies cluster-wide.
      # Exceptions are handled via PolicyException resources below —
      # validationFailureActionOverrides only applies to the legacy
      # kyverno.io/v1 ClusterPolicy CRD. It has NO effect on the newer
      # policies.kyverno.io/v1alpha1 ValidatingPolicy resources that this
      # chart now installs. Use PolicyException instead.
      validationFailureAction = "Enforce"
      # CEL-based ValidatingPolicy instead of the legacy ClusterPolicy, which
      # Kyverno 1.20 no longer runs (needs Kyverno 1.17+). The exceptions in
      # infra/system/*exception*.yaml refer to these policies by name.
      policyType = "ValidatingPolicy"
    })
  ]

  depends_on = [helm_release.kyverno]
}

# The Pod Security exceptions (infra/system/kyverno-exception.yaml) normally reach
# the cluster through ArgoCD, which Terraform installs later. On a fresh cluster
# kube-prometheus-stack's node-exporter would hit the enforced policies first and
# be rejected, so apply the same file here, before monitoring. ArgoCD then keeps
# managing it.
resource "null_resource" "kyverno_exceptions" {
  triggers = {
    manifest = filesha256("${path.module}/../infra/system/kyverno-exception.yaml")
    cluster  = google_container_cluster.primary.id
  }
  provisioner "local-exec" {
    command = <<EOT
      set -e
      gcloud container clusters get-credentials ${google_container_cluster.primary.name} --zone ${var.gcp_zone} --project ${var.gcp_project}
      echo "Waiting for the PolicyException CRD..."
      until kubectl get crd policyexceptions.policies.kyverno.io >/dev/null 2>&1; do sleep 5; done
      kubectl wait --for condition=established --timeout=120s crd/policyexceptions.policies.kyverno.io
      kubectl apply -f ${path.module}/../infra/system/kyverno-exception.yaml
    EOT
  }
  depends_on = [
    helm_release.kyverno_policies,
    kubernetes_namespace.observability,
    kubernetes_namespace.shipzen_system,
  ]
}

# ── Builder Namespace ─────────────────────────────────────────────────────────
# No PolicyException any more. The old one allowed Unconfined seccomp for every
# Pod and Job in shipzen-build, for rootless BuildKit, which ShipZen no longer
# uses. Kaniko runs with RuntimeDefault seccomp (worker/builder.py).
