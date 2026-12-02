terraform {
  cloud {
    organization = "jeneel-shipzen"
    workspaces {
      name = "ShipZen-GCP-DevBox"
    }
  }
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

variable "gcp_project" {
  type = string
}

variable "gcp_region" {
  type    = string
  default = "us-central1"
}

provider "google" {
  project = var.gcp_project
  region  = var.gcp_region
}

# ── Persistent DevBox for development & cluster debugging ───────────────────

resource "google_compute_firewall" "allow_ssh_iap_devbox" {
  name    = "allow-ssh-iap-devbox"
  network = "default"

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  source_ranges = ["35.235.240.0/20"] # Google IAP IP range
  target_tags   = ["devbox"]
}

resource "google_service_account" "devbox_sa" {
  account_id   = "shipzen-devbox-sa"
  display_name = "ShipZen DevBox Service Account"
}

# Least privilege for the VM's own identity. It used to hold container.admin
# (cluster-admin through IAM) and artifactregistry.admin (could overwrite the
# platform images), so anyone with a shell on the devbox owned the cluster.
# container.developer works with workloads but not with cluster IAM/RBAC; the
# registry is read-only. For admin work, run gcloud as yourself (gcloud auth
# login) instead of as the VM.
resource "google_project_iam_member" "devbox_cluster_developer" {
  project = var.gcp_project
  role    = "roles/container.developer"
  member  = "serviceAccount:${google_service_account.devbox_sa.email}"
}

resource "google_project_iam_member" "devbox_ar_reader" {
  project = var.gcp_project
  role    = "roles/artifactregistry.reader"
  member  = "serviceAccount:${google_service_account.devbox_sa.email}"
}

resource "google_compute_instance" "devbox" {
  name                      = "shipzen-devbox"
  machine_type              = "c2-standard-4"
  zone                      = "${var.gcp_region}-a"
  allow_stopping_for_update = true

  tags = ["devbox"]

  # PREVENT ACCIDENTAL DESTRUCTION
  deletion_protection = true

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 50
      type  = "pd-balanced"
    }
  }

  network_interface {
    network = "default"
    access_config {
      # Ephemeral public IP to allow outbound internet access for apt-get downloads.
      # (Ingress is still 100% blocked by GCP default firewall rules).
    }
  }

  service_account {
    email  = google_service_account.devbox_sa.email
    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }

  metadata_startup_script = <<-EOT
    #!/bin/bash
    sudo apt-get update
    sudo apt-get install -y git jq curl wget tmux apt-transport-https ca-certificates gnupg lsb-release kubectl google-cloud-cli-gke-gcloud-auth-plugin python3 python3-pip python3-venv xvfb libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libgbm1 libasound2
    
    sudo mkdir -p /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/debian/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/debian $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
    
    sudo apt-get update
    sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    
    # Docker access for the people who log in. OS Login / guest-agent accounts are
    # created on first SSH, possibly before this script has created the docker group,
    # so (re)apply on every boot to every human account (UID 1000-59999).
    # The docker group is root-equivalent; that is acceptable on a single-owner devbox.
    getent passwd | awk -F: '$3 >= 1000 && $3 < 60000 {print $1}' | while read -r u; do
      sudo usermod -aG docker "$u"
    done
    
    # ── Install Remote Desktop Environment (XFCE + XRDP)
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y xfce4 xfce4-goodies xrdp
    sudo systemctl enable xrdp
    sudo adduser xrdp ssl-cert
    echo "xfce4-session" | sudo tee /etc/skel/.xsession
    
    # ── Install Browser-based IDE (code-server)
    # Using -4 to force IPv4 and prevent IPv6 connection timeouts
    export HOME=/root
    curl -fsSL -4 https://code-server.dev/install.sh | sh
  EOT
}
