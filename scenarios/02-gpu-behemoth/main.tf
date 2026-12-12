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

resource "google_compute_instance" "a100_training_node" {
  name         = "workshop-gpu-behemoth"
  machine_type = "a2-highgpu-1g"
  zone         = "us-central1-a"
  description  = "Ad-hoc ML experiment node with integrated NVIDIA A100 40GB GPU"

  labels = {
    owner       = "ml-experiments"
    cost_center = "cc-3010"
    environment = "dev"
  }

  scheduling {
    on_host_maintenance = "TERMINATE"
  }

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 100
    }
  }

  network_interface {
    network = "default"
  }
}
