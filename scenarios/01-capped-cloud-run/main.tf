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
  description = "GCP project ID (override with TF_VAR_project_id for live Cloud Run deployment in Lab 3)"
  type        = string
  default     = "workshop-finops-sandbox"
}

provider "google" {
  project = var.project_id
  region  = "us-central1"
}

resource "google_cloud_run_v2_service" "api" {
  name     = "workshop-capped-api"
  location = "us-central1"
  ingress  = "INGRESS_TRAFFIC_ALL"

  labels = {
    owner       = "platform-team"
    cost_center = "cc-1042"
    environment = "dev"
  }

  template {
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"
      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }
    }
  }
}

output "service_url" {
  description = "Live Cloud Run service URL after terraform apply"
  value       = google_cloud_run_v2_service.api.uri
}
