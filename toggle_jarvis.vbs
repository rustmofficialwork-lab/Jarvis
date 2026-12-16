Set fso = CreateObject("Scripting.FileSystemObject")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = baseDir & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = baseDir & "\venv\Scripts\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"
Set shell = CreateObject("WScript.Shell")
shell.Run """" & pyw & """ """ & baseDir & "\toggle_jarvis.pyw""", 0, False
