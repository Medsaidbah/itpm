# Builds the manager pack of an UPDATE (version 1.6.0): the application image and the guides, nothing else.
# The database is NOT made here: for this update it is the live database sent by the deployer, migrated by the
# rehearsal (scripts\rehearse-migrations.ps1), and it travels as a separate file. Give its path with -DataPath to
# check it and add its checksum next to the pack's.
#
# Run from C:\projects\itpm, on the commit tagged v1.6.0, with nothing uncommitted:
#   powershell -ExecutionPolicy Bypass -File delivery\make-manager-pack.ps1 [-DataPath <migrated database .sql>]
# Everything goes to C:\projects\delivery-1.6.0 (outside the project folder).
param([string]$DataPath = "")
$Version = "1.6.0"
$Image = "itpm:$Version"
$Out = "C:\projects\delivery-$Version"
Set-Location C:\projects\itpm
$script:ok = $true
function Check($name, [bool]$pass, $detail = "") {
    if ($pass) { Write-Host ("[ OK ] " + $name + " " + $detail) -ForegroundColor Green }
    else { Write-Host ("[FAIL] " + $name + " " + $detail) -ForegroundColor Red; $script:ok = $false }
}

# 1. The code: the tagged commit and nothing uncommitted, so the image is exactly what was tested and rehearsed
$dirty = git status --porcelain --untracked-files=no
Check "nothing uncommitted" (-not $dirty)
$head = git rev-parse HEAD
$tagged = git rev-parse --verify --quiet "v$Version^{commit}"
Check "HEAD is the commit tagged v$Version" ($tagged -and ($head -eq $tagged)) $head.Substring(0, 7)
Check "docker-compose.yml uses $Image" ((Get-Content docker-compose.yml -Raw) -match [regex]::Escape("image: $Image"))
if (-not $script:ok) { Write-Host "Stopped: fix the above first." -ForegroundColor Red; exit 1 }

# 2. The image, built from that commit, and what must (and must not) be in it
docker build -t $Image . | Out-Null
Check "image $Image built" ($LASTEXITCODE -eq 0)
$theme = (docker run --rm --entrypoint cat $Image /app/static/css/theme.css) -join "`n"
Check "image has the national graphic charter's look" ($theme -match "rim-band")
$migrations = (docker run --rm --entrypoint ls $Image /app/projects/migrations /app/accounts/migrations) -join " "
Check "image has the 1.6 migrations (projects/0015, accounts/0010)" (($migrations -match "0015_tickets") -and ($migrations -match "0010_feedback_reply"))
$extra = docker run --rm --entrypoint sh $Image -c "ls -d /app/professionel-design /app/.vscode /app/.env /app/docker.env 2>/dev/null"
Check "image has no settings file and no design sources" (-not $extra) ($extra -join " ")
docker compose --env-file docker.env.example config -q 2>$null
Check "docker-compose.yml is valid" ($LASTEXITCODE -eq 0)

# 3. The pack: the image file and the guides (no settings file, no database)
New-Item -ItemType Directory -Force $Out | Out-Null
$tar = "$Out\mchariee-$Version.tar"
docker save $Image -o $tar
Check "image saved to tar" ((Test-Path $tar) -and ((Get-Item $tar).Length -gt 50000000))
$pack = "$Out\mchariee-$Version-pack.zip"
Compress-Archive -Force -DestinationPath $pack -Path $tar, docker-compose.yml, docker.env.example, DEPLOY-DOCKER.md, EMAIL-M365-SETUP.md, delivery\MANAGER-README.txt, docs\CHANGELOG.md
Remove-Item $tar  # it is inside the zip
Add-Type -AssemblyName System.IO.Compression.FileSystem
$z = [IO.Compression.ZipFile]::OpenRead($pack)
$names = $z.Entries | ForEach-Object { $_.Name }
$z.Dispose()
Write-Host ("Pack contains: " + ($names -join ", "))
Check "pack contains no settings file and no database" (-not ($names | Where-Object { $_ -in @("docker.env", ".env") -or $_ -like "*.sql" }))
Check "pack has all 7 files" ($names.Count -eq 7)

# 4. The migrated database: checked, never copied into the pack (it holds real data and travels on its own)
$sums = @($pack)
if ($DataPath) {
    Check "migrated database file found" (Test-Path $DataPath) $DataPath
    if (Test-Path $DataPath) {
        Check "it is a database dump with the accounts" ([bool](Select-String -Path $DataPath -Pattern "COPY public.accounts_user" -SimpleMatch -List))
        Check "it has the 1.6 migrations recorded (projects 0015_tickets)" ([bool](Select-String -Path $DataPath -Pattern "0015_tickets" -SimpleMatch -List))
        $sums += $DataPath
    }
}

# 5. Checksums, in the format "sha256sum -c" reads on Linux
$lines = foreach ($file in $sums) { "{0}  {1}" -f (Get-FileHash $file -Algorithm SHA256).Hash.ToLower(), (Split-Path $file -Leaf) }
Set-Content -Path "$Out\SHA256SUMS.txt" -Value $lines -Encoding ascii
$lines | ForEach-Object { Write-Host $_ }
Write-Host ("Folder: " + $Out)
if ($script:ok) { Write-Host "ALL CHECKS PASSED" -ForegroundColor Green } else { Write-Host "SOME CHECKS FAILED - do not send yet" -ForegroundColor Red }
