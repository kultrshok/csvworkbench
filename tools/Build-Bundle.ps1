<#
.SYNOPSIS
	Builds dist\CsvWorkbench-<version>-win64.zip: the app plus its own Python and packages.
	Unzip anywhere and double-click CSV Workbench.cmd. No install, no admin rights, no internet.
.DESCRIPTION
	Run on the build computer, which needs uv (for the pinned portable Python) and the wheels folder.
	The portable Python comes from python-build-standalone through uv, which checks its SHA-256.
	Packages install only from wheels\ with the hashes in requirements.txt.
#>
[CmdletBinding()]
param(
	[ValidatePattern('^\d+\.\d+\.\d+$')]
	[string]$PythonVersion = "3.13.18"
)

Set-StrictMode -Version 3
$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $project "dist"
$log = Join-Path $dist "build.log"
New-Item -ItemType Directory -Force $dist | Out-Null

function Invoke-Checked([string]$exe, [string[]]$arguments) {
	& $exe @arguments
	if ($LASTEXITCODE -ne 0) {
		throw "$exe failed (exit code $LASTEXITCODE)."
	}
}

try {
	$version = (Get-Content (Join-Path $project "VERSION") -Raw).Trim()
	$name = "CsvWorkbench-$version-win64"
	$stage = Join-Path $dist $name
	$zip = "$stage.zip"
	foreach ($old in @($stage, $zip)) {
		if (Test-Path $old) {
			# never delete: old builds move aside
			$aside = Join-Path $dist ("_old\" + (Get-Date -Format "yyyyMMdd-HHmmss"))
			New-Item -ItemType Directory -Force $aside | Out-Null
			Move-Item $old $aside
		}
	}
	if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
		throw "uv isn't installed on this build computer. It's only needed to build, never to run."
	}

	Write-Host "Getting portable Python $PythonVersion..."
	$pyHome = Join-Path $dist "_python"
	Invoke-Checked "uv" @("python", "install", $PythonVersion, "--install-dir", $pyHome, "--no-bin")
	$source = Get-ChildItem $pyHome -Directory | Where-Object { $_.Name -like "cpython-$PythonVersion-windows-x86_64*" } | Select-Object -First 1
	if (-not $source) {
		throw "uv didn't leave a Python $PythonVersion folder in $pyHome."
	}

	New-Item -ItemType Directory -Force $stage | Out-Null
	$runtime = Join-Path $stage "runtime"
	Copy-Item $source.FullName $runtime -Recurse
	$python = Join-Path $runtime "python.exe"

	Write-Host "Installing packages from wheels..."
	# -B: .pyc files would carry this computer's folder path into the zip
	Invoke-Checked $python @("-B", "-E", "-s", "-m", "pip", "install", "--disable-pip-version-check", "--no-index", "--find-links", (Join-Path $project "wheels"), "--break-system-packages", "--no-warn-script-location", "--no-compile", "-r", (Join-Path $project "requirements.txt"))

	# pip's command-line launchers hold this computer's folder path and the app never uses them: move them out of the zip
	$launchers = Get-ChildItem (Join-Path $runtime "Scripts") -Filter "*.exe" -ErrorAction SilentlyContinue
	if ($launchers) {
		$aside = Join-Path $dist ("_old\launchers-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
		New-Item -ItemType Directory -Force $aside | Out-Null
		$launchers | Move-Item -Destination $aside
	}

	Write-Host "Copying the app..."
	New-Item -ItemType Directory -Force (Join-Path $stage "tools"), (Join-Path $stage "tests") | Out-Null
	Get-ChildItem (Join-Path $project "tools") -Filter "*.py" | Copy-Item -Destination (Join-Path $stage "tools")
	Get-ChildItem (Join-Path $project "tests") -File | Copy-Item -Destination (Join-Path $stage "tests")
	foreach ($file in @("CSV Workbench.cmd", "README.md", "VERSION", "LICENSE", "THIRD-PARTY-NOTICES.md")) {
		Copy-Item (Join-Path $project $file) $stage
	}

	Write-Host "Checking the bundle..."
	Invoke-Checked $python @("-B", "-E", "-s", "-c", "import tkinter, PIL, reportlab; tkinter.Tcl()")

	Compress-Archive -Path $stage -DestinationPath $zip
	$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
	Set-Content -Path "$zip.sha256" -Value "$hash  $name.zip" -Encoding ascii
	$size = [math]::Round((Get-Item $zip).Length / 1MB, 1)
	Write-Host "Built $zip ($size MB)"
	Write-Host "SHA-256 $hash"
}
catch {
	$message = "$(Get-Date -Format s) $($_.Exception.Message)`r`n$($_.ScriptStackTrace)"
	Add-Content -Path $log -Value $message
	Write-Host "Build failed: $($_.Exception.Message) (details in $log)" -ForegroundColor Yellow
	exit 1
}
