#!/usr/bin/env bash
# One-time Google Cloud setup for .github/workflows/deploy-gcp.yml. Needs gcloud (logged in, billing enabled on the
# project) and gh (logged in). Safe to re-run: existing resources are kept.
set -euo pipefail
PROJECT="${PROJECT:-goldenpath-517607}"
REGION="${REGION:-asia-south1}"          # Mumbai: nearest to Bengaluru
REPO="${REPO:-biggudawgg/goldenpath}"
SITE="${SITE:-https://goldenpath-delta.vercel.app}"
NUMBER=$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')
SA="github-deployer@$PROJECT.iam.gserviceaccount.com"
POOL="projects/$NUMBER/locations/global/workloadIdentityPools/github"

gcloud services enable run.googleapis.com artifactregistry.googleapis.com iam.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com --project "$PROJECT"
gcloud artifacts repositories describe goldenpath --location "$REGION" --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud artifacts repositories create goldenpath --repository-format docker --location "$REGION" --project "$PROJECT"
gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud iam service-accounts create github-deployer --display-name "GitHub Actions deployer" --project "$PROJECT"
for role in roles/run.admin roles/artifactregistry.writer roles/iam.serviceAccountUser; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role "$role" --condition None >/dev/null
done
# GitHub's OIDC tokens are trusted only for this repository
gcloud iam workload-identity-pools describe github --location global --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools create github --location global --display-name "GitHub Actions" --project "$PROJECT"
gcloud iam workload-identity-pools providers describe github --workload-identity-pool github --location global --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools providers create-oidc github --workload-identity-pool github --location global \
    --issuer-uri https://token.actions.githubusercontent.com \
    --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository" \
    --attribute-condition "assertion.repository=='$REPO'" --project "$PROJECT"
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$PROJECT" --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/$POOL/attribute.repository/$REPO" >/dev/null

gh variable set GCP_PROJECT --body "$PROJECT" -R "$REPO"
gh variable set GCP_REGION --body "$REGION" -R "$REPO"
gh variable set GCP_SERVICE_ACCOUNT --body "$SA" -R "$REPO"
gh variable set GCP_WIF_PROVIDER --body "$POOL/providers/github" -R "$REPO"
gh variable set SITE_ORIGIN --body "$SITE" -R "$REPO"
echo "Done. Run the workflow: gh workflow run deploy-gcp.yml -R $REPO --ref vehicle-only"
