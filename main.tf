# Infrastructure as Code for the Meal Concierge agent.
# Provisions: required APIs, a least-privilege service account, Secret Manager
# secret, Cloud SQL (Postgres) for persistent sessions, Artifact Registry, and
# a Cloud Run service. Usage:
#   cd terraform && terraform init && terraform apply -var="project_id=YOUR_PROJECT"

terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.5"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

variable "project_id" { type = string }
variable "region" {
  type    = string
  default = "us-central1"
}
variable "image" {
  type        = string
  description = "Container image for the agent (built by CI)."
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

locals {
  services = [
    "aiplatform.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "sqladmin.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudtrace.googleapis.com",
    "logging.googleapis.com",
    "dlp.googleapis.com",
  ]
}

resource "google_project_service" "apis" {
  for_each           = toset(local.services)
  service            = each.value
  disable_on_destroy = false
}

resource "google_service_account" "agent" {
  account_id   = "meal-concierge-agent"
  display_name = "Meal Concierge Agent runtime"
}

resource "google_project_iam_member" "agent_roles" {
  for_each = toset([
    "roles/aiplatform.user",
    "roles/secretmanager.secretAccessor",
    "roles/cloudsql.client",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/dlp.user",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent.email}"
}

resource "random_password" "db" {
  length  = 24
  special = false
}

resource "google_secret_manager_secret" "db_password" {
  secret_id = "session-db-password"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "db_password" {
  secret      = google_secret_manager_secret.db_password.id
  secret_data = random_password.db.result
}

resource "google_sql_database_instance" "sessions" {
  name             = "meal-concierge-sessions"
  database_version = "POSTGRES_15"
  region           = var.region
  settings {
    tier = "db-f1-micro"
  }
  deletion_protection = false
  depends_on          = [google_project_service.apis]
}

resource "google_sql_database" "sessions" {
  name     = "sessions"
  instance = google_sql_database_instance.sessions.name
}

resource "google_sql_user" "agent" {
  name     = "agent"
  instance = google_sql_database_instance.sessions.name
  password = random_password.db.result
}

resource "google_artifact_registry_repository" "agent" {
  repository_id = "meal-concierge"
  location      = var.region
  format        = "DOCKER"
  depends_on    = [google_project_service.apis]
}

resource "google_cloud_run_v2_service" "agent" {
  name     = "meal-concierge-agent"
  location = var.region
  template {
    service_account = google_service_account.agent.email
    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.sessions.connection_name]
      }
    }
    containers {
      image = var.image
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "true"
      }
      # Password placeholder is filled from Secret Manager at runtime (config.py).
      env {
        name  = "SESSION_DB_URL"
        value = "postgresql+asyncpg://agent:{DB_PASSWORD}@/sessions?host=/cloudsql/${google_sql_database_instance.sessions.connection_name}"
      }
      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }
    }
  }
  depends_on = [google_project_iam_member.agent_roles]
}

output "service_url" {
  value = google_cloud_run_v2_service.agent.uri
}
