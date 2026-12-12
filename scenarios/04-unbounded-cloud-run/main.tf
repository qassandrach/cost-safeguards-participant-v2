terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

variable "project_id" {
  description = "GCP project ID (override with TF_VAR_project_id for live deployment testing)"
  type        = string
  default     = "workshop-finops-sandbox"
}

provider "google" {
  project = var.project_id
  region  = "europe-west4"
}

resource "google_cloud_run_v2_service" "unbounded_api" {
  name     = "workshop-unbounded-service"
  location = "europe-west4"
  ingress  = "INGRESS_TRAFFIC_ALL"

  labels = {
    owner       = "growth-team"
    cost_center = "cc-4080"
    environment = "staging"
  }

  template {
    scaling {
      min_instance_count = 5
      max_instance_count = 100
    }

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"
      resources {
        limits = {
          cpu    = "4"
          memory = "8Gi"
        }
      }
    }
  }
}
