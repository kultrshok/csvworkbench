<#
.SYNOPSIS
	Setup-Python: make sure Python is installed, then install a project's requirements.txt. Optionally open the project afterwards.
	Generic: copy it into any project (usually as tools\Setup-Python.ps1) and call it from the project's launcher .cmd.
	Generic setup script: finds or installs Python, then installs the project's requirements.txt.

.DESCRIPTION
	1. Finds a real Python (py launcher, then python on PATH, then the usual install folders), skipping the
	   Microsoft Store "python" stub. It must be at least -MinVersion.
	2. If there isn't one: installs Python for this user with winget. If winget isn't available, downloads the
	   official installer from python.org, checks its Authenticode signature (Python Software Foundation) and
	   runs it quietly. No admin rights needed.
	3. Looks for -Requirements (default: requirements.txt in -ProjectDir). If found and it changed since the last
	   run (or Python changed), runs: python -m pip install -r <file>. Then runs any follow-up step from a
	   built-in allow-list for the packages it names (e.g. playwright -> download Chromium).
	4. If -Launch is given, opens that file from the project folder (e.g. index.html in the default browser).
	A progress bar shows the whole run (4 stages), with a second bar under it while pip works.

.PARAMETER ProjectDir
	The project folder. Default: the folder above this script if it sits in a "tools" folder, else this script's folder.
.PARAMETER Requirements
	Requirements file name or path inside ProjectDir. Default: requirements.txt. Missing file = nothing to install.
.PARAMETER Launch
	A file inside ProjectDir to open when setup is done (optional).
.PARAMETER MinVersion
	Lowest Python version accepted, as major.minor. Default 3.10.
.PARAMETER PythonVersion
	Version to install when Python is missing (winget installs the latest of this major.minor). Default 3.13.
.PARAMETER FallbackInstallerVersion
	Exact version for the python.org fallback installer, used only when winget isn't available. Default 3.13.1.
.PARAMETER ContinueOnError
	Still launch even if Python or the requirements couldn't be set up (for projects that only need Python for tests).
.PARAMETER Force
	Reinstall the requirements even if nothing changed.

.EXAMPLE
	powershell -NoProfile -ExecutionPolicy Bypass -File tools\Setup-Python.ps1 -Launch index.html -ContinueOnError
#>
[CmdletBinding()]
param(
	[string]$ProjectDir = "",
	[string]$Requirements = "requirements.txt",
	[string]$Launch = "",
	[ValidatePattern('^\d+\.\d+$')]
	[string]$MinVersion = "3.10",
	[ValidatePattern('^\d+\.\d+$')]
	[string]$PythonVersion = "3.13",
	[ValidatePattern('^\d+\.\d+\.\d+$')]
	[string]$FallbackInstallerVersion = "3.13.1",
	[switch]$ContinueOnError,
	[switch]$Force
)

Set-StrictMode -Version 3
$ErrorActionPreference = "Stop"
$scriptVersion = "1.1"

# Follow-up steps some packages need after pip installs them. Allow-list only: nothing is ever read from the
# requirements file and run. Key = package name (lowercase), value = arguments for "python -m".
$postInstall = @{
	"playwright" = @("playwright", "install", "chromium")
}

function Write-Step([string]$text) {
	Write-Host "[setup] $text" -ForegroundColor Cyan
}

function Write-Good([string]$text) {
	Write-Host "[setup] $text" -ForegroundColor Green
}

function Write-Problem([string]$text) {
	Write-Host "[setup] $text" -ForegroundColor Yellow
}

# ------------------------------------------------------------ progress bars
# Bar 1 is the whole run: 1 find Python, 2 requirements, 3 follow-ups, 4 finish. Bar 2 sits under it while pip runs.
$stageCount = 4
$script:pipPercent = 0

function Show-Stage([int]$number, [string]$status) {
	$percent = [int](100 * ($number - 1) / $stageCount)
	Write-Progress -Id 1 -Activity "Setup-Python $scriptVersion" -Status "[$number/$stageCount] $status" -PercentComplete $percent
	Write-Step "[$number/$stageCount] $status"
}

# The pip bar only moves forward, even when pip's messages arrive out of order
function Show-PipProgress([string]$status, [int]$percent) {
	$script:pipPercent = [Math]::Min(100, [Math]::Max($script:pipPercent, $percent))
	Write-Progress -Id 2 -ParentId 1 -Activity "pip" -Status $status -PercentComplete $script:pipPercent
}

function Close-Progress {
	Write-Progress -Id 2 -Activity "pip" -Completed
	Write-Progress -Id 1 -Activity "Setup-Python $scriptVersion" -Completed
}

# ------------------------------------------------------------ paths (resolved and kept inside the project)
function Resolve-ProjectDir {
	if ($ProjectDir) {
		$dir = $ProjectDir
	} elseif ((Split-Path -Leaf $PSScriptRoot) -ieq "tools") {
		$dir = Split-Path -Parent $PSScriptRoot
	} else {
		$dir = $PSScriptRoot
	}
	if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
		throw "Project folder not found: $dir"
	}
	return (Resolve-Path -LiteralPath $dir).ProviderPath.TrimEnd('\')
}

# A file inside the project folder, or $null. Rejects anything that resolves outside it (no ..\ escapes).
function Resolve-InsideProject([string]$root, [string]$name) {
	if (-not $name) {
		return $null
	}
	if ($name.IndexOfAny([System.IO.Path]::GetInvalidPathChars()) -ge 0) {
		throw "Bad file name: $name"
	}
	$candidate = if ([System.IO.Path]::IsPathRooted($name)) { $name } else { Join-Path $root $name }
	if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
		return $null
	}
	$full = (Resolve-Path -LiteralPath $candidate).ProviderPath
	if (-not $full.StartsWith($root + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
		throw "Refusing a file outside the project folder: $full"
	}
	return $full
}

# ------------------------------------------------------------ finding Python
# Runs a candidate and returns @{ Exe; Version } for a real Python, or $null. The Store stub prints nothing
# useful and exits non-zero, so it fails this test.
function Test-Python([string]$exe, [string[]]$prefix) {
	try {
		$pyArgs = @($prefix) + @("-c", "import sys; print('%d.%d.%d' % sys.version_info[:3]); print(sys.executable)")
		$output = & $exe @pyArgs 2>$null
		if ($LASTEXITCODE -ne 0 -or -not $output) {
			return $null
		}
		$lines = @($output)
		if ($lines.Count -lt 2 -or $lines[0] -notmatch '^\d+\.\d+\.\d+$') {
			return $null
		}
		return @{ Exe = $lines[1].Trim(); Version = [version]$lines[0].Trim() }
	} catch {
		return $null
	}
}

function Find-Python {
	$minimum = [version]$MinVersion
	$candidates = New-Object System.Collections.Generic.List[object]
	# the py launcher knows every installed version; ask it for the newest 3.x
	if (Get-Command py -ErrorAction SilentlyContinue) {
		$candidates.Add(@{ Exe = "py"; Prefix = @("-3") })
	}
	$onPath = Get-Command python -ErrorAction SilentlyContinue
	if ($onPath -and $onPath.Source -notmatch '\\WindowsApps\\') {
		$candidates.Add(@{ Exe = $onPath.Source; Prefix = @() })
	}
	# usual install folders, newest first
	$roots = @("$env:LOCALAPPDATA\Programs\Python", "$env:ProgramFiles\Python*", "${env:ProgramFiles(x86)}\Python*")
	foreach ($root in $roots) {
		Get-ChildItem -Path $root -Filter python.exe -Recurse -Depth 1 -ErrorAction SilentlyContinue |
			Sort-Object FullName -Descending |
			ForEach-Object { $candidates.Add(@{ Exe = $_.FullName; Prefix = @() }) }
	}
	foreach ($candidate in $candidates) {
		$found = Test-Python $candidate.Exe $candidate.Prefix
		if ($found -and $found.Version -ge $minimum) {
			return $found
		}
	}
	return $null
}

# After an install, this session's PATH is stale: rebuild it from the registry
function Update-SessionPath {
	$machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
	$user = [Environment]::GetEnvironmentVariable("Path", "User")
	$env:Path = ($machine, $user | Where-Object { $_ }) -join ';'
}

# ------------------------------------------------------------ installing Python
function Install-PythonWithWinget {
	if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
		return $false
	}
	$id = "Python.Python.$PythonVersion"
	Write-Step "Installing Python $PythonVersion for this user with winget ($id)..."
	& winget install --id $id --exact --scope user --silent --accept-package-agreements --accept-source-agreements
	# winget returns non-zero for "already installed"; the Find-Python check afterwards is what counts
	return $true
}

function Install-PythonFromPythonOrg {
	$arch = if ([Environment]::Is64BitOperatingSystem) { "-amd64" } else { "" }
	$file = "python-$FallbackInstallerVersion$arch.exe"
	$url = "https://www.python.org/ftp/python/$FallbackInstallerVersion/$file"
	$target = Join-Path $env:TEMP $file
	Write-Step "winget isn't available. Downloading $url ..."
	[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
	Invoke-WebRequest -Uri $url -OutFile $target -UseBasicParsing
	# only run it if Windows says it's signed by the Python Software Foundation and the signature is valid
	$signature = Get-AuthenticodeSignature -LiteralPath $target
	if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
		throw "The downloaded installer isn't validly signed by the Python Software Foundation ($($signature.Status)). Not running it: $target"
	}
	Write-Step "Signature OK. Installing Python $FallbackInstallerVersion for this user (quiet)..."
	$process = Start-Process -FilePath $target -ArgumentList @("/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_launcher=1", "Include_test=0") -Wait -PassThru
	if ($process.ExitCode -ne 0) {
		throw "The Python installer exited with code $($process.ExitCode)."
	}
}

function Get-Python {
	$python = Find-Python
	if ($python) {
		Write-Good "Python $($python.Version) found: $($python.Exe)"
		return $python
	}
	Write-Problem "No Python $MinVersion or newer found."
	if (-not (Install-PythonWithWinget)) {
		Install-PythonFromPythonOrg
	}
	Update-SessionPath
	$python = Find-Python
	if (-not $python) {
		throw "Python still isn't found after installing. Open a new window and run this again, or install it from https://www.python.org/downloads/ ."
	}
	Write-Good "Python $($python.Version) installed: $($python.Exe)"
	return $python
}

# ------------------------------------------------------------ requirements
# A small stamp per project (outside the project folder) so unchanged requirements aren't reinstalled every launch
function Get-StampPath([string]$root) {
	$folder = Join-Path $env:LOCALAPPDATA "Setup-Python"
	New-Item -ItemType Directory -Force -Path $folder | Out-Null
	$sha = [System.Security.Cryptography.SHA256]::Create()
	$id = -join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.ToLowerInvariant())) | Select-Object -First 8 | ForEach-Object { $_.ToString("x2") })
	return Join-Path $folder "$id.txt"
}

# Package names in a requirements file, lowercased (for the post-install allow-list)
function Get-PackageNames([string]$file) {
	Get-Content -LiteralPath $file | ForEach-Object {
		$line = ($_ -replace '#.*$', '').Trim()
		if ($line -match '^([A-Za-z0-9][A-Za-z0-9._-]*)') {
			$Matches[1].ToLowerInvariant()
		}
	}
}

# Runs pip, shows its output line by line, and moves the pip bar along. pip draws no bar of its own when its
# output is piped, so this one stands in: checking packages counts up to 60% against the packages named in the
# file, downloading 65%, building 70%, installing 80%, done 100%.
function Invoke-PipWithProgress([string]$exe, [string]$file) {
	$expected = [Math]::Max(1, @(Get-PackageNames $file).Count)
	$checked = 0
	$script:pipPercent = 0
	Show-PipProgress "Starting pip ($expected package(s) listed)" 0
	$previous = $ErrorActionPreference
	# pip writes warnings to stderr; under "Stop", Windows PowerShell 5.1 would treat each one as a fatal error
	$ErrorActionPreference = "Continue"
	try {
		& $exe -m pip install --disable-pip-version-check -r $file 2>&1 | ForEach-Object {
			$line = "$_"
			Write-Host $line
			if ($line -match '^\s*(Collecting|Requirement already satisfied:)\s+([A-Za-z0-9][A-Za-z0-9._-]*)') {
				$checked++
				Show-PipProgress "Checking $($Matches[2]) ($checked)" ([int](60 * [Math]::Min($checked, $expected) / $expected))
			} elseif ($line -match '^\s*Downloading\s+(\S+)') {
				Show-PipProgress "Downloading $($Matches[1])" 65
			} elseif ($line -match '^\s*Building wheel') {
				Show-PipProgress "Building" 70
			} elseif ($line -match '^\s*Installing collected packages') {
				Show-PipProgress "Installing" 80
			} elseif ($line -match '^\s*Successfully installed') {
				Show-PipProgress "Installed" 100
			}
		}
		$code = $LASTEXITCODE
	} finally {
		$ErrorActionPreference = $previous
	}
	if ($code -eq 0) {
		Show-PipProgress "Done" 100
	}
	return $code
}

function Install-Requirements($python, [string]$root) {
	Show-Stage 2 "Requirements"
	$file = Resolve-InsideProject $root $Requirements
	if (-not $file) {
		Write-Step "No $Requirements in the project folder: nothing to install."
		return
	}
	$fileHash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
	$stampPath = Get-StampPath $root
	$stamp = "$fileHash|$($python.Exe)|$($python.Version)|$scriptVersion"
	$lastStamp = if (Test-Path -LiteralPath $stampPath) { [string](Get-Content -LiteralPath $stampPath -Raw) } else { "" }
	if (-not $Force -and $lastStamp.Trim() -eq $stamp) {
		Write-Good "Requirements unchanged since the last run: skipping (use -Force to reinstall)."
		return
	}
	Write-Step "Installing requirements from $file ..."
	$pipExit = Invoke-PipWithProgress $python.Exe $file
	if ($pipExit -ne 0) {
		throw "pip couldn't install the requirements (exit code $pipExit)."
	}
	Show-Stage 3 "Follow-up steps"
	foreach ($name in (Get-PackageNames $file)) {
		if ($postInstall.ContainsKey($name)) {
			$stepArgs = $postInstall[$name]
			Write-Step "Follow-up for ${name}: python -m $($stepArgs -join ' ')"
			& $python.Exe -m @stepArgs
			if ($LASTEXITCODE -ne 0) {
				throw "The follow-up step for $name failed (exit code $LASTEXITCODE)."
			}
		}
	}
	Set-Content -LiteralPath $stampPath -Value $stamp -Encoding UTF8
	Write-Good "Requirements installed."
}

# ------------------------------------------------------------ main
$root = Resolve-ProjectDir
Write-Step "Setup-Python $scriptVersion for $root"
$ok = $true
try {
	Show-Stage 1 "Finding Python"
	$python = Get-Python
	Install-Requirements $python $root
} catch {
	$ok = $false
	Write-Problem $_.Exception.Message
}

Show-Stage 4 "Finishing"
if ($Launch) {
	if ($ok -or $ContinueOnError) {
		$target = Resolve-InsideProject $root $Launch
		if ($target) {
			Write-Step "Opening $target"
			Start-Process -FilePath $target
		} else {
			Write-Problem "Can't open ${Launch}: not found in the project folder."
			$ok = $false
		}
	} else {
		Write-Problem "Setup didn't finish, so $Launch wasn't opened."
	}
}

Close-Progress
if (-not $ok) {
	exit 1
}
exit 0
