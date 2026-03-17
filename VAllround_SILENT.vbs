Set WshShell = CreateObject("WScript.Shell")
' Запускаем только Будильник абсолютно невидимо (0 = скрыть окно)
' Он будет ждать сигналы из облака
WshShell.Run "pythonw cloud\smart_watchdog.py", 0, False
MsgBox "VAllround Watchdog запущен невидимо. Управление через Telegram.", 64, "VAllround Labs"
