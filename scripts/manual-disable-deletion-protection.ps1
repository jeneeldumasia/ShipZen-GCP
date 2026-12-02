# Manual script to disable deletion protection on GKE cluster
param(
    [string]$ProjectId = $env:GCP_PROJECT_ID,
    [string]$Zone = "us-central1-c"   # the GKE cluster is zonal
)
if (-not $ProjectId) {
    Write-Host "Set the GCP project: -ProjectId <id> or `$env:GCP_PROJECT_ID." -ForegroundColor Red
    exit 1
}

Write-Host "Disabling deletion protection on shipzen-cluster..." -ForegroundColor Cyan

# Update the cluster directly via gcloud
gcloud container clusters update shipzen-cluster `
  --zone $Zone `
  --no-deletion-protection `
  --project $ProjectId

if ($LASTEXITCODE -eq 0) {
    Write-Host "`n✅ Deletion protection disabled successfully!" -ForegroundColor Green
    Write-Host "`nYou can now destroy the cluster with:" -ForegroundColor Yellow
    Write-Host "  cd terraform" -ForegroundColor White
    Write-Host "  terraform destroy -auto-approve" -ForegroundColor White
} else {
    Write-Host "`n❌ Failed to disable deletion protection" -ForegroundColor Red
    Write-Host "Error code: $LASTEXITCODE" -ForegroundColor Red
}
