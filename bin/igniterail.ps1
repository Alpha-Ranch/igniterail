$previousPythonPath = $env:PYTHONPATH
$repoRoot = Split-Path -Parent $PSScriptRoot
try {
    $env:PYTHONPATH = if ($previousPythonPath) {
        $repoRoot + [IO.Path]::PathSeparator + $previousPythonPath
    } else {
        $repoRoot
    }
    & py -3.11 -m igniterail @args
    $exitCode = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $previousPythonPath
}
exit $exitCode
