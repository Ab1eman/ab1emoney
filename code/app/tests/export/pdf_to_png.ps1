# First page of a PDF -> PNG, using the built-in Windows renderer (nothing to install).
param([Parameter(Mandatory)][string]$Pdf, [Parameter(Mandatory)][string]$Png, [int]$Width = 1800)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$asTaskResult = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$asTaskAction = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Wait-Result($operation, [type]$type) { $task = $asTaskResult.MakeGenericMethod($type).Invoke($null, @($operation)); $task.Wait(); $task.Result }
function Wait-Action($action) { $task = $asTaskAction.Invoke($null, @($action)); $task.Wait() }
$file = Wait-Result ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Pdf)) ([Windows.Storage.StorageFile])
$doc = Wait-Result ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
$page = $doc.GetPage(0)
$options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
$options.DestinationWidth = $Width
$stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
Wait-Action ($page.RenderToStreamAsync($stream, $options))
$reader = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream.GetInputStreamAt(0))
$target = [System.IO.File]::Create($Png)
$reader.CopyTo($target)
$target.Dispose(); $page.Dispose()
"saved $Png"
