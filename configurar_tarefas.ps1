<#
Configura as tarefas agendadas do sistema de impressoras para rodarem
SEM depender de alguém estar logado no computador:

  - Coleta Impressoras : todo dia nos dois horários abaixo
  - Backup Impressoras : todo dia às 18h
  - Painel Impressoras : sobe junto com o Windows (e reinicia se cair)

Usa logon "S4U" (rodar estando o usuário logado ou não, sem guardar senha).
Precisa ser executado como ADMINISTRADOR:

    clique direito no PowerShell > Executar como administrador
    cd "C:\caminho\para\printer-monitor"
    powershell -ExecutionPolicy Bypass -File .\configurar_tarefas.ps1

Para trocar os horários da coleta:

    powershell -ExecutionPolicy Bypass -File .\configurar_tarefas.ps1 -Horarios 07:30,16:30
#>

param(
    [string[]]$Horarios = @("08:00", "17:00"),
    [string]$Usuario = "EMPRESA\usuario.servico"
)

$ErrorActionPreference = "Stop"

$pasta  = $PSScriptRoot
$python = Join-Path $pasta "venv\Scripts\pythonw.exe"

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Execute este script como administrador." -ForegroundColor Red
    exit 1
}

$principal = New-ScheduledTaskPrincipal -UserId $Usuario -LogonType S4U -RunLevel Limited

function Registrar($nome, $script, $gatilhos, $configuracoes) {
    $acao = New-ScheduledTaskAction -Execute $python -Argument $script -WorkingDirectory $pasta
    Register-ScheduledTask -TaskName $nome -Action $acao -Trigger $gatilhos `
        -Principal $principal -Settings $configuracoes -Force | Out-Null
    Write-Host "OK  $nome" -ForegroundColor Green
}

# Coleta: se o PC estiver desligado/hibernando no horário, roda assim que voltar
$gatilhosColeta = $Horarios | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$cfgColeta = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
Registrar "Coleta Impressoras" "coletar_agora.py" $gatilhosColeta $cfgColeta

$cfgBackup = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew
Registrar "Backup Impressoras" "backup.py" (New-ScheduledTaskTrigger -Daily -At "18:00") $cfgBackup

# Painel: sobe no boot, sem limite de tempo, reinicia até 3x se cair
$cfgPainel = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
# Gatilhos: no boot com atraso de 2 min (logo no boot a rede/domínio ainda
# não está pronta e a tarefa S4U não consegue iniciar) e, de reserva, quando
# o usuário faz logon. IgnoreNew evita rodar duas instâncias.
$gatilhoBoot = New-ScheduledTaskTrigger -AtStartup
$gatilhoBoot.Delay = "PT2M"
$gatilhoLogon = New-ScheduledTaskTrigger -AtLogOn -User $Usuario
Registrar "Painel Impressoras" "app.py" @($gatilhoBoot, $gatilhoLogon) $cfgPainel

Write-Host ""
Write-Host "Coleta agendada para: $($Horarios -join ' e ')"
Get-ScheduledTask -TaskName "Coleta Impressoras", "Backup Impressoras", "Painel Impressoras" |
    Get-ScheduledTaskInfo | Format-Table TaskName, NextRunTime -AutoSize
