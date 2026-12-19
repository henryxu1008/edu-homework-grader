# A single Responses request. Only the protected Windows token reaches the HTTP client.
#Requires -Version 7.0
param([switch]$ReadingReview)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$inputBody = [Console]::In.ReadToEnd()
$payload = ConvertFrom-Json -InputObject $inputBody -Depth 80
$allowedModels = @('gpt-5.4-mini-2026-03-17', 'gpt-6.2-sol', 'gpt-6.1-terra', 'gpt-5.5-2026-04-23')
if ($payload.model -cnotin $allowedModels -or $payload.store -isnot [bool] -or $payload.store -or $payload.tools) {
    throw 'Unexpected acceptance request.'
}
if ($ReadingReview) {
    if ($payload.model -cne 'gpt-5.4-mini-2026-03-17' -or
        $payload.text.format.name -cne 'reading_review' -or
        $payload.text.format.strict -ne $true -or
        $payload.metadata -or $payload.previous_response_id -or
        $payload.input -isnot [string] -or $payload.input.Length -gt 16000) {
        throw 'Unexpected reading acceptance request.'
    }
} elseif ($payload.text.format.name -ne 'generated_question_candidates') {
    throw 'Unexpected acceptance request.'
}
$target = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'edu-homework-grader\openai-acceptance.dpapi'
$token = ConvertTo-SecureString -String ([System.IO.File]::ReadAllText($target))
try {
    $response = Invoke-WebRequest -Uri 'https://api.openai.com/v1/responses' -Method Post -MaximumRedirection 0 -Authentication Bearer -Token $token -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($inputBody)) -SkipHttpErrorCheck -TimeoutSec 90
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    [Console]::WriteLine([int]$response.StatusCode)
    [Console]::Write($response.Content)
} finally {
    $token.Dispose()
}
