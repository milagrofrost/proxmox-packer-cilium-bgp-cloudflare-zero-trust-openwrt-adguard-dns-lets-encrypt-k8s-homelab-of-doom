# Copies a Secret from the cluster into Google Secret Manager without showing its values.
# All its keys go into one JSON object, so it counts as one secret.
#   ./argocd/external-secrets/copy-to-google.ps1 -Namespace gatus -Name telegram -As telegram
# -As is the name in Secret Manager; without it, <namespace>-<name>. -Key copies only those keys.
param(
    [Parameter(Mandatory)][string]$Namespace,
    [Parameter(Mandatory)][string]$Name,
    [string]$As = "$Namespace-$Name",
    [string[]]$Key
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$project = (Select-String -Path (Join-Path $PSScriptRoot 'store.yaml') -Pattern 'projectID:\s*(\S+)').Matches[0].Groups[1].Value

if (gcloud secrets list --project $project --format 'value(name)' | Where-Object { ($_ -split '/')[-1] -eq $As }) {
    throw "$As is already in Secret Manager; nothing changed."
}

$data = (kubectl -n $Namespace get secret $Name -o json | ConvertFrom-Json).data
$utf8 = [Text.UTF8Encoding]::new($false, $true)  # fails on a binary value instead of mangling it
$missing = $Key | Where-Object { $_ -notin $data.PSObject.Properties.Name }
if ($missing) { throw "No such key in ${Namespace}/${Name}: $missing" }
$values = [ordered]@{}
foreach ($entry in $data.PSObject.Properties | Where-Object { -not $Key -or $_.Name -in $Key }) {
    $values[$entry.Name] = $utf8.GetString([Convert]::FromBase64String($entry.Value))
}

$file = Join-Path ([IO.Path]::GetTempPath()) "$([guid]::NewGuid()).json"
try {
    $values | ConvertTo-Json -Compress | Set-Content $file -NoNewline
    gcloud secrets create $As --project $project --replication-policy automatic --data-file $file
} finally {
    Remove-Item $file -ErrorAction SilentlyContinue
}
