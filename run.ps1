# BT_Runner / BTR  (this script is the CLI runner; GUI is BT_App.py)
# v1.07 (BTR v2.18): no more xlsx. Deals CSV (deals\) + evidence.json / run_info.md instead.
# v1.05: optional -Jobs <csv> / -OutDir <folder> (none = jobs.csv, Reports\QA, Reports\deals)
#        -Yes (used by run.bat to skip its confirmation; no effect here)
#        set column with a folder (packs/<pack>/<label>.set): copied to the tester folder by file name only
# v1.04: jobs.csv optional columns currency / leverage (blank = config.ini [tester])
# jobs.csv wo ue kara renzoku kick. HTML -> Reports\QA  deals CSV -> Reports\deals
# v1.06: only block if the configured terminal64.exe (same path) is already running
#        (other terminals, e.g. IC vs 3T, may stay open). If the path cannot be read,
#        fall back to blocking when any terminal64 is running (safe).
# run.ps1 -ConvertOnly : HTML already saved -> deals CSV only

# note: PowerShell variable names ignore case, so -Jobs is stored in $JobsCsv ($jobs holds the rows)
param([switch]$ConvertOnly, [switch]$Yes, [Alias("Jobs")][string]$JobsCsv = "", [string]$OutDir = "")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Read-Ini {
    param([string]$Path)
    $map = @{}
    $sec = ""
    Get-Content -LiteralPath $Path -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -eq "" -or $line.StartsWith(";") -or $line.StartsWith("#")) { return }
        if ($line -match '^\[(.+)\]$') { $sec = $Matches[1]; return }
        $kv = $line.Split("=", 2)
        if ($kv.Count -eq 2) {
            $k = $sec + "." + $kv[0].Trim()
            $map[$k] = $kv[1].Trim()
        }
    }
    return $map
}

function Get-Val {
    param($Map, [string]$Key, [string]$Fallback)
    if ($Map.ContainsKey($Key) -and $Map[$Key] -ne "") { return [string]$Map[$Key] }
    return $Fallback
}

$cfgPath = Join-Path $Root "config.ini"
if (-not (Test-Path -LiteralPath $cfgPath)) { throw "config.ini not found" }
$cfg = Read-Ini -Path $cfgPath

$terminal = Get-Val $cfg "paths.TerminalExe" ""
if (-not (Test-Path -LiteralPath $terminal)) {
    throw ("terminal64.exe not found: " + $terminal)
}
$portable = (Get-Val $cfg "paths.Portable" "0") -eq "1"
$dataFolder = Get-Val $cfg "paths.DataFolder" ""
$expertsRel = Get-Val $cfg "paths.ExpertsRel" ""
$currency = Get-Val $cfg "tester.Currency" "USD"
$leverage = Get-Val $cfg "tester.Leverage" "100"
$depositDef = Get-Val $cfg "tester.Deposit" "2000"
$modelDef = Get-Val $cfg "tester.Model" "1"
$execMode = Get-Val $cfg "tester.ExecutionMode" "0"
$pythonExe = Get-Val $cfg "tools.PythonExe" ""
if ($pythonExe -eq "") { $pythonExe = Get-Val $cfg "convert.PythonExe" "" }  # old config key

$qaDir = Join-Path $Root "Reports\QA"
$dealsDir = Join-Path $Root "Reports\deals"
$evidenceDir = Join-Path $Root "Reports"
$iniCopyDir = Join-Path $Root "Reports\ini"
if ($OutDir -ne "") {
    if (-not [System.IO.Path]::IsPathRooted($OutDir)) { $OutDir = Join-Path $Root $OutDir }
    $qaDir = Join-Path $OutDir "QA"
    $dealsDir = Join-Path $OutDir "deals"
    $evidenceDir = $OutDir
    $iniCopyDir = Join-Path $OutDir "ini"
}
$iniDir = Join-Path $Root "ini"
$setsDir = Join-Path $Root "sets"
New-Item -ItemType Directory -Force -Path $qaDir, $dealsDir, $iniDir, $iniCopyDir | Out-Null

function Find-DataFolder {
    param([string]$Exe, [string]$Hint)
    if ($Hint -ne "" -and (Test-Path -LiteralPath $Hint)) { return $Hint }
    $exeDir = Split-Path $Exe
    if (Test-Path -LiteralPath (Join-Path $exeDir "MQL5")) { return $exeDir }
    $origin = Join-Path $exeDir "origin.txt"
    if (Test-Path -LiteralPath $origin) {
        $hash = (Get-Content -LiteralPath $origin -TotalCount 1).Trim()
        $cand = Join-Path $env:APPDATA ("MetaQuotes\Terminal\" + $hash)
        if (Test-Path -LiteralPath $cand) { return $cand }
    }
    return $null
}

$dataFolder = Find-DataFolder -Exe $terminal -Hint $dataFolder
if (-not $dataFolder) { throw "DataFolder unknown. Set paths.DataFolder in config.ini" }
Write-Host ("DATA  " + $dataFolder)

$testerProfiles = Join-Path $dataFolder "MQL5\Profiles\Tester"
New-Item -ItemType Directory -Force -Path $testerProfiles | Out-Null

$termDir = Split-Path $terminal
$termReportDir = Join-Path $termDir "Reports\QA"
New-Item -ItemType Directory -Force -Path $termReportDir | Out-Null
if ($dataFolder -ne $termDir) {
    New-Item -ItemType Directory -Force -Path (Join-Path $dataFolder "Reports\QA") | Out-Null
}

function Find-Python {
    param([string]$Explicit)
    if ($Explicit -ne "" -and (Test-Path -LiteralPath $Explicit)) { return $Explicit }
    foreach ($c in @("py", "python", "python3")) {
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return $null
}
$py = Find-Python -Explicit $pythonExe
$reportTool = Join-Path $Root "tools\mt5_report.py"

function Write-DealsCsv {
    param([string]$Htm, [string]$Csv)
    if ($py -and (Test-Path -LiteralPath $reportTool)) {
        & $py $reportTool deals $Htm $Csv | Out-Null
        if (($LASTEXITCODE -eq 0) -and (Test-Path -LiteralPath $Csv)) { return $true }
    }
    return $false
}

function Get-FileEvidence {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $f = Get-Item -LiteralPath $Path
    return [ordered]@{
        name = $f.Name
        size = $f.Length
        mtime = $f.LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss")
        sha256 = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    }
}

$evidenceJobs = @()
function Save-Evidence {
    param([string]$Status)
    $doc = [ordered]@{
        version = 1
        meta = [ordered]@{
            btr_version = "v2.18 (run.ps1)"; status = $Status
            pc = $env:COMPUTERNAME; terminal_folder = (Split-Path -Leaf (Split-Path $terminal))
            portable = $portable; qa_dir = $qaDir; deals_dir = $dealsDir
        }
        jobs = $evidenceJobs
    }
    $jsonPath = Join-Path $evidenceDir "evidence.json"
    $doc | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $jsonPath -Encoding UTF8
    $lines = @("# BT run evidence (run.ps1)", "",
               ("- BTR: v2.18 (run.ps1) / status: " + $Status),
               ("- PC: " + $env:COMPUTERNAME + " / terminal folder: " + (Split-Path -Leaf (Split-Path $terminal))), "")
    foreach ($r in $evidenceJobs) {
        $lines += ("## " + $r.label + " (" + $r.state + ")")
        $lines += ("- " + $r.job.expert + " / " + $r.job.symbol + " " + $r.job.tf + " " + $r.job.from + " - " + $r.job.to)
        foreach ($k in @("ex5", "set", "ini", "htm")) {
            $e = $r.evidence[$k]
            if ($e) { $lines += ("- " + $k + ": " + $e.name + " (" + $e.size + " bytes, " + $e.mtime + ", sha256=" + $e.sha256 + ")") }
        }
        if ($r.deals_csv) { $lines += ("- deals_csv: " + $r.deals_csv) }
        if ($r.message) { $lines += ("- message: " + $r.message) }
        $lines += ""
    }
    $lines | Set-Content -LiteralPath (Join-Path $evidenceDir "run_info.md") -Encoding UTF8
}

$jobsPath = Join-Path $Root "jobs.csv"
if ($JobsCsv -ne "") {
    if ([System.IO.Path]::IsPathRooted($JobsCsv)) { $jobsPath = $JobsCsv } else { $jobsPath = Join-Path $Root $JobsCsv }
}
if (-not (Test-Path -LiteralPath $jobsPath)) { throw ("jobs csv not found: " + $jobsPath + "  (start BT_Runner once, or add jobs in the window)") }
$jobs = Import-Csv -LiteralPath $jobsPath
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$logPath = Join-Path $Root ("Reports\run_" + $stamp + ".log")

function Write-Log {
    param([string]$Msg)
    $line = (Get-Date -Format "HH:mm:ss") + "  " + $Msg
    Write-Host $line
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8
}

Write-Log "BT_Runner start"
Write-Log ("terminal=" + $terminal + " portable=" + $portable)
Write-Log ("python=" + $(if ($py) { $py } else { "none" }))

function Copy-ReportWithImages {
    param(
        [string]$FoundHtm,
        [string]$QaDir,
        [string]$Label,
        [datetime]$Since
    )
    $srcDir = Split-Path -LiteralPath $FoundHtm
    $srcStem = [IO.Path]::GetFileNameWithoutExtension($FoundHtm)
    $dstHtm = Join-Path $QaDir ($Label + ".htm")
    Copy-Item -LiteralPath $FoundHtm -Destination $dstHtm -Force

    if ($srcStem -ne $Label) {
        $bytes = [IO.File]::ReadAllBytes($dstHtm)
        $enc = $null
        $bom = [byte[]]@()
        $bodyOff = 0
        if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFF -and $bytes[1] -eq 0xFE) {
            $enc = New-Object System.Text.UnicodeEncoding $false, $false
            $bom = [byte[]](0xFF, 0xFE)
            $bodyOff = 2
        } elseif ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFE -and $bytes[1] -eq 0xFF) {
            $enc = New-Object System.Text.UnicodeEncoding $true, $false
            $bom = [byte[]](0xFE, 0xFF)
            $bodyOff = 2
        } elseif ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
            $enc = New-Object System.Text.UTF8Encoding $false
            $bom = [byte[]](0xEF, 0xBB, 0xBF)
            $bodyOff = 3
        } else {
            $enc = New-Object System.Text.UTF8Encoding $false
        }
        $textHtm = $enc.GetString($bytes, $bodyOff, $bytes.Length - $bodyOff)
        $pattern = 'src\s*=\s*(["'']?)(' + [regex]::Escape($srcStem) + '(?:-[\w.-]+)?\.png)(\1)'
        $evaluator = {
            param($m)
            $name = $m.Groups[2].Value
            $newName = $Label + $name.Substring($srcStem.Length)
            return ('src=' + $m.Groups[1].Value + $newName + $m.Groups[3].Value)
        }
        $replaced = [regex]::Replace($textHtm, $pattern, $evaluator, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
        if ($replaced -ne $textHtm) {
            $outBody = $enc.GetBytes($replaced)
            $all = New-Object byte[] ($bom.Length + $outBody.Length)
            if ($bom.Length -gt 0) { [Array]::Copy($bom, 0, $all, 0, $bom.Length) }
            [Array]::Copy($outBody, 0, $all, $bom.Length, $outBody.Length)
            [IO.File]::WriteAllBytes($dstHtm, $all)
        }
    }

    $sinceThresh = $Since.AddSeconds(-1)
    $copied = @{}
    Get-ChildItem -LiteralPath $srcDir -File -Filter ($srcStem + "*.png") -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -eq ($srcStem + ".png") -or $_.Name.StartsWith($srcStem + "-") } |
        ForEach-Object {
            if ($_.LastWriteTime -lt $sinceThresh) {
                Write-Log ("WARN  " + $Label + "  stale image skipped  " + $_.Name)
                return
            }
            $destName = $Label + $_.Name.Substring($srcStem.Length)
            try {
                Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $QaDir $destName) -Force
                Write-Log ("PNG   " + (Join-Path $QaDir $destName))
                $copied[$destName] = $true
            } catch {
                Write-Log ("WARN  " + $Label + "  image copy failed  " + $_.Name)
            }
        }
    foreach ($suf in @(".png", "-hst.png")) {
        if (-not $copied.ContainsKey($Label + $suf)) {
            Write-Log ("WARN  " + $Label + "  missing image  " + $Label + $suf)
        }
    }
    return $dstHtm
}

if ($ConvertOnly) {
    $htmls = @()
    if (Test-Path -LiteralPath $qaDir) {
        $htmls = Get-ChildItem -LiteralPath $qaDir -File | Where-Object { $_.Extension -match '\.html?$' }
    }
    if (-not $htmls -or $htmls.Count -eq 0) {
        Write-Log "ConvertOnly: no HTML in QA folder"
    } else {
        foreach ($h in $htmls) {
            $dstCsv = Join-Path $dealsDir ($h.BaseName + ".csv")
            if (Write-DealsCsv -Htm $h.FullName -Csv $dstCsv) { Write-Log ("DEALS  " + $dstCsv) }
            else { Write-Log ("WARN deals csv failed  " + $h.Name) }
        }
    }
    Write-Log "convert-only done"
    Write-Host ("DEALS " + $dealsDir)
    return
}

function Test-ConfiguredTerminalRunning {
    param([string]$Exe)
    $want = ""
    try { $want = [System.IO.Path]::GetFullPath($Exe).ToLowerInvariant().TrimEnd([char]92) } catch { $want = ([string]$Exe).ToLowerInvariant().TrimEnd([char]92) }

    $listed = $null
    try {
        $listed = @(Get-CimInstance -ClassName Win32_Process -Filter "Name='terminal64.exe'" -ErrorAction Stop)
    } catch {
        $listed = $null
    }
    if ($null -eq $listed) {
        $any = Get-Process -Name terminal64 -ErrorAction SilentlyContinue
        if ($any) { throw ("MT5 is running (could not read executable path). Close all terminals first. " + $Exe) }
        return
    }
    $unreadable = $false
    foreach ($p in $listed) {
        $ep = [string]$p.ExecutablePath
        if (-not $ep) { $unreadable = $true; continue }
        $got = ""
        try { $got = [System.IO.Path]::GetFullPath($ep).ToLowerInvariant().TrimEnd([char]92) } catch { $got = $ep.ToLowerInvariant().TrimEnd([char]92) }
        if ($want -ne "" -and $got -eq $want) {
            throw ("The same MT5 is already running: " + $ep)
        }
    }
    if (($want -eq "" -and $listed.Count -gt 0) -or $unreadable) {
        throw ("MT5 is running (could not read executable path). Close all terminals first. " + $Exe)
    }
}

Test-ConfiguredTerminalRunning -Exe $terminal

$ok = 0
$ng = 0
$n = 0

foreach ($j in $jobs) {
    if ($j.enabled -ne "1") { continue }
    $n = $n + 1
    $label = [string]$j.label.Trim()
    $expertName = [string]$j.expert.Trim()
    if ($expertsRel -ne "") { $expertName = $expertsRel + "\" + $expertName }
    $setName = [string]$j.set.Trim()
    $symbol = [string]$j.symbol.Trim()
    $tf = [string]$j.tf.Trim()
    $from = [string]$j.from.Trim()
    $to = [string]$j.to.Trim()
    if ($j.model) { $model = [string]$j.model.Trim() } else { $model = $modelDef }
    if ($j.deposit) { $deposit = [string]$j.deposit.Trim() } else { $deposit = $depositDef }

    # v1.04: per-job currency / leverage (old 10-column jobs.csv -> config.ini values, same as before)
    $jobCur = ""
    if ($j.PSObject.Properties["currency"] -and $j.currency) { $jobCur = ([string]$j.currency).Trim() }
    $jobLev = ""
    if ($j.PSObject.Properties["leverage"] -and $j.leverage) { $jobLev = ([string]$j.leverage).Trim() }
    if ($jobCur -ne "") {
        if ($jobCur -notmatch '^[A-Za-z]{3}$') {
            Write-Log ("SKIP " + $label + " bad currency " + $jobCur + " (3 letters, e.g. USD / JPY)")
            $ng = $ng + 1
            continue
        }
        $cur = $jobCur.ToUpper()
    } else { $cur = $currency }
    if ($jobLev -ne "") {
        if (($jobLev -notmatch '^(?:1\s*:\s*)?(\d+)$') -or ([int64]$Matches[1] -le 0)) {
            Write-Log ("SKIP " + $label + " bad leverage " + $jobLev + " (positive integer, e.g. 100 or 1:100)")
            $ng = $ng + 1
            continue
        }
        $lev = [string]([int64]$Matches[1])
    } else { $lev = $leverage }

    $srcSet = Join-Path $setsDir $setName
    if (-not (Test-Path -LiteralPath $srcSet)) {
        Write-Log ("SKIP " + $label + " missing set " + $srcSet)
        $ng = $ng + 1
        continue
    }
    $setLeaf = Split-Path -Leaf $setName
    Copy-Item -LiteralPath $srcSet -Destination (Join-Path $testerProfiles $setLeaf) -Force

    $iniPath = Join-Path $iniDir ($label + ".ini")
    $reportRel = "Reports\QA\" + $label
    $iniLines = @(
        "; BT_Runner generated  do not edit while running"
        "; Model: 0=Every tick  1=1min OHLC  2=Open prices  3=Math  4=Real ticks"
        "; ExecutionMode: 0=No delay (zero latency)  N=fixed delay N ms"
        ";   Random delay is GUI-only; use 0 for comparable batch runs"
        "; Optimization: 0=single test (this runner does not optimize)"
        "[Tester]"
        ("Expert=" + $expertName)
        ("ExpertParameters=" + $setLeaf)
        ("Symbol=" + $symbol)
        ("Period=" + $tf)
        ("Model=" + $model)
        ("ExecutionMode=" + $execMode)
        "Optimization=0"
        ("FromDate=" + $from)
        ("ToDate=" + $to)
        "ForwardMode=0"
        ("Deposit=" + $deposit)
        ("Currency=" + $cur)
        ("Leverage=1:" + $lev)
        "Visual=0"
        "ProfitInPips=0"
        ("Report=" + $reportRel)
        "ReplaceReport=1"
        "ShutdownTerminal=1"
    )
    Set-Content -LiteralPath $iniPath -Value $iniLines -Encoding ASCII
    $iniCopyPath = Join-Path $iniCopyDir ($label + ".ini")
    Copy-Item -LiteralPath $iniPath -Destination $iniCopyPath -Force
    $ex5Path = Join-Path $dataFolder ("MQL5\Experts\" + $expertName + ".ex5")
    $evJob = [ordered]@{
        label = $label; state = "run"
        job = [ordered]@{ expert = $expertName; set = $setName; symbol = $symbol; tf = $tf
                          from = $from; to = $to; model = $model; deposit = $deposit }
        started = (Get-Date -Format "yyyy-MM-dd HH:mm:ss"); ended = ""; message = ""
        htm = ""; deals_csv = ""
        evidence = [ordered]@{
            ex5 = (Get-FileEvidence -Path $ex5Path)
            set = (Get-FileEvidence -Path $srcSet)
            ini = (Get-FileEvidence -Path $iniCopyPath)
            htm = $null
            conditions = [ordered]@{ model = $model; delay = $execMode; currency = $cur
                                     leverage = $lev; deposit = $deposit; portable = $portable }
        }
    }
    $evidenceJobs += $evJob
    Save-Evidence -Status "running"

    Write-Log ("==== " + $label + "  " + $expertName + "  " + $symbol + " " + $tf + "  " + $from + "-" + $to + "  set=" + $setName + "  " + $cur + " 1:" + $lev)

    $termArgs = @()
    if ($portable) { $termArgs += "/portable" }
    $termArgs += ("/config:" + $iniPath)

    $tLaunch = Get-Date
    $p = Start-Process -FilePath $terminal -ArgumentList $termArgs -Wait -PassThru
    Write-Log ("exit=" + $p.ExitCode)

    $candList = @(
        (Join-Path $termDir ($reportRel + ".htm")),
        (Join-Path $termDir ($reportRel + ".html")),
        (Join-Path $dataFolder ($reportRel + ".htm")),
        (Join-Path $dataFolder ($reportRel + ".html"))
    )
    $found = $null
    foreach ($c in $candList) {
        if (Test-Path -LiteralPath $c) { $found = $c; break }
    }
    if (-not $found) {
        $hits = Get-ChildItem -Path $termDir, $dataFolder -Recurse -Include ($label + ".htm"), ($label + ".html") -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending
        if ($hits) { $found = $hits[0].FullName }
    }
    if (-not $found) {
        Write-Log ("NG  " + $label + " report not found")
        $ng = $ng + 1
        continue
    }

    $dstHtm = Copy-ReportWithImages -FoundHtm $found -QaDir $qaDir -Label $label -Since $tLaunch
    Write-Log ("HTML  " + $dstHtm)
    $evJob.htm = $dstHtm
    $evJob.evidence.htm = Get-FileEvidence -Path $dstHtm

    $dstCsv = Join-Path $dealsDir ($label + ".csv")
    if (Write-DealsCsv -Htm $dstHtm -Csv $dstCsv) {
        Write-Log ("DEALS  " + $dstCsv)
        $evJob.deals_csv = $dstCsv
        $evJob.state = "done"
    } else {
        Write-Log ("WARN " + $label + " deals csv failed (html kept)")
        $evJob.state = "warn"
        $evJob.message = "deals csv failed"
    }
    $evJob.ended = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Save-Evidence -Status "running"
    $ok = $ok + 1
}

Save-Evidence -Status "finished"
Write-Log ("done  ok=" + $ok + " ng=" + $ng + " jobs=" + $n)
Write-Log $logPath
Write-Host ""
Write-Host ("QA   " + $qaDir)
Write-Host ("DEALS " + $dealsDir)
