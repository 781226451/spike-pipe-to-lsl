Option Explicit

Dim shell, fso, exitCode, launchError
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
shell.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)

On Error Resume Next
exitCode = shell.Run("uv.exe run --locked namedpipe-lsl gui", 0, True)
launchError = Err.Description
On Error GoTo 0

If launchError <> "" Then
    MsgBox launchError & vbCrLf & "Check that uv is installed and on PATH.", vbExclamation, "Named Pipe LSL"
    WScript.Quit 1
End If

If exitCode <> 0 Then
    MsgBox "The viewer exited with code " & exitCode & "." & vbCrLf & _
        "Run run_viewer.bat to see the startup output.", vbExclamation, "Named Pipe LSL"
End If
WScript.Quit exitCode
