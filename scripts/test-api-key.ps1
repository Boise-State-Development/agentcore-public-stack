# TEMPORARY testing aid for fix/api-key-owner-suspension (#797).
# Remove before the PR into develop.
#
# test-api-key.ps1: one call to /chat/api-converse with an API key.
$ApiKey  = "paste-your-key-here"
$BaseUrl = "http://localhost:8000"
$Model   = "global.anthropic.claude-sonnet-5"   # any model the key's owner has access to

$body = @{
    model_id   = $Model
    messages   = @(@{ role = "user"; content = "Say hi in five words." })
    max_tokens = 50
} | ConvertTo-Json -Depth 5

try {
    $r = Invoke-WebRequest -Method Post -Uri "$BaseUrl/chat/api-converse" `
        -Headers @{ "X-API-Key" = $ApiKey } -ContentType "application/json" -Body $body
    Write-Host "Status: $($r.StatusCode)" -ForegroundColor Green
    $r.Content
} catch {
    $resp = $_.Exception.Response
    if ($resp) {
        Write-Host "Status: $([int]$resp.StatusCode)" -ForegroundColor Red
        if ($_.ErrorDetails.Message) { $_.ErrorDetails.Message }
    } else {
        Write-Host "Request failed: $($_.Exception.Message)" -ForegroundColor Red
    }
}
