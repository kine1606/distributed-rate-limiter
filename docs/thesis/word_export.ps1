# Opens the docx in Word (hidden), keeps tables readable over page breaks, fills every field, saves it and exports
# the PDF; prints the page and word counts. Called by build.sh on Windows/WSL when Word is installed.
param([string]$Docx, [string]$Pdf)
$w = New-Object -ComObject Word.Application
$w.Visible = $false
$w.DisplayAlerts = 0
try {
  $d = $w.Documents.Open($Docx, $false, $false)
  foreach ($t in $d.Tables) {  # no row is split; a short table stays whole, a long one keeps its first and last rows together
    $t.Rows.AllowBreakAcrossPages = 0
    $n = $t.Rows.Count
    foreach ($r in 1..($n - 1)) { if ($n -le 9 -or $r -le 3 -or $r -ge $n - 2) { $t.Rows.Item($r).Range.ParagraphFormat.KeepWithNext = -1 } }
  }
  foreach ($i in 1, 2) { $null = $d.Fields.Update(); $d.Repaginate() }  # the second pass has the final page numbers
  "pages: " + $d.ComputeStatistics(2) + ", words: " + $d.ComputeStatistics(0)
  $d.Save()
  $d.SaveAs2($Pdf, 17)
  $d.Close($false)
} finally { $w.Quit() }
