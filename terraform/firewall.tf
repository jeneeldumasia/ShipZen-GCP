# ── Firewall: traffic inside the cluster ──────────────────────────────────────
# GKE adds its own rules (gke-shipzen-cluster-*-all, -vms, -master) only when it
# creates the cluster. The teardown deletes every rule on shipzen-vpc before
# Terraform destroys the cluster, so when that destroy fails part way (as on
# Dec 13, when the node pool deletion timed out) the cluster survives without
# them and the next deploy doesn't bring them back. Pods on one node then can't
# reach another node: build pods can't resolve DNS (kube-dns runs on the
# platform pool) and `kubectl logs` times out on other nodes' kubelets.
# These rules cover the same ground and live in Terraform, so every deploy or
# apply restores them. No target tags: they match every VM in shipzen-vpc, and
# the sources are internal ranges only.

resource "google_compute_firewall" "cluster_internal" {
  name      = "shipzen-cluster-internal"
  network   = google_compute_network.vpc.name
  direction = "INGRESS"
  priority  = 900

  # Nodes and pods talking to each other across nodes.
  source_ranges = [
    google_compute_subnetwork.subnet.ip_cidr_range,
    google_container_cluster.primary.cluster_ipv4_cidr,
  ]

  allow {
    protocol = "tcp"
  }
  allow {
    protocol = "udp"
  }
  allow {
    protocol = "icmp"
  }
  allow {
    protocol = "sctp"
  }
}

resource "google_compute_firewall" "control_plane_to_nodes" {
  name      = "shipzen-control-plane-to-nodes"
  network   = google_compute_network.vpc.name
  direction = "INGRESS"
  priority  = 900

  # The private control plane reaching the kubelets and node services.
  source_ranges = ["172.16.0.32/28"] # private_cluster_config.master_ipv4_cidr_block in main.tf

  allow {
    protocol = "tcp"
    ports    = ["443", "10250"]
  }
}
