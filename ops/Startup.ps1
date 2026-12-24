# Optional Windows Task Scheduler integration. Run as the service owner.
[CmdletBinding()]
param([ValidateSet('Inspect','Install','Uninstall')][string]$Action='Inspect')
$ErrorActionPreference = 'Stop'
$base = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$python = Join-Path $base 'runtime\python.exe'
$launch = Join-Path $base 'launch.py'
if (!(Test-Path -LiteralPath $python -PathType Leaf) -or !(Test-Path -LiteralPath $launch -PathType Leaf)) {
    throw "Extract the full Windows package before using this script."
}
$id = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$name = 'Jianwei-Workspace-' + [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if($Action -eq 'Inspect'){
    if ($existing) { $existing | Select-Object TaskName,State,Actions }
    else { Write-Output "Not installed." }
    return
}
if ($existing -and ($existing.Actions.Count -ne 1 -or $existing.Actions[0].Execute -ne $python -or $existing.Actions[0].WorkingDirectory -ne $base)) {
    throw "A different installation already owns this task. No changes made."
}
if ($Action -eq 'Uninstall') {
    if ($existing) { Unregister-ScheduledTask -TaskName $name -Confirm:$true }
    return
}
if ($existing) { Write-Output "This workspace is already registered."; return }
$run = New-ScheduledTaskAction -Execute $python -WorkingDirectory $base -Argument '-B -X utf8 launch.py --no-open'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $id
$options = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $id -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Trigger $trigger -Action $run -Settings $options -Principal $principal
