# One-time setup: lets the cluster read Google Secret Manager. Safe to run again.
#   gcloud auth login
#   ./argocd/external-secrets/setup-google.ps1 -Project <project-id>
# The project ID is not a secret; it is written into store.yaml, so commit that change.
param([Parameter(Mandatory)][string]$Project)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$namespace = 'external-secrets'
$secret = 'gcpsm-credentials'
$account = "external-secrets@$Project.iam.gserviceaccount.com"

gcloud services enable secretmanager.googleapis.com --project $Project

if (-not (gcloud iam service-accounts list --project $Project --filter "email=$account" --format 'value(email)')) {
    gcloud iam service-accounts create external-secrets --project $Project --display-name 'External Secrets (homelab)'
}
# Read only: the cluster can fetch values, not change or delete them.
gcloud projects add-iam-policy-binding $Project --member "serviceAccount:$account" `
    --role roles/secretmanager.secretAccessor --condition None --format none

# The store's namespace, and those that cluster.yaml puts Secrets in, so a rebuild can't stall on one.
foreach ($name in $namespace, 'velero', 'velero-ui', 'argocd', 'cert-manager', 'cloudflare-operator-system', 'screenhub') {
    if (-not (kubectl get namespace $name --ignore-not-found -o name)) { kubectl create namespace $name }
}

if (kubectl -n $namespace get secret $secret --ignore-not-found -o name) {
    Write-Host "$namespace/$secret already exists; no new key made."
} else {
    $key = Join-Path ([IO.Path]::GetTempPath()) "$([guid]::NewGuid()).json"
    try {
        gcloud iam service-accounts keys create $key --iam-account $account --project $Project
        kubectl -n $namespace create secret generic $secret "--from-file=secret-access-credentials=$key"
    } finally {
        Remove-Item $key -ErrorAction SilentlyContinue
    }
}

$store = Join-Path $PSScriptRoot 'store.yaml'
(Get-Content $store -Raw) -replace '(?m)^(\s*projectID: )\S+', "`${1}$Project" | Set-Content $store -NoNewline
Write-Host "Done. Commit $store."
