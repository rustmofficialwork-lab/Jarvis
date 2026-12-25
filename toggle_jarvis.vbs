Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir

venvPyw = baseDir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPyw) Then
    shell.Run Chr(34) & venvPyw & Chr(34) & " main.py --gui", 0, False
Else
    On Error Resume Next
    shell.Run "pythonw main.py --gui", 0, False
    If Err.Number <> 0 Then
        Err.Clear
        shell.Run "pyw -3 main.py --gui", 0, False
    End If
    On Error GoTo 0
End If
