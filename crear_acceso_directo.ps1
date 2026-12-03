$ws = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = $ws.CreateShortcut("$desktop\MEMORIA.lnk")
$lnk.TargetPath = Join-Path $PSScriptRoot "iniciar_memoria.bat"
$lnk.WorkingDirectory = $PSScriptRoot
$lnk.Description = "Abrir MEMORIA"
$lnk.Save()
Write-Host "Acceso directo creado en el escritorio: MEMORIA"
