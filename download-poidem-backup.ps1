[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string]$IdentityFile,
    [ValidateRange(1,65535)][int]$Port = 22,
    [string]$RemoteDirectory = '/srv/poidem',
    [string]$Destination = (Join-Path $env:USERPROFILE 'PoidemBackups'),
    [string]$KnownHostsFile,
    [switch]$CreateNew
)

$ErrorActionPreference = 'Stop'
$part = $null
try {
    if ($Server -notmatch '^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9.-]*$') {
        throw 'Укажите SSH alias или user@host без дополнительных команд.'
    }
    if ($RemoteDirectory -notmatch '^/[A-Za-z0-9_/-]+$' -or $RemoteDirectory -eq '/') {
        throw 'Некорректный путь проекта на VPS.'
    }
    if (-not (Test-Path -LiteralPath $IdentityFile -PathType Leaf)) {
        throw 'SSH-ключ не найден. Ключ дешифрования age здесь не используется.'
    }
    $identity = (Resolve-Path -LiteralPath $IdentityFile).Path
    $ssh = (Get-Command ssh.exe -ErrorAction Stop).Source
    $scp = (Get-Command scp.exe -ErrorAction Stop).Source
    $options = @('-i', $identity, '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
        '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=15',
        '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3', '-o', "Port=$Port")
    if ($KnownHostsFile) {
        if (-not (Test-Path -LiteralPath $KnownHostsFile -PathType Leaf)) { throw 'Файл проверенных SSH host keys не найден.' }
        $options += @('-o', "UserKnownHostsFile=$((Resolve-Path -LiteralPath $KnownHostsFile).Path)")
    }
    $command = "cd -- '$RemoteDirectory' && python3 deploy/backup_download.py describe"
    if ($CreateNew) { $command += ' --create' }
    $response = & $ssh @options $Server $command 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'SSH или подготовка копии завершились ошибкой. Проверьте host key, SSH-доступ, место и журнал на VPS.' }
    $row = ($response -join "`n") | ConvertFrom-Json
    if ($row.name -notmatch '^poidem-[0-9]{8}T[0-9]{6}Z-([a-f0-9]{32})\.tar\.age$') { throw 'Сервер вернул неверное имя архива.' }
    $suffix = $Matches[1].Substring(0,8)
    if ($row.format -ne 'poidem-full-v1' -or $row.sha256 -notmatch '^[a-f0-9]{64}$' -or [long]$row.size -le 0) {
        throw 'Сервер вернул неполные сведения о резервной копии.'
    }
    $date = [DateTimeOffset]::Parse($row.created_at, [Globalization.CultureInfo]::InvariantCulture)
    $root = [IO.Path]::GetFullPath($Destination)
    New-Item -ItemType Directory -Force -Path $root | Out-Null
    if ((Get-Item -LiteralPath $root).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Папка копий не должна быть ссылкой.' }
    $directory = Join-Path $root ($date.UtcDateTime.ToString('yyyy-MM-dd_HH-mm-ssZ') + '_' + $suffix)
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
    if ((Get-Item -LiteralPath $directory).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Папка даты не должна быть ссылкой.' }
    $target = Join-Path $directory $row.name
    if (Test-Path -LiteralPath $target) {
        $item = Get-Item -LiteralPath $target
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Архив не должен быть ссылкой.' }
        if ($item.Length -eq [long]$row.size -and (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant() -eq $row.sha256) {
            Write-Output 'Копия уже скачана. Размер и SHA256 подтверждены; файл сохранён без изменений.'
            return
        }
        throw 'На этом месте уже есть другой или повреждённый файл. Он не перезаписан.'
    }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($root))
    if ($drive.AvailableFreeSpace -lt ([long]$row.size + 64MB)) { throw 'Недостаточно места на ноутбуке. Предыдущие копии сохранены.' }
    $part = Join-Path $directory ($row.name + '.' + [Guid]::NewGuid().ToString('N') + '.partial')
    & $scp @options -q "${Server}:$RemoteDirectory/backups/$($row.name)" $part 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Передача прервана. Готовая копия не создана; запустите скрипт повторно.' }
    if ((Get-Item -LiteralPath $part).Length -ne [long]$row.size -or (Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash.ToLowerInvariant() -ne $row.sha256) {
        throw 'Размер или SHA256 не совпали. Файл не считается резервной копией.'
    }
    [IO.File]::Move($part, $target)
    $part = $null
    $row | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $directory 'download-receipt.json') -Encoding UTF8
    Write-Output "Копия скачана и проверена: $target"
    Write-Output 'Это зашифрованный комплект. Перед восстановлением обязательна сверка актуального независимого журнала удалений.'
} catch {
    # Native SSH/SCP output is intentionally not echoed; it can contain server details.
    Write-Error -Message $_.Exception.Message -ErrorAction Continue
    exit 1
} finally {
    if ($part -and (Test-Path -LiteralPath $part -PathType Leaf)) {
        Remove-Item -LiteralPath $part -Force
    }
}
