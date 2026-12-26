$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$type=[Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
$result=[Windows.Media.SpeechSynthesis.SpeechSynthesisStream,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'} | Select-Object -First 1).MakeGenericMethod($result)
$lines=Get-Content -LiteralPath 'lines.json' -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($v in $type::AllVoices | Where-Object Language -eq 'zh-CN') {
 try {
  $voice=New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
  $voice.Voice=$v
  $voice.Options.SpeakingRate=1.24
  foreach ($line in $lines) {
   $task=$asTask.Invoke($null,@($voice.SynthesizeTextToStreamAsync($line.text)))
   $stream=$task.GetAwaiter().GetResult()
   $reader=[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
   $file=[IO.File]::Create((Join-Path (Get-Location).Path ($line.at.ToString()+'.wav')))
   try {$reader.CopyTo($file)} finally {$file.Dispose();$reader.Dispose();$stream.Dispose()}
  }
  Write-Output $v.DisplayName
  exit 0
 } catch {Write-Output $_.Exception.Message}
}
throw 'Windows zh-CN speech unavailable'
