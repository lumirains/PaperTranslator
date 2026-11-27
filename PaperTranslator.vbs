' PaperTranslator 静默启动器
' 双击运行，不弹命令行窗口；关闭窗口后程序继续在托盘常驻。
Option Explicit

Dim shell, fso, root, pythonw, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

root = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = "D:\Tools\Anaconda\envs\translator\pythonw.exe"

' 找不到配置的环境就退回 PATH 里的 pythonw
If Not fso.FileExists(pythonw) Then
    pythonw = "pythonw.exe"
End If

shell.CurrentDirectory = root
command = """" & pythonw & """ """ & root & "\run.py"""
shell.Run command, 0, False
