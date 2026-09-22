[CmdletBinding()]
param(
    [switch]$ForceRebuild
)

$ErrorActionPreference = "Stop"

function Assert-ChildPath {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Parent,
        [Parameter(Mandatory = $true)][string]$Name
    )

    $normalizedPath = [System.IO.Path]::GetFullPath($Path)
    $normalizedParent = [System.IO.Path]::GetFullPath($Parent).TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar
    if (-not $normalizedPath.StartsWith($normalizedParent, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "$Name must remain inside $normalizedParent"
    }
    return $normalizedPath
}

if (-not $ForceRebuild) {
    throw "This destructive rebuild deletes only derived OpenFDA outputs. Re-run with -ForceRebuild after confirming data/openfda-cleaned and data/openfda-reports may be replaced."
}

$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$sourceDirectory = Assert-ChildPath -Path (Join-Path $projectRoot "source\_registry\OpenFDA") -Parent (Join-Path $projectRoot "source\_registry") -Name "OpenFDA source directory"
$dataDirectory = Assert-ChildPath -Path (Join-Path $projectRoot "data") -Parent $projectRoot -Name "Data directory"
$cleanedDirectory = Assert-ChildPath -Path (Join-Path $dataDirectory "openfda-cleaned") -Parent $dataDirectory -Name "Cleaned output directory"
$reportDirectory = Assert-ChildPath -Path (Join-Path $dataDirectory "openfda-reports") -Parent $dataDirectory -Name "Report output directory"

$jobs = foreach ($number in 1..14) {
    $fileStem = "drug-label-{0:D4}-of-0014" -f $number
    [pscustomobject]@{
        Number = $number
        Input = Join-Path $sourceDirectory "$fileStem.json.zip"
        Output = Join-Path $cleanedDirectory "$fileStem.ndjson"
        Report = Join-Path $reportDirectory "$fileStem.json"
    }
}

$missingInputs = @($jobs | Where-Object { -not (Test-Path -LiteralPath $_.Input -PathType Leaf) })
if ($missingInputs.Count -gt 0) {
    $missingList = ($missingInputs.Input -join [Environment]::NewLine)
    throw "Rebuild aborted before deleting outputs because these source ZIP files are missing:`n$missingList"
}

Write-Host "Validated 14 OpenFDA ZIP inputs. Rebuilding derived outputs only."
foreach ($directory in @($cleanedDirectory, $reportDirectory)) {
    if (Test-Path -LiteralPath $directory) {
        Write-Host "Removing $directory"
        Remove-Item -LiteralPath $directory -Recurse -Force
    }
    New-Item -ItemType Directory -LiteralPath $directory -Force | Out-Null
}

Push-Location -LiteralPath $projectRoot
try {
    foreach ($job in $jobs) {
        $percent = [int](($job.Number / $jobs.Count) * 100)
        Write-Progress -Activity "Cleaning OpenFDA drug labels" -Status "$($job.Number)/$($jobs.Count): $(Split-Path -Leaf $job.Input)" -PercentComplete $percent
        Write-Host "[$($job.Number)/$($jobs.Count)] Cleaning $(Split-Path -Leaf $job.Input)"
        & uv run --project apps/api python -m app.ingestion.openfda_clean_cli `
            --input $job.Input `
            --output $job.Output `
            --report $job.Report
        if ($LASTEXITCODE -ne 0) {
            throw "Cleaner failed for $(Split-Path -Leaf $job.Input) with exit code $LASTEXITCODE. Existing completed outputs were preserved."
        }
    }
}
finally {
    Write-Progress -Activity "Cleaning OpenFDA drug labels" -Completed
    Pop-Location
}

Write-Host "Completed 14/14 OpenFDA files."
