$ErrorActionPreference='Stop'
$action=New-ScheduledTaskAction -Execute 'cmd.exe' -Argument ('/c "'+(Join-Path $PSScriptRoot 'START.cmd')+'"') -WorkingDirectory $PSScriptRoot
$user=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$trigger=New-ScheduledTaskTrigger -AtLogOn -User $user
$settings=New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'SamirSmartMining' -Action $action -Trigger $trigger -Settings $settings -User $user -Force | Out-Null
