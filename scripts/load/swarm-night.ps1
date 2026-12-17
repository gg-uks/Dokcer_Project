<#
.SYNOPSIS
  스웜 부하 시험을 사람이 없어도 끝까지 돌린다 (WM4-11). 이 PC(Windows)에서 실행한다.

.DESCRIPTION
  A. 단계 시험  : 지금 배포된 replicas 그대로 5 -> 25 -> 50 -> 100 -> 200 명 (단계당 10분). 싱글 시험과 같은 시나리오.
  B. scale out  : price-svc replicas 를 1 -> 2 -> 3 으로 바꿔 가며 같은 사용자 수(기본 100명)를 건다.
                  (싱글에서 100명 이상일 때 price-svc 가 멈췄다. replicas 를 늘리면 풀리는지 본다.)
  끝나면(중간에 멈춰도) price-svc replicas 를 원래 값으로 되돌린다.

  서버(스웜)에서 하는 일은 아래뿐이다. DB 를 지우거나 이미지를 바꾸는 명령은 없다.
    - 읽기: docker info / node ls / service ls,inspect,ps / date / hostname
    - 변경: docker service scale <stack>_<service>=N   (B 단계와 복구 때만, 이 서비스 하나)
    - 각 노드 ~/load/ 에 record-resources.sh 를 올려 CPU·메모리를 기록 (시험 후 중지)
    - 매니저에 "복구 예약"(sleep 후 원래 replicas 로 되돌림) 1개. 정상 종료하면 취소한다.

  실행 순서(처음에는 점검만):
    1) .\swarm-night.ps1 -HostUrl https://... -Manager mgr1 -PreflightOnly     # 1분. 실패가 없어야 한다
    2) .\swarm-night.ps1 -HostUrl https://... -Manager mgr1                    # 퇴근 전에 켜 두고 간다

  가기 전에: 이 PC 가 잠자기·로그아웃되지 않게 한다 (스크립트가 절전은 막지만 전원이 꺼지면 끝난다).
  시험 중에는 배포(CD, 태그 push 로 도는 자동 배포 포함)를 돌리지 않는다. 배포가 replicas 를 되돌린다.

.PARAMETER HostUrl   시험할 스웜 주소. 끝에 / 없이. 필수. (싱글 node0 주소를 넣으면 점검에서 막힌다)
.PARAMETER Manager   스웜 매니저 노드의 ssh 별칭(~/.ssh/config). 필수. 키 로그인이어야 한다.
.PARAMETER Nodes     CPU·메모리를 기록할 노드의 ssh 별칭. 비우면 매니저에서 노드 목록을 받아 같은 이름으로 접속을 시도한다.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$HostUrl,
    [Parameter(Mandatory)][string]$Manager,
    [string[]]$Nodes = @(),
    [string]$Stack = 'gamenuri',
    [string]$Service = 'price-svc',
    [string]$Prefix = 'swarm',
    [string]$OutDir = (Join-Path $HOME 'load-results'),
    [string]$StageUsers = '5,25,50,100,200',
    [int]$StageSeconds = 600,
    [int]$ScaleUsers = 100,
    [string]$ScaleReplicas = '1,2,3',
    [int]$ScaleSeconds = 480,
    [int]$SettleSeconds = 60,
    [int]$IdleSeconds = 120,
    [string]$Python = 'python',
    [string]$Locustfile = '',
    [string]$Ssh = 'ssh',
    [string]$Scp = 'scp',
    [switch]$PreflightOnly,
    [switch]$DryRun,
    [switch]$SkipTargetCheck
)

$ErrorActionPreference = 'Continue'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path   # param 기본값 안의 $PSScriptRoot 는 5.1 에서 비어 있다
if (-not $Locustfile) { $Locustfile = Join-Path $Here 'locustfile.py' }
$Nodes = @($Nodes | ForEach-Object { $_ -split ',' } | Where-Object { $_ })   # -File 로 실행하면 app1,app2 가 한 덩어리로 온다
$env:PYTHONUTF8 = '1'   # Windows 에서 locust 가 한글 설정 파일을 읽다 죽는 것을 막는다
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
$HostUrl = $HostUrl.TrimEnd('/')
$svc = "${Stack}_${Service}"
$script:Fails = 0
$script:RC = 0
$script:LocustProc = $null

function Say([string]$m) { Write-Host ('[{0}] {1}' -f (Get-Date -Format 'HH:mm:ss'), $m) }
function Pass([string]$m) { Write-Host "  [OK]   $m" -ForegroundColor Green }
function Warn([string]$m) { Write-Host "  [주의] $m" -ForegroundColor Yellow }
function Fail([string]$m) { $script:Fails++; Write-Host "  [실패] $m" -ForegroundColor Red }
function NowEpoch { return [int64][DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }

# 서버에서 명령 하나를 실행하고 출력 줄을 돌려준다. 종료 코드는 $script:RC
function Remote([string]$Target, [string]$Cmd) {
    $out = & $Ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=30 $Target $Cmd
    $script:RC = $LASTEXITCODE
    return @($out)
}

function Get-Replicas {
    # "실행/목표" 를 돌려준다. 못 읽으면 $null
    $l = @(Remote $Manager "docker service ls --filter name=$svc --format '{{.Name}} {{.Replicas}}'")
    foreach ($x in $l) {
        $p = "$x".Trim() -split '\s+'
        if ($p.Count -ge 2 -and $p[0] -eq $svc -and $p[1] -match '^(\d+)/(\d+)') {
            return @([int]$Matches[1], [int]$Matches[2])
        }
    }
    return $null
}

function Wait-Converged([int]$n, [int]$timeout) {
    $until = (Get-Date).AddSeconds($timeout)
    while ((Get-Date) -lt $until) {
        $r = Get-Replicas
        if ($null -ne $r -and $r[0] -eq $n -and $r[1] -eq $n) { return $true }
        Start-Sleep -Seconds 5
    }
    return $false
}

function Set-Replicas([int]$n) {
    $null = Remote $Manager "docker service scale $svc=$n"
    if ($script:RC -ne 0) { Warn "scale 명령이 실패했다 (종료 코드 $script:RC)" }
    return (Wait-Converged $n 240)
}

function Preflight {
    Say '사전 점검'
    $ctx = @{ Orig = $null; Rec = @(); Hosts = @() }

    $v = & $Python -m locust --version
    if ($LASTEXITCODE -eq 0) { Pass "locust: $v" } else { Fail "locust 를 실행할 수 없다 (venv 를 켜고 pip install locust)" }
    if (Test-Path $Locustfile) {
        if (Select-String -Path $Locustfile -Pattern 'LOAD_STAGES' -Quiet) { Pass "locustfile: $Locustfile" }
        else { Fail "옛 locustfile 이다 (LOAD_STAGES 가 없다). git switch infra/NW2-xx-locust-real-api 로 바꾼 뒤 다시 실행" }
    } else { Fail "locustfile 이 없다: $Locustfile" }
    if (Test-Path (Join-Path $Here 'record-resources.sh')) { Pass 'record-resources.sh 있음' }
    else { Fail "record-resources.sh 가 이 폴더에 없다: $Here" }

    if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Path $OutDir | Out-Null }
    $exist = @(Get-ChildItem -Path $OutDir -Filter "${Prefix}_*" -ErrorAction SilentlyContinue)
    if ($exist.Count -gt 0) { Fail "$OutDir 에 ${Prefix}_* 파일이 이미 있다 (덮어쓰지 않는다). -Prefix 를 바꾸거나 옮긴다" }
    else { Pass "결과 폴더: $OutDir" }
    try {
        $drive = (Split-Path -Qualifier $OutDir).TrimEnd(':')
        $freeGb = [math]::Round((Get-PSDrive -Name $drive).Free / 1GB, 1)
        if ($freeGb -lt 2) { Fail "디스크 여유 ${freeGb}GB (2GB 이상 필요)" } else { Pass "디스크 여유 ${freeGb}GB" }
    } catch { Warn '디스크 여유를 확인하지 못했다' }

    # --- 스웜 매니저
    $info = @(Remote $Manager "docker info --format '{{.Swarm.ControlAvailable}} {{.Swarm.LocalNodeState}}'")
    if ($script:RC -ne 0) { Fail "ssh $Manager 접속 또는 docker 실행 실패 (키 로그인·docker 권한 확인)"; return $ctx }
    if (($info -join ' ') -match '^true active') { Pass "$Manager 는 스웜 매니저다" }
    else { Fail "$Manager 는 스웜 매니저가 아니다 ($($info -join ' ')). 싱글 노드(node0)를 가리키고 있지 않은지 확인"; return $ctx }

    $nl = @(Remote $Manager "docker node ls --format '{{.Hostname}} {{.Status}} {{.Availability}}'")
    $bad = @()
    foreach ($l in $nl) {
        $p = "$l".Trim() -split '\s+'
        if ($p.Count -ge 3) {
            $ctx.Hosts += $p[0]
            # Drain 은 매니저를 일부러 비워 둔 정상 상태다. Down/미준비만 막는다
            if ($p[1] -ne 'Ready' -or $p[2] -eq 'Pause') { $bad += "$l" }
        }
    }
    if ($ctx.Hosts.Count -eq 0) { Fail '노드 목록을 읽지 못했다' }
    elseif ($bad.Count -gt 0) { Fail "Ready 가 아니거나 Pause 인 노드: $($bad -join ' / ')" }
    else { Pass "노드 $($ctx.Hosts.Count)개 모두 Ready: $($ctx.Hosts -join ', ')" }

    $rep = Get-Replicas
    if ($null -eq $rep) { Fail "서비스 $svc 를 찾지 못했다 (-Stack / -Service 확인)" }
    else {
        $ctx.Orig = $rep[1]
        if ($rep[0] -ne $rep[1]) { Fail "$svc 가 아직 안정되지 않았다 ($($rep[0])/$($rep[1]))" }
        else { Pass "$svc replicas = $($rep[1]) (시험이 끝나면 이 값으로 되돌린다)" }
    }

    $bad2 = @()
    foreach ($l in @(Remote $Manager "docker service ls --format '{{.Name}} {{.Mode}} {{.Replicas}}'")) {
        $p = "$l".Trim() -split '\s+'
        if ($p.Count -ge 3 -and $p[1] -eq 'replicated' -and $p[2] -match '^(\d+)/(\d+)' -and [int]$Matches[2] -gt 0 -and $Matches[1] -ne $Matches[2]) { $bad2 += "$($p[0]) $($p[2])" }
    }
    if ($bad2.Count -gt 0) { Fail "아직 올라오는 중인 서비스가 있다 (배포 중?): $($bad2 -join ', ')" } else { Pass '모든 서비스가 안정 상태' }

    $maxRep = (($ScaleReplicas -split ',') | ForEach-Object { [int]$_ } | Measure-Object -Maximum).Maximum
    $lab = @(Remote $Manager "docker node ls -q | xargs docker node inspect --format '{{.Description.Hostname}} {{.Spec.Labels}}'")
    # 서비스가 갈 수 있는 노드: 배치 규칙 라벨(stateless:true 또는 role:app)이 붙은 노드
    $nStateless = @($lab | Where-Object { $_ -match 'stateless:true|role:app' }).Count
    if ($nStateless -eq 0) { Warn "배치 라벨(stateless/role:app) 노드를 찾지 못해 replicas $maxRep 가 배치 가능한지 확인하지 못했다" }
    elseif ($nStateless -lt $maxRep) { Fail "stateless 노드 ${nStateless}개 < 최대 replicas $maxRep (노드당 1개 규칙)" }
    else { Pass "stateless 노드 ${nStateless}개 >= 최대 replicas $maxRep" }

    # --- 시험 대상이 정말 스웜인가
    if ($SkipTargetCheck) { Warn '-SkipTargetCheck: 대상이 스웜인지 확인하지 않았다' }
    else {
        $seen = @{}
        $last = ''
        for ($i = 0; $i -lt 8; $i++) {
            try {
                $r = Invoke-WebRequest -Uri "$HostUrl/api/health" -UseBasicParsing -TimeoutSec 10
                $last = "$($r.Content)"
                foreach ($h in $ctx.Hosts) { if ($last -match [regex]::Escape($h)) { $seen[$h] = 1 + [int]$seen[$h] } }
            } catch { $last = "오류: $($_.Exception.Message)" }
        }
        if ($seen.Count -gt 0) { Pass "$HostUrl/api/health 가 스웜 노드로 응답: $(($seen.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', ')" }
        else {
            $show = if ($last.Length -gt 160) { $last.Substring(0, 160) } else { $last }
            Fail "$HostUrl 응답에서 스웜 노드 이름을 못 찾았다. 싱글 서버일 수 있다. 응답: $show"
        }
    }

    # --- 기록할 노드, 시계
    $aliases = @()
    if ($Nodes.Count -gt 0) { $aliases = @($Nodes) } else { $aliases = @($ctx.Hosts) }
    if ($aliases -notcontains $Manager) { $aliases += $Manager }
    $doneHosts = @{}
    foreach ($a in $aliases) {
        $hn = @(Remote $a 'hostname')
        if ($script:RC -ne 0 -or $hn.Count -eq 0) { Warn "ssh $a 접속 실패: 이 노드는 기록하지 않는다"; continue }
        $hostName = "$($hn[0])".Trim()
        if ($doneHosts.ContainsKey($hostName)) { continue }
        $doneHosts[$hostName] = 1
        $t = @(Remote $a 'date +%s')
        $diff = [math]::Abs([int64]"$($t[0])".Trim() - (NowEpoch))
        if ($diff -gt 5) { Fail "$hostName 시계가 이 PC 와 ${diff}초 어긋난다 (5초 이하여야 단계가 맞는다)" }
        elseif ($diff -gt 2) { Warn "$hostName 시계 차이 ${diff}초" }
        else { Pass "$hostName 접속·시계 정상 (차이 ${diff}초)" }
        $ctx.Rec += [pscustomobject]@{ Alias = $a; Host = $hostName }
    }
    return $ctx
}

function Start-Recorders($rec) {
    foreach ($n in $rec) {
        $pf = "load/${Prefix}_$($n.Host)"
        $null = Remote $n.Alias 'mkdir -p load'
        Push-Location $Here
        & $Scp -q -o BatchMode=yes 'record-resources.sh' "$($n.Alias):load/record-resources.sh"
        Pop-Location
        $null = Remote $n.Alias "sed -i 's/\r`$//' load/record-resources.sh; chmod +x load/record-resources.sh"
        $null = Remote $n.Alias "INTERVAL=10 nohup load/record-resources.sh $pf > $pf.rec.log 2>&1 < /dev/null & echo `$! > $pf.pid"
        $null = Remote $n.Alias "sleep 3; cat $pf.pid | xargs kill -0"
        if ($script:RC -eq 0) { Say "기록 시작: $($n.Host)" } else { Warn "기록이 시작되지 않았다: $($n.Host)" }
    }
}

function Stop-Recorders($rec) {
    foreach ($n in $rec) {
        $null = Remote $n.Alias "cat load/${Prefix}_$($n.Host).pid | xargs -r kill"
    }
}

function Fetch-Recordings($rec) {
    foreach ($n in $rec) {
        & $Scp -q -o BatchMode=yes "$($n.Alias):load/${Prefix}_$($n.Host)_*.csv" $OutDir
        if ($LASTEXITCODE -ne 0) { Warn "$($n.Host) 기록 파일을 못 받았다. 노드의 ~/load/${Prefix}_$($n.Host)_*.csv 를 직접 받는다" }
    }
}

function Snapshot([string]$label) {
    $f = Join-Path $OutDir "${Prefix}_services.txt"
    Add-Content -Path $f -Encoding UTF8 -Value "== $label  $(Get-Date -Format s)"
    $a = @(Remote $Manager "docker service ps $svc --format '{{.Name}} {{.Node}} {{.DesiredState}} {{.CurrentState}} {{.Error}}'")
    Add-Content -Path $f -Encoding UTF8 -Value ($a | ForEach-Object { "  $_" })
    $b = @(Remote $Manager "docker service ls -q | xargs docker service ps --filter desired-state=shutdown --format '{{.Name}} {{.Node}} {{.CurrentState}} {{.Error}}'")
    Add-Content -Path $f -Encoding UTF8 -Value '  -- 멈춘(교체된) 작업 전체'
    Add-Content -Path $f -Encoding UTF8 -Value ($b | ForEach-Object { "  $_" })
}

function Run-Locust([string]$Label, [string[]]$Extra, [int]$ExpectSeconds, [int]$Users, [string]$Replicas) {
    $csv = Join-Path $OutDir "${Prefix}_$Label"
    $la = @('-m', 'locust', '-f', "`"$Locustfile`"", '--headless', '--host', $HostUrl,
        '--csv', "`"$csv`"", '--csv-full-history') + $Extra
    Say "Locust 시작: $Label (${ExpectSeconds}초 예정)"
    $t0 = NowEpoch
    $p = Start-Process -FilePath $Python -ArgumentList $la -NoNewWindow -PassThru `
        -RedirectStandardOutput "$csv.out.log" -RedirectStandardError "$csv.err.log"
    $script:LocustProc = $p
    $null = Wait-Process -Id $p.Id -Timeout ($ExpectSeconds + 300) -ErrorAction SilentlyContinue
    $note = 'ok'
    if (-not $p.HasExited) {
        Stop-Process -Id $p.Id -Force
        $note = 'timeout-killed'
        Warn "$Label : 예상 시간을 넘겨 Locust 를 강제 종료했다"
    }
    $script:LocustProc = $null
    $t1 = NowEpoch
    if (($t1 - $t0) -lt ($ExpectSeconds * 0.8)) {
        $note = 'ended-early'
        Warn "$Label : 예상(${ExpectSeconds}초)보다 일찍 끝났다 ($($t1 - $t0)초). $csv.err.log 를 확인"
    }
    Add-Content -Path (Join-Path $OutDir "${Prefix}_events.csv") -Encoding UTF8 `
        -Value "$Label,$Users,$Replicas,$t0,$t1,$note"
    Say "Locust 끝: $Label ($note)"
}

# ---------------------------------------------------------------- 계획
$stages = @($StageUsers -split ',' | ForEach-Object { [int]$_ })
$reps = @($ScaleReplicas -split ',' | ForEach-Object { [int]$_ })
$estA = $stages.Count * $StageSeconds
$estB = $reps.Count * ($SettleSeconds + $ScaleSeconds + 60)
$est = $estA + $estB + 2 * $IdleSeconds + 60
Say "시험 계획 (대상 $HostUrl, 매니저 $Manager, 서비스 $svc)"
Write-Host ("  A. 단계 시험  : {0}명 x 각 {1}초 = {2}분" -f ($stages -join '/'), $StageSeconds, [math]::Round($estA / 60))
Write-Host ("  B. scale out  : replicas {0} 에서 {1}명 x 각 {2}초 (+안정화 {3}초) = 약 {4}분" -f ($reps -join '/'), $ScaleUsers, $ScaleSeconds, $SettleSeconds, [math]::Round($estB / 60))
Write-Host ("  전체 약 {0}분 (점검·복구 포함)" -f [math]::Round($est / 60))
if ($DryRun) { Say '-DryRun: 서버에 접속하지 않고 끝낸다'; exit 0 }

$ctx = Preflight
if ($script:Fails -gt 0) { Say "점검 실패 $($script:Fails)건. 시험을 시작하지 않는다."; exit 1 }
Say '점검 통과'
if ($PreflightOnly) { Say '-PreflightOnly: 여기서 끝낸다. 문제 없으면 -PreflightOnly 를 빼고 다시 실행'; exit 0 }

# ---------------------------------------------------------------- 실행
$orig = [int]$ctx.Orig
$rec = $ctx.Rec
Add-Type -Namespace Win -Name Pwr -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
$null = [Win.Pwr]::SetThreadExecutionState([uint32]2147483649)   # 절전 방지
Set-Content -Path (Join-Path $OutDir "${Prefix}_events.csv") -Encoding UTF8 -Value 'label,users,price_replicas,start_epoch,end_epoch,note'
$deadman = "load/${Prefix}_deadman.pid"
$restored = $false
try {
    Snapshot 'before'
    Start-Recorders $rec
    # 이 PC 가 죽어도 매니저가 알아서 원래 replicas 로 되돌리는 예약
    $guard = $est + 1800
    $null = Remote $Manager "mkdir -p load; nohup sh -c 'sleep $guard; docker service scale $svc=$orig' > /dev/null 2>&1 < /dev/null & echo `$! > $deadman"
    if ($script:RC -eq 0) { Say "복구 예약: ${guard}초 뒤 $svc 를 $orig 개로 되돌린다 (정상 종료하면 취소)" }
    else { Warn '복구 예약을 걸지 못했다. 이 PC 가 중간에 꺼지면 replicas 를 직접 되돌려야 한다' }
    Start-Sleep -Seconds $IdleSeconds   # 평상시 값을 먼저 받는다

    # A. 단계 시험
    $env:LOAD_STAGES = '1'
    $env:LOAD_STAGE_USERS = $StageUsers
    $env:LOAD_STAGE_SECONDS = "$StageSeconds"
    Run-Locust -Label 'A_stages' -Extra @() -ExpectSeconds $estA -Users 0 -Replicas "$orig"
    Remove-Item Env:LOAD_STAGES, Env:LOAD_STAGE_USERS, Env:LOAD_STAGE_SECONDS -ErrorAction SilentlyContinue
    Snapshot 'after-A'

    # B. replicas 늘리기
    foreach ($n in $reps) {
        Say "$svc replicas -> $n"
        $ok = Set-Replicas $n
        if (-not $ok) { Warn "replicas $n 로 안정되지 않았다. 그래도 시험은 한다 (결과에 표시)" }
        Snapshot "scaled-$n"
        Start-Sleep -Seconds $SettleSeconds
        Run-Locust -Label "B_r$n" -Extra @('-u', "$ScaleUsers", '-r', '10', '-t', "${ScaleSeconds}s") `
            -ExpectSeconds $ScaleSeconds -Users $ScaleUsers -Replicas "$n$(if (-not $ok) { '-notconverged' })"
        Snapshot "after-B$n"
    }
    Start-Sleep -Seconds $IdleSeconds   # 부하가 빠진 뒤 값도 받는다
}
finally {
    Say '마무리: 복구와 정리'
    if ($null -ne $script:LocustProc -and -not $script:LocustProc.HasExited) { Stop-Process -Id $script:LocustProc.Id -Force }
    for ($i = 1; $i -le 3 -and -not $restored; $i++) {
        $restored = Set-Replicas $orig
        if (-not $restored) { Start-Sleep -Seconds 10 }
    }
    if ($restored) {
        Pass "$svc replicas 를 $orig 개로 되돌렸다"
        $null = Remote $Manager "cat $deadman | xargs -r kill; rm -f $deadman"
    } else {
        Write-Host "  [중요] $svc replicas 복구를 확인하지 못했다. 매니저의 복구 예약이 남아 있다. 직접 확인: docker service ls" -ForegroundColor Red
    }
    Snapshot 'final'
    Stop-Recorders $rec
    Start-Sleep -Seconds 3
    Fetch-Recordings $rec
    $null = [Win.Pwr]::SetThreadExecutionState([uint32]2147483648)
    $sum = Join-Path $OutDir "${Prefix}_summary.txt"
    @("시험 종료 $(Get-Date -Format s)", "대상 $HostUrl / 매니저 $Manager / $svc 원래 replicas $orig / 복구 $restored",
        '파일: *_events.csv (단계·시각), *_A_stages_*, *_B_r*_*, *_services.txt, *_<노드>_containers|vm|state.csv') |
        Set-Content -Path $sum -Encoding UTF8
    Say "끝. 결과 폴더: $OutDir  (요약: $sum)"
}
