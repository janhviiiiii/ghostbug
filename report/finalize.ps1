# Build the report and fill in its table of contents and lists of figures/tables with Microsoft Word.
# Close your own Word documents first: Word may open them in this hidden instance.
# For a PDF, open the report in Word and use File > Save As > PDF.
#   powershell -ExecutionPolicy Bypass -File report\finalize.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$docx = Join-Path $PSScriptRoot "GhostBug_Report.docx"

# --for-word: no "update fields?" prompt on open (it would block a hidden Word)
& (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $PSScriptRoot "build_report.py") --for-word
if ($LASTEXITCODE -ne 0) { throw "build_report.py failed" }

$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    "opening"
    $doc = $word.Documents.Open($docx, $false, $false, $false)
    "updating contents"
    foreach ($toc in $doc.TablesOfContents) { $toc.Update() }
    $doc.Repaginate()
    foreach ($toc in $doc.TablesOfContents) { $toc.UpdatePageNumbers() }
    "pages: " + $doc.ComputeStatistics(2)
    $doc.Save()
    $doc.Close()
}
finally {
    $word.Quit()
}
"updated $docx"
