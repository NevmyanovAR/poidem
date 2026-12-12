# Windows operator only. Run after the VPS backup step, from this checkout.
[CmdletBinding()]
param([Parameter(Mandatory=$true)][ValidatePattern('^[a-f0-9]{40}$')][string]$ReleaseSha)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Join-Path $PSScriptRoot '..\..')
$Target = 'deploy@31.76.103.130'
$Key = Join-Path $env:USERPROFILE '.ssh\poidem_deploy'
$Python = (Get-Item -LiteralPath '.\backend\.venv\Scripts\python.exe').FullName
$Age = (Get-Command age.exe -ErrorAction Stop).Source
$TagCommit = git rev-parse --verify 'release-d84-perf-0021-20261212^{commit}'
if ($LASTEXITCODE -ne 0 -or $TagCommit -cne $ReleaseSha) { throw 'Unexpected release SHA' }
$Identity = Read-Host 'Path to your existing offline age identity (file path only)'
if (!(Test-Path -LiteralPath $Identity -PathType Leaf)) { throw 'Offline age identity missing' }
$Root = Join-Path $env:USERPROFILE ('PoidemBackups\before-D84-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $Root -Force | Out-Null
$Sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
icacls.exe $Root /inheritance:r /grant:r "*${Sid}:(OI)(CI)F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Cannot restrict recovery directory' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\download-poidem-backup.ps1 -Server $Target -IdentityFile $Key -RemoteDirectory /srv/poidem -Destination $Root
if ($LASTEXITCODE -ne 0) { throw 'Encrypted backup download failed' }
$Receipts = @(Get-ChildItem -LiteralPath $Root -Filter download-receipt.json -File -Recurse)
if ($Receipts.Count -ne 1) { throw 'Expected one new receipt' }
$Receipt = $Receipts[0].FullName
@'
import json, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, "deploy")
from backup_bundle import sha, unpack
receipt, age, identity = sys.argv[1:]
receipt = Path(receipt)
meta = json.loads(receipt.read_text(encoding="utf-8-sig"))
archive = receipt.parent / meta["name"]
if archive.parent != receipt.parent or archive.stat().st_size != meta["size"] or sha(archive) != meta["sha256"]:
    raise SystemExit("Size or SHA256 mismatch")
with tempfile.TemporaryDirectory(dir=receipt.parent) as temp:
    tar = Path(temp) / "kit.tar"
    subprocess.run([age, "-d", "-i", identity, "-o", str(tar), str(archive)], check=True)
    snapshot = unpack(tar, Path(temp) / "checked")
    if (snapshot / "revision.txt").read_text().strip() != "0021":
        raise SystemExit("Wrong schema")
    if (snapshot / "checkout.txt").read_text().strip() != "bf7bde996833add22ad2d42d885f822024ed77f0":
        raise SystemExit("Wrong checkout")
print("OK: age, SHA256, manifest, recovery files, 0021 and previous checkout")
'@ | & $Python - $Receipt $Age $Identity
if ($LASTEXITCODE -ne 0) { throw 'STOP: backup verification failed' }
scp.exe -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -i $Key $Receipt "${Target}:/srv/poidem/deploy/releases/d84-$ReleaseSha/offhost.json"
if ($LASTEXITCODE -ne 0) { throw 'STOP: receipt transfer failed' }
Write-Output "OK: only the receipt was sent. Keep the encrypted kit in $Root"
