# Deployment plan — Google Cloud Run

## Current state

The application is containerized and can run locally with Docker Compose. It has not been deployed to a cloud service. This document and the manual workflow prepare a deployment path; they do not create cloud resources or spend money.

## Why Cloud Run

Cloud Run is a reasonable first hosting target for this small FastAPI demo because it runs the existing container, can scale to zero when idle, and does not require us to operate a VM or Kubernetes cluster. The first public demo uses synthetic data only and has no database or document storage.

## Public demo boundary

The manual workflow deploys an unauthenticated public demo only after a human explicitly confirms the workflow input. Do not deploy real taxpayer documents, values, manifests or secrets to this service. The demo's in-memory graph is generated from fictional values.

## Before deployment

1. Choose or create a dedicated Google Cloud project.
2. Confirm billing is enabled and review current Cloud Run, Cloud Build and Artifact Registry pricing.
3. Enable Cloud Run, Cloud Build and Artifact Registry APIs.
4. Configure GitHub Actions Workload Identity Federation; avoid a long-lived service-account JSON key.
5. Give the deployment service account only the required roles, including Cloud Run deployment, service-account use and source-build permissions.
6. Add the following GitHub repository variables: GCP_PROJECT_ID, GCP_REGION (suggested default: asia-south1), GCP_CLOUD_RUN_SERVICE (suggested default: dragdata-demo).
7. Add the following GitHub repository secrets: GCP_WIF_PROVIDER and GCP_SERVICE_ACCOUNT.
8. Set a budget alert before the first deployment.

## Deployment workflow

The workflow at .github/workflows/deploy-cloudrun.yml is manual only. It requires the operator to set confirm_public_demo to true. It deploys the current main branch using the existing Dockerfile, allows public unauthenticated access, sets minimum instances to zero and caps maximum instances at two.

The workflow does not run on push. No cloud resources have been created by this repository work.

## After deployment

- Open the Cloud Run URL and test the graph explorer, API health endpoint and year selector.
- Check logs for errors; do not log document contents or taxpayer values.
- Confirm min/max instance settings and budget alerts.
- Keep the public demo synthetic-only.
- If real document processing is later required, design a separate authenticated service with private storage, tenant isolation, retention controls and a security review. Do not simply add uploads to this public demo.

## Cost and approval

Cloud Run may scale to zero, but builds, requests, network transfer, image storage and other services can still incur charges. Review current pricing and approve the cloud project, region, public exposure and budget before running the workflow.
