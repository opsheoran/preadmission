#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Installs and starts CCS HAU Pre-Admission as a permanent, auto-starting Windows Service (HAUPreadmission)
    behind IIS ARR at http://14.139.232.173/preadmission (with /pre_admission auto-redirecting to /preadmission/)
    and automatic code reload on Python/HTML/CSS/JS changes.
#>

$ErrorActionPreference = 'Stop'

$ServiceName = 'HAUPreadmission'
$AppDir      = 'D:\Preadmission'
$PythonExe   = 'D:\Preadmission\venv\Scripts\python.exe'
$NssmExe     = 'C:\nssm\win64\nssm.exe'
$WebConfig   = 'C:\inetpub\wwwroot\web.config'
$LogDir      = Join-Path $AppDir 'logs'
$Port        = 5013

Write-Host '=========================================================================' -ForegroundColor Cyan
Write-Host '  CCS HAU Pre-Admission - Permanent IIS + NSSM Windows Service Installer ' -ForegroundColor Cyan
Write-Host '=========================================================================' -ForegroundColor Cyan

if (-not (Test-Path $PythonExe)) { throw "Python venv not found at $PythonExe" }
if (-not (Test-Path $NssmExe))   { throw "NSSM not found at $NssmExe" }
if (-not (Test-Path $AppDir))    { throw "App directory not found at $AppDir" }
if (-not (Test-Path $LogDir))    { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }

# 1. Ensure IIS web.config has Pre-Admission rules (with timestamped backup)
Write-Host "`n[1/5] Checking IIS web.config ($WebConfig)..." -ForegroundColor Yellow
if (Test-Path $WebConfig) {
    $raw = Get-Content -Path $WebConfig -Raw -Encoding UTF8
    if ($raw -notmatch 'name="Proxy HAUPreadmission"') {
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $bak = "$WebConfig.$stamp.bak"
        Copy-Item -Path $WebConfig -Destination $bak -Force
        Write-Host "  Backed up web.config to $bak" -ForegroundColor Gray

        [xml]$xml = $raw
        $rulesNode = $xml.SelectSingleNode('/configuration/system.webServer/rewrite/rules')
        if (-not $rulesNode) { throw 'Could not locate <rewrite><rules> in web.config' }

        $rulesFrag = $xml.CreateDocumentFragment()
        $rulesFrag.InnerXml = @"
        <!-- CCS HAU Pre-Admission (D:\Preadmission, Waitress WSGI Windows Service on port $Port) -->
        <rule name="HAUPreadmission Alias Underscore" stopProcessing="true">
          <match url="^pre_admission(?:/(.*))?$" ignoreCase="true" />
          <action type="Redirect" url="preadmission/{R:1}" redirectType="Found" />
        </rule>
        <rule name="HAUPreadmission No Slash" stopProcessing="true">
          <match url="^preadmission$" ignoreCase="true" />
          <action type="Redirect" url="preadmission/" redirectType="Permanent" />
        </rule>
        <rule name="Proxy HAUPreadmission" stopProcessing="true">
          <match url="^preadmission/(.*)" ignoreCase="true" />
          <action type="Rewrite" url="http://127.0.0.1:$Port/preadmission/{R:1}" />
        </rule>
"@
        $rulesNode.AppendChild($rulesFrag) | Out-Null

        if (-not $xml.SelectSingleNode("/configuration/location[@path='preadmission']")) {
            $locFrag = $xml.CreateDocumentFragment()
            $locFrag.InnerXml = @"
  <!-- CCS HAU Pre-Admission: Allow up to 60 MB uploads (Excel marks/staff imports, candidate docs) -->
  <location path="preadmission">
    <system.webServer>
      <security>
        <requestFiltering>
          <requestLimits maxAllowedContentLength="62914560" />
        </requestFiltering>
      </security>
    </system.webServer>
  </location>
"@
            $xml.configuration.AppendChild($locFrag) | Out-Null
        }

        $settings = New-Object System.Xml.XmlWriterSettings
        $settings.Indent = $true
        $settings.IndentChars = '  '
        $settings.Encoding = New-Object System.Text.UTF8Encoding($false)
        $writer = [System.Xml.XmlWriter]::Create($WebConfig, $settings)
        $xml.Save($writer)
        $writer.Close()
        Write-Host '  Added Pre-Admission proxy rules + 60 MB upload limit to web.config.' -ForegroundColor Green
    } else {
        Write-Host '  Pre-Admission proxy rules already present in web.config (unchanged).' -ForegroundColor Green
    }
}

# 2. Stop existing service (if upgrading) and free port 5013
Write-Host "`n[2/5] Stopping any existing HAUPreadmission service or dev process on port $Port..." -ForegroundColor Yellow
$existingSvc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existingSvc) {
    if ($existingSvc.Status -ne 'Stopped') {
        & $NssmExe stop $ServiceName | Out-Null
        Start-Sleep -Seconds 2
    }
}

$listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listeners) {
    $pids = $listeners | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($p in $pids) {
        if ($p -gt 4) {
            Write-Host "  Stopping process PID $p holding port $Port..." -ForegroundColor Gray
            Stop-Process -Id $p -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Seconds 1
}

# 3. Install / Configure NSSM Windows Service
Write-Host "`n[3/5] Installing & configuring Windows Service '$ServiceName'..." -ForegroundColor Yellow
if (-not $existingSvc) {
    & $NssmExe install $ServiceName $PythonExe "`"$AppDir\run.py`" --waitress"
    if ($LASTEXITCODE -ne 0) { throw "nssm install failed with exit code $LASTEXITCODE" }
} else {
    & $NssmExe set $ServiceName Application $PythonExe | Out-Null
    & $NssmExe set $ServiceName AppParameters "`"$AppDir\run.py`" --waitress" | Out-Null
}

& $NssmExe set $ServiceName AppDirectory $AppDir | Out-Null
& $NssmExe set $ServiceName DisplayName 'CCS HAU Pre-Admission (Waitress WSGI)' | Out-Null
& $NssmExe set $ServiceName Description 'CCS Haryana Agricultural University Pre-Admission Portal running on Waitress WSGI behind IIS (/preadmission) with auto-reload' | Out-Null
& $NssmExe set $ServiceName Start SERVICE_AUTO_START | Out-Null
& $NssmExe set $ServiceName AppExit Default Restart | Out-Null
& $NssmExe set $ServiceName AppRestartDelay 3000 | Out-Null
& $NssmExe set $ServiceName AppStopMethodSkip 0 | Out-Null
& $NssmExe set $ServiceName AppStopMethodConsole 5000 | Out-Null

# Production Waitress + Auto-Reload environment
& $NssmExe set $ServiceName AppEnvironmentExtra `
    'FLASK_DEBUG=false' `
    'USE_WAITRESS=true' `
    'PREADM_AUTO_RELOAD=true' `
    'HOST=0.0.0.0' `
    "PORT=$Port" `
    'WAITRESS_THREADS=32' `
    'WAITRESS_CONN_LIMIT=1000' `
    'WAITRESS_BACKLOG=1024' `
    'APP_PREFIX=/preadmission' `
    'PYTHONUNBUFFERED=1' | Out-Null

# Rotating stdout/stderr logs (10 MB max per file)
& $NssmExe set $ServiceName AppStdout (Join-Path $LogDir 'service_stdout.log') | Out-Null
& $NssmExe set $ServiceName AppStderr (Join-Path $LogDir 'service_stderr.log') | Out-Null
& $NssmExe set $ServiceName AppRotateFiles 1 | Out-Null
& $NssmExe set $ServiceName AppRotateOnline 1 | Out-Null
& $NssmExe set $ServiceName AppRotateBytes 10485760 | Out-Null

# 4. Start Service
Write-Host "`n[4/5] Starting '$ServiceName' service..." -ForegroundColor Yellow
& $NssmExe start $ServiceName
Start-Sleep -Seconds 4

$svc = Get-Service -Name $ServiceName
Write-Host "  Service Status: $($svc.Status) (StartType: $($svc.StartType))" -ForegroundColor Green
if ($svc.Status -ne 'Running') {
    throw "Service '$ServiceName' did not reach Running state. Check $LogDir\service_stderr.log"
}

# 5. Live HTTP Verification through IIS
Write-Host "`n[5/5] Verifying live HTTP endpoints through IIS..." -ForegroundColor Yellow
$checks = @(
    @{ Name = 'Waitress Direct /login';           Url = "http://127.0.0.1:$Port/login";                               Expect = 200 },
    @{ Name = 'IIS /preadmission (no slash)';     Url = 'http://127.0.0.1/preadmission';                              Expect = 301 },
    @{ Name = 'IIS /preadmission/login';          Url = 'http://127.0.0.1/preadmission/login';                        Expect = 200 },
    @{ Name = 'IIS /preadmission/static logo';    Url = 'http://127.0.0.1/preadmission/static/images/university_logo.png'; Expect = 200 },
    @{ Name = 'IIS /pre_admission alias';         Url = 'http://127.0.0.1/pre_admission';                             Expect = 302 }
)

foreach ($chk in $checks) {
    try {
        $req = [System.Net.HttpWebRequest]::Create($chk.Url)
        $req.AllowAutoRedirect = $false
        $req.Timeout = 10000
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode
        $loc  = $resp.Headers['Location']
        $resp.Close()
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) {
            $code = [int]$_.Exception.Response.StatusCode
            $loc  = $_.Exception.Response.Headers['Location']
        } else {
            $code = 0
            $loc  = $_.Exception.Message
        }
    }
    $color = if ($code -eq $chk.Expect) { 'Green' } else { 'Red' }
    Write-Host ("  [{0}] {1} -> HTTP {2} {3}" -f $(if ($code -eq $chk.Expect) {'PASS'} else {'FAIL'}), $chk.Name, $code, $loc) -ForegroundColor $color
}

Write-Host "`n=========================================================================" -ForegroundColor Cyan
Write-Host '  DONE! CCS HAU Pre-Admission is now running permanently on IIS:' -ForegroundColor Green
Write-Host '    Primary URL : http://14.139.232.173/preadmission/' -ForegroundColor White
Write-Host '    Admin Login : http://14.139.232.173/preadmission/login' -ForegroundColor White
Write-Host '    Alias URL   : http://14.139.232.173/pre_admission  (auto-redirects)' -ForegroundColor White
Write-Host '    Auto-Reload : ON (Python/HTML/CSS/JS edits apply automatically)' -ForegroundColor White
Write-Host "    Logs Folder : $LogDir" -ForegroundColor Gray
Write-Host '=========================================================================' -ForegroundColor Cyan
