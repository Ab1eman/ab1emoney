# PDF листов выгрузки (посмотреть глазами). Excel открывает книгу только на чтение.
param([Parameter(Mandatory)][string]$Book, [Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $Out | Out-Null
$excel = New-Object -ComObject Excel.Application
$excel.Visible = $false
$excel.DisplayAlerts = $false
try {
    $wb = $excel.Workbooks.Open($Book, 0, $true)
    $excel.CalculateFull()
    foreach ($item in @(@('Сводка', 'A1:M54', 'svodka'), @('На руках', 'A1:I67', 'na_rukah'), @('Долги и возвраты', 'A1:Q48', 'dolgi'), @('Итоги по категориям', '', 'itogi'))) {
        $ws = $wb.Worksheets.Item($item[0])
        if ($item[1]) { $ws.PageSetup.PrintArea = $item[1] }
        if ($item[2] -eq 'svodka') { $ws.PageSetup.Zoom = $false; $ws.PageSetup.FitToPagesWide = 1; $ws.PageSetup.FitToPagesTall = 1 }
        $ws.ExportAsFixedFormat(0, (Join-Path $Out "$($item[2]).pdf"))
    }
    $wb.Close($false)
}
finally {
    $excel.Quit()
    [Runtime.InteropServices.Marshal]::ReleaseComObject($excel) | Out-Null
}
