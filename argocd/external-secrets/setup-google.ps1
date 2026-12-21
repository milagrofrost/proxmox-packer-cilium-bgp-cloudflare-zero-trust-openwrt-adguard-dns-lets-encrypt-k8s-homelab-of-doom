# Lets the cluster read Google Secret Manager, with no key: Google trusts tokens the cluster signs.
# Run it once, after a rebuild, and after the cluster's ServiceAccount signing key changes.
#   gcloud auth login
#   ./argocd/external-secrets/setup-google.ps1 -Project <project-id>
# It writes the project ID and audience into store.yaml. Neither is a secret, so commit that change.
param([Parameter(Mandatory)][string]$Project)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$namespace = 'external-secrets'
$serviceAccount = 'gcp-reader'
$pool = 'homelab'
$provider = 'kubernetes'
$subject = "system:serviceaccount:${namespace}:$serviceAccount"

gcloud services enable secretmanager.googleapis.com iam.googleapis.com sts.googleapis.com --project $Project
$number = gcloud projects describe $Project --format 'value(projectNumber)'
$poolPath = "projects/$number/locations/global/workloadIdentityPools/$pool"
$audience = "//iam.googleapis.com/$poolPath/providers/$provider"

# The store's namespace, and those that cluster.yaml puts Secrets in, so a rebuild can't stall on one.
foreach ($name in $namespace, 'velero', 'velero-ui', 'argocd', 'cert-manager', 'cloudflare-operator-system', 'screenhub') {
    if (-not (kubectl get namespace $name --ignore-not-found -o name)) { kubectl create namespace $name }
}
kubectl apply -f (Join-Path $PSScriptRoot 'serviceaccount.yaml')

if (-not (gcloud iam workload-identity-pools list --project $Project --location global --filter "name=$poolPath" --format 'value(name)')) {
    gcloud iam workload-identity-pools create $pool --project $Project --location global --display-name 'Homelab'
}

# Google gets the cluster's public signing keys as a file, so the cluster stays closed to the internet.
$issuer = (kubectl get --raw /.well-known/openid-configuration | ConvertFrom-Json).issuer
$keys = Join-Path ([IO.Path]::GetTempPath()) "$([guid]::NewGuid()).json"
try {
    kubectl get --raw /openid/v1/jwks | Set-Content $keys
    $exists = gcloud iam workload-identity-pools providers list --project $Project --location global `
        --workload-identity-pool $pool --filter "name=$poolPath/providers/$provider" --format 'value(name)'
    $verb = if ($exists) { 'update-oidc' } else { 'create-oidc' }
    gcloud iam workload-identity-pools providers $verb $provider --project $Project --location global `
        --workload-identity-pool $pool --issuer-uri $issuer --jwk-json-path $keys `
        --attribute-mapping 'google.subject=assertion.sub' `
        --attribute-condition "assertion.sub=='$subject'"
} finally {
    Remove-Item $keys -ErrorAction SilentlyContinue
}

# Read only: the cluster can fetch values, not change or delete them.
gcloud projects add-iam-policy-binding $Project --member "principal://iam.googleapis.com/$poolPath/subject/$subject" `
    --role roles/secretmanager.secretAccessor --condition None --format none

# Prove it the way the operator does it: a cluster token, traded for a Google one, reads one secret.
# Nothing it reads is shown. A new grant can take a few minutes to work.
$one = gcloud secrets list --project $Project --limit 1 --format 'value(name)'
if ($one) {
    $one = ($one -split '/')[-1]
    foreach ($attempt in 1..20) {
        try {
            $token = Invoke-RestMethod https://sts.googleapis.com/v1/token -Method Post -Body @{
                grant_type           = 'urn:ietf:params:oauth:grant-type:token-exchange'
                audience             = $audience
                scope                = 'https://www.googleapis.com/auth/cloud-platform'
                requested_token_type = 'urn:ietf:params:oauth:token-type:access_token'
                subject_token_type   = 'urn:ietf:params:oauth:token-type:jwt'
                subject_token        = (kubectl -n $namespace create token $serviceAccount --audience $audience)
            }
            $null = Invoke-RestMethod "https://secretmanager.googleapis.com/v1/projects/$Project/secrets/$one/versions/latest:access" `
                -Headers @{ Authorization = "Bearer $($token.access_token)" }
            Write-Host "Federation works: the cluster's token read $one."
            break
        } catch {
            if ($attempt -eq 20) { throw }
            Write-Host 'Not yet; waiting for Google.'
            Start-Sleep 15
        }
    }
}

$store = Join-Path $PSScriptRoot 'store.yaml'
(Get-Content $store -Raw) -replace '(?m)^(\s*projectID: )\S+', "`${1}$Project" `
    -replace '//iam\.googleapis\.com/projects/\d+/locations/global/workloadIdentityPools/[\w-]+/providers/[\w-]+', $audience | Set-Content $store -NoNewline
Write-Host "Done. Commit $store."
