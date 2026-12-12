terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

provider "google" {
  project = "workshop-finops-sandbox"
  region  = "us-central1"
}

resource "google_compute_instance" "unlabeled_box" {
  name         = "workshop-unlabeled-vm"
  machine_type = "e2-micro"
  zone         = "us-central1-a"
  description  = "Quick test VM created without FinOps ownership or billing tags"

  # Intentionally missing `owner` and `cost_center` labels
  labels = {
    environment = "dev"
  }

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 20
    }
  }

  network_interface {
    network = "default"
  }
}
