' Text Web monitor console - hidden background launcher (Windows)
' Node is located automatically: portable copy beside this script -> PATH -> common dirs.
' Keep this file ASCII-only: cscript reads .vbs as ANSI, UTF-8 Chinese breaks parsing.
Option Explicit
Dim sh, fso, base, nodeExe, parts, i, p
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = base
nodeExe = ""

' 1) portable node shipped next to server.js
If fso.FileExists(base & "\node.exe") Then nodeExe = base & "\node.exe"

' 2) any PATH entry
If nodeExe = "" Then
  parts = Split(sh.ExpandEnvironmentStrings("%PATH%"), ";")
  For i = 0 To UBound(parts)
    p = Trim(parts(i))
    If Len(p) > 0 And fso.FileExists(p & "\node.exe") Then
      nodeExe = p & "\node.exe"
      Exit For
    End If
  Next
End If

' 3) common install locations
If nodeExe = "" Then
  parts = Array( _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\nodejs\node.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%\nodejs\node.exe"), _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\nodejs\node.exe"), _
    sh.ExpandEnvironmentStrings("%APPDATA%\npm\node.exe"), _
    "C:\nodejs\node.exe" _
  )
  For i = 0 To UBound(parts)
    If fso.FileExists(parts(i)) Then
      nodeExe = parts(i)
      Exit For
    End If
  Next
End If

If nodeExe = "" Then
  MsgBox "Node.js not found." & vbCrLf & vbCrLf & _
         "Install Node.js 18+ (https://nodejs.org), or drop node.exe next to server.js.", 48, "Text Web"
  WScript.Quit 1
End If

' 4) start hidden
sh.Run """" & nodeExe & """" & " server.js 8793", 0, False
