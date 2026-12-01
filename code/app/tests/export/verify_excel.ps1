# Проверка выгрузки настоящим Excel (только чтение, без сохранения).
#   powershell -File verify_excel.ps1 -Book <xlsx> [-Expected <expected.json>] [-Shots <папка>]
param([Parameter(Mandatory)][string]$Book, [string]$Expected, [string]$Shots)
$ErrorActionPreference = 'Stop'
$fail = 0
function Test-Value($what, $got, $want) {
    $ok = [math]::Abs([double]$got - [double]$want) -lt 0.05
    if (-not $ok) { $script:fail++ }
    '{0,-4} {1}: Excel {2:N2} | приложение {3:N2}' -f $(if ($ok) { 'ok' } else { 'FAIL' }), $what, [double]$got, [double]$want
}
$excel = New-Object -ComObject Excel.Application
$excel.Visible = $false
$excel.DisplayAlerts = $false
try {
    $wb = $excel.Workbooks.Open($Book, 0, $true)
    $excel.CalculateFull()
    'Листы: ' + (($wb.Worksheets | ForEach-Object { $_.Name }) -join ' · ')
    $errors = 0
    foreach ($ws in $wb.Worksheets) {
        $used = $ws.UsedRange
        $values = $used.Value2
        $formulas = 0
        for ($r = 1; $r -le $used.Rows.Count; $r++) {
            for ($c = 1; $c -le $used.Columns.Count; $c++) {
                # ошибка Excel приходит через COM как Int32, числа — как Double
                if ($values[$r, $c] -is [int]) {
                    $errors++
                    if ($errors -le 10) { '  ошибка {0}!{1} {2}' -f $ws.Name, $used.Cells.Item($r, $c).Address(0, 0), $used.Cells.Item($r, $c).Formula }
                }
            }
        }
        $tables = ($ws.ListObjects | ForEach-Object { '{0}[{1}]' -f $_.Name, (($_.ListColumns | ForEach-Object { $_.Name }) -join '|') }) -join '; '
        '  {0}: графиков {1}; таблицы: {2}' -f $ws.Name, $ws.ChartObjects().Count, $tables
    }
    if ($errors) { $fail++ }
    "Ошибок в формулах: $errors"

    $debts = $wb.Worksheets.Item('Долги и возвраты')
    $hand = $wb.Worksheets.Item('На руках')
    $sum = $wb.Worksheets.Item('Сводка')
    $totals = $wb.Worksheets.Item('Итоги по категориям')
    if ($Expected) {
        $e = Get-Content -Raw -Encoding UTF8 $Expected | ConvertFrom-Json
        Test-Value 'Должны всего' $debts.Range('L1').Value2 $e.owed_total
        Test-Value 'Самый большой долг (J2)' $debts.Range('K2').Value2 $e.owed_max
        '     J2 = ' + $debts.Range('J2').Text
        foreach ($pair in @(@('C9', $null), @('C14', 'on_hand_a'), @('C17', 'on_hand_b'), @('C18', 'saved'), @('C19', 'spendable'), @('C20', 'spendable_per_day'), @('C21', 'after_regular'))) {
            if ($pair[1]) { Test-Value "На руках $($pair[0])" $hand.Range($pair[0]).Value2 $e.($pair[1]) }
        }
        $col = 3
        while ($totals.Cells.Item(6, $col).Value2 -is [double]) {
            $month = [datetime]::FromOADate($totals.Cells.Item(6, $col).Value2).ToString('yyyy-MM')
            $want = $e.months.$month
            Test-Value "Итоги $month доход" $totals.Cells.Item(7, $col).Value2 $want[0]
            Test-Value "Итоги $month расходы" $totals.Cells.Item(10, $col).Value2 $want[1]
            $col++
        }
        $row = 32
        while ($totals.Cells.Item($row, 2).Text -and $totals.Cells.Item($row, 2).Text -notlike 'Вне *') { $row++ }
        for ($c = 3; $c -lt $col; $c++) { Test-Value "Вне дерева, колонка $c" $totals.Cells.Item($row, $c).Value2 0 }
        foreach ($month in '2026-10', '2026-11') {
            $sum.Range('C3').Value2 = ([datetime]"$month-01").ToOADate()
            $excel.Calculate()
            Test-Value "Сводка $month доход" $sum.Range('B6').Value2 $e.months.$month[0]
            Test-Value "Сводка $month расходы" $sum.Range('E6').Value2 $e.months.$month[1]
            '     дал в долг {0:N0}, вернули {1:N0}, должны {2:N0} ({3} чел.), на руках {4:N0}' -f $sum.Range('B10').Value2, $sum.Range('E10').Value2, $sum.Range('H10').Value2, $sum.Range('I11').Value2, $sum.Range('K10').Value2
        }
    }
    if ($Shots) {
        New-Item -ItemType Directory -Force $Shots | Out-Null
        $sum.Range('C3').Value2 = ([datetime]'2026-11-01').ToOADate()
        $excel.CalculateFull()
        $i = 0
        foreach ($co in $sum.ChartObjects()) { $i++; $null = $co.Chart.Export((Join-Path $Shots "chart_$i.png")) }
        foreach ($item in @(@('Сводка', 'A1:M54', 'svodka'), @('На руках', 'A1:I67', 'na_rukah'), @('Долги и возвраты', 'A1:Q30', 'dolgi'), @('Итоги по категориям', 'A1:L66', 'itogi'))) {
            $ws = $wb.Worksheets.Item($item[0])
            $ws.Activate()
            $range = $ws.Range($item[1])
            for ($try = 1; $try -le 5; $try++) {
                try {
                    $range.CopyPicture(1, 2) | Out-Null
                    $holder = $ws.ChartObjects().Add(0, 0, $range.Width, $range.Height)
                    $holder.Activate()
                    $holder.Chart.Paste()
                    $null = $holder.Chart.Export((Join-Path $Shots "$($item[2]).png"))
                    $holder.Delete()
                    break
                } catch { Start-Sleep -Milliseconds 700; if ($try -eq 5) { "снимок $($item[2]) не вышел: $_" } }
            }
        }
    }
    $wb.Close($false)
}
finally {
    $excel.Quit()
    [Runtime.InteropServices.Marshal]::ReleaseComObject($excel) | Out-Null
}
if ($fail) { "ПРОВАЛОВ: $fail"; exit 1 } else { 'ВСЁ СОШЛОСЬ' }
