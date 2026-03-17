Set WinScriptHost = CreateObject("WScript.Shell")
On Error Resume Next
' Используем переменные окружения, чтобы избежать проблем с русскими буквами в путях
userProfile = WinScriptHost.ExpandEnvironmentStrings("%USERPROFILE%")
workingDir = userProfile & "\Desktop\VAllround_Labs\cloud"
pythonPath = chr(34) & userProfile & "\Desktop\VAllround_Labs\.venv\Scripts\pythonw.exe" & chr(34)
scriptPath = chr(34) & workingDir & "\smart_watchdog.py" & chr(34)

WinScriptHost.CurrentDirectory = workingDir
WinScriptHost.Run pythonPath & " " & scriptPath, 0, False
Set WinScriptHost = Nothing