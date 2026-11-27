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
' 这里必须用 1（正常显示）：0 会把“隐藏窗口”写进 STARTUPINFO，
' Windows 会连程序自己的主窗口一起藏掉。pythonw 本身不带控制台，
' 所以用 1 也不会闪黑框。
shell.Run command, 1, False
