#requires -Version 7.3
[CmdletBinding(DefaultParameterSetName="Export")]
param(
    [Parameter(Mandatory)][string]$Project,
    [Parameter(Mandatory)][string]$CopyDir,
    [Parameter(Mandatory,ParameterSetName="Write")][string]$Plan,
    [Parameter(Mandatory,ParameterSetName="Write")][switch]$Apply
)
$ErrorActionPreference = "Stop"
$PSNativeCommandArgumentPassing = "Standard"
$root = Split-Path $PSScriptRoot
$exe = (Get-Command lceda-pro -CommandType Application | Select-Object -First 1).Source
if (-not $exe) { throw "未安装 lceda-pro，请使用模式 B" }
$adapter = (Resolve-Path -LiteralPath "$root/src/bomshift/ingest/client.js").Path.Replace('\','/')
$psi = [System.Diagnostics.ProcessStartInfo]::new("$root/.venv/Scripts/python.exe")
$psi.UseShellExecute = $false
$psi.WorkingDirectory = (Get-Location).ProviderPath
$psi.CreateNoWindow = $true
$psi.RedirectStandardInput = $psi.RedirectStandardOutput = $true
$psi.StandardInputEncoding = $psi.StandardOutputEncoding = [System.Text.UTF8Encoding]::new($false)
$operation = if ($Apply) { 'verify-writeback' } else { 'export-project' }
foreach ($arg in @('-X','utf8','-m','bomshift.cli',$operation,'--desktop-pipe','--project',$Project,'--copy-dir',$CopyDir)) {
    $psi.ArgumentList.Add($arg)
}
if ($Apply) {
    foreach ($arg in @('--plan',$Plan,'--apply')) { $psi.ArgumentList.Add($arg) }
}
$child = [System.Diagnostics.Process]::Start($psi)
try {
    while ($null -ne ($line = $child.StandardOutput.ReadLine())) {
        if (-not $line.StartsWith('{"argv":')) { Write-Output $line; continue }
        [string[]]$cliArgs = (ConvertFrom-Json -InputObject $line -AsHashtable).argv
        $valid = switch ($cliArgs[0]) {
            'doctor' { $cliArgs.Count -eq 1 }
            'open' { $cliArgs.Count -eq 5 -and $cliArgs[1] -eq '--path' -and
                $cliArgs[2] -match '/\.bomshift_work/[^/]+/copy/[^/]+\.eprj3$' -and
                $cliArgs[3] -eq '--headless' -and $cliArgs[4] -eq 'true' }
            'invoke' { $cliArgs.Count -eq 9 -and $cliArgs[1] -eq '--session' -and
                $cliArgs[3] -eq '--code-file' -and $cliArgs[4] -eq $adapter -and
                $cliArgs[5] -eq '--args' -and $cliArgs[7] -eq '--timeout' -and $cliArgs[8] -eq '150000' }
            'session' { $cliArgs.Count -eq 6 -and $cliArgs[1] -eq 'close' -and
                $cliArgs[2] -eq '--session' -and $cliArgs[4] -eq '--destroy' -and $cliArgs[5] -eq 'true' }
            default { $false }
        }
        if (-not $valid) { throw "拒绝未授权的客户端操作" }
        $response = & $exe @cliArgs | Out-String
        $packet = ConvertTo-Json -Compress -InputObject @{exit=$LASTEXITCODE; stdout=$response}
        $child.StandardInput.WriteLine($packet)
        $child.StandardInput.Flush()
    }
    $child.WaitForExit()
    exit $child.ExitCode
} finally {
    $child.StandardInput.Close()
    $child.Dispose()
}
