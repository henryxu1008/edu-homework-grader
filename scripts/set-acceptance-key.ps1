# Run interactively on Windows. No plaintext key in command history or project files.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') {
    throw 'This helper requires Windows Data Protection.'
}

$directory = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'edu-homework-grader'
$target = Join-Path $directory 'openai-acceptance.dpapi'
[void][System.IO.Directory]::CreateDirectory($directory)
if ((Get-Item -LiteralPath $directory -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    throw 'The acceptance directory cannot be a link.'
}
if (Test-Path -LiteralPath $target) {
    throw 'A local acceptance key is already configured. No changes made.'
}

$key = Read-Host 'Paste the OpenAI API key for acceptance and press Enter (hidden)' -AsSecureString
try {
    if ($null -eq $key -or $key.Length -lt 20) {
        throw 'Missing or incomplete input. No key saved.'
    }
    $encrypted = ConvertFrom-SecureString -SecureString $key
    $bytes = [System.Text.Encoding]::ASCII.GetBytes($encrypted)
    $file = [System.IO.File]::Open($target, 'CreateNew', 'Write', 'None')
    try {
        $file.Write($bytes, 0, $bytes.Length)
    } finally {
        $file.Dispose()
    }
    Write-Output 'Acceptance key saved.'
} finally {
    if ($null -ne $key) { $key.Dispose() }
}
