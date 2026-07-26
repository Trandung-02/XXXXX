' Mo ung dung khong hien Command Prompt
Option Explicit

Dim fso, sh, root, pythonw, mainpy
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

root = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = root & "\.venv\Scripts\pythonw.exe"
mainpy = root & "\main.py"

If fso.FileExists(pythonw) And fso.FileExists(mainpy) Then
  ' 0 = an cua so console
  sh.CurrentDirectory = root
  sh.Run """" & pythonw & """ """ & mainpy & """", 0, False
Else
  MsgBox "Chua co moi truong .venv." & vbCrLf & vbCrLf & _
         "Chay trong PowerShell:" & vbCrLf & _
         "  python -m venv .venv" & vbCrLf & _
         "  .\.venv\Scripts\pip install -r requirements.txt", _
         16, "Auto Login Facebook"
End If
