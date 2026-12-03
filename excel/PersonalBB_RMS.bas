Attribute VB_Name = "PersonalBB_RMS"
'
' PersonalBB RMS - Excel worksheet functions for the custom research fields (UD_*) kept in the RMS of the local
' PersonalBB worker (Windows Excel 2010 or later). Companion of PersonalBB.bas; both can be imported together.
'
'   =PBB_UD("NVDA"; "UD_BUYSIDE_EQ_TARGET_PX")     current value of any custom field (text; numbers as numbers)
'   =PBB_STAGE("NVDA")                             idea stage (IDEA, WIP, ACTIVE, APPROVED, INVESTED, EXITED, PASSED)
'   =PBB_TARGET("NVDA")                            base target price      (second argument "bull" or "bear" for the others)
'   =PBB_REC("NVDA")                               recommendation (Buy, Add, Hold, Reduce, Sell)
'
' (Use ";" between arguments in pt-BR Excel and "," in English Excel.) A ticker without a value gives an empty cell.
'
' Importing: in Excel press Alt+F11, then File > Import File... and pick this file (PersonalBB_RMS.bas). Nothing else
' to install; it needs no admin rights and changes no Excel, Trust Center or registry setting. Keep this file ASCII.
'
' Without VBA the same value comes from the worker with Excel's own WEBSERVICE function (port: see RMS_PORT below,
' the installed app uses 18100):
'
'   =WEBSERVICE("http://127.0.0.1:18100/api/rms/xl?ticker=NVDA&field=UD_BUYSIDE_EQ_TARGET_PX")
'   =VALUE(WEBSERVICE("http://127.0.0.1:18100/api/rms/xl?ticker=NVDA&field=UD_BUYSIDE_EQ_TARGET_PX"))   (price, "." decimal)
'
' WEBSERVICE returns #VALUE! for an empty answer (no value set); the PBB_* functions return "" instead.
'
Option Explicit

' Port of the PersonalBB worker. Change it here if your worker listens on another port.
Private Const RMS_PORT As Long = 18100
Private Const RMS_HOST As String = "127.0.0.1"

Private Const T_RESOLVE As Long = 2000
Private Const T_CONNECT As Long = 3000
Private Const T_SEND As Long = 10000
Private Const T_RECEIVE As Long = 30000

Private Const F_STAGE As String = "UD_BUYSIDE_EQ_IDEA_STAGE"
Private Const F_REC As String = "UD_BUYSIDE_EQ_REC"
Private Const F_TARGET As String = "UD_BUYSIDE_EQ_TARGET_PX"
Private Const F_BULL As String = "UD_BUYSIDE_EQ_BULL_TARGET"
Private Const F_BEAR As String = "UD_BUYSIDE_EQ_BEAR_TARGET"


' ---------------------------------------------------------------- worksheet functions

' Current value of a custom field. Numeric values come back as numbers, everything else as text.
Public Function PBB_UD(ByVal ticker As Variant, ByVal field As Variant) As Variant
    On Error GoTo Fail
    Dim t As String, f As String, txt As String
    t = ArgText(ticker)
    f = UCase$(ArgText(field))
    If t = "" Or f = "" Then
        PBB_UD = ""
        Exit Function
    End If
    txt = Fetch("/api/rms/xl?ticker=" & Enc(t) & "&field=" & Enc(f))
    If Left$(txt, 4) = "#N/A" Then
        PBB_UD = txt
    ElseIf IsPlainNumber(txt) Then
        PBB_UD = Val(txt)          ' Val always reads "." as the decimal separator
    Else
        PBB_UD = txt
    End If
    Exit Function
Fail:
    PBB_UD = "#N/A PersonalBB RMS: " & Err.Description
End Function

' Idea stage of the ticker (UD_BUYSIDE_EQ_IDEA_STAGE).
Public Function PBB_STAGE(ByVal ticker As Variant) As Variant
    PBB_STAGE = PBB_UD(ticker, F_STAGE)
End Function

' Recommendation of the ticker (UD_BUYSIDE_EQ_REC).
Public Function PBB_REC(ByVal ticker As Variant) As Variant
    PBB_REC = PBB_UD(ticker, F_REC)
End Function

' Target price: kind "base" (default), "bull" or "bear".
Public Function PBB_TARGET(ByVal ticker As Variant, Optional ByVal kind As Variant) As Variant
    Dim k As String
    k = LCase$(ArgText(kind))
    Select Case k
        Case "", "base"
            PBB_TARGET = PBB_UD(ticker, F_TARGET)
        Case "bull"
            PBB_TARGET = PBB_UD(ticker, F_BULL)
        Case "bear"
            PBB_TARGET = PBB_UD(ticker, F_BEAR)
        Case Else
            PBB_TARGET = "#N/A PersonalBB RMS: kind = base, bull or bear"
    End Select
End Function


' ---------------------------------------------------------------- HTTP

Private Function Fetch(ByVal path As String) As String
    Dim http As Object
    On Error Resume Next
    Set http = CreateObject("MSXML2.ServerXMLHTTP.6.0")
    If http Is Nothing Then Set http = CreateObject("WinHttp.WinHttpRequest.5.1")
    On Error GoTo Offline
    If http Is Nothing Then
        Fetch = "#N/A PersonalBB RMS: no HTTP client (MSXML2.ServerXMLHTTP.6.0 / WinHttp.WinHttpRequest.5.1)"
        Exit Function
    End If
    http.setTimeouts T_RESOLVE, T_CONNECT, T_SEND, T_RECEIVE
    http.Open "GET", "http://" & RMS_HOST & ":" & CStr(RMS_PORT) & path, False
    http.setRequestHeader "Accept", "text/plain, */*"
    http.send
    If http.Status = 200 Then
        Fetch = Trim$(http.responseText)
    Else
        Fetch = "#N/A PersonalBB RMS HTTP " & CStr(http.Status)
    End If
    Exit Function
Offline:
    Fetch = "#N/A PersonalBB RMS worker unreachable at " & RMS_HOST & ":" & CStr(RMS_PORT) & " (" & Trim$(Err.Description) & ")"
End Function


' ---------------------------------------------------------------- arguments

' Cell or literal -> trimmed text ("" when missing, empty or an error value).
Private Function ArgText(ByVal x As Variant) As String
    On Error GoTo Blank
    If IsMissing(x) Then GoTo Blank
    If IsError(x) Then GoTo Blank
    If IsEmpty(x) Then GoTo Blank
    ArgText = Trim$(CStr(x))
    Exit Function
Blank:
    ArgText = ""
End Function

' True for text like 12, -3.5, 1.2E+3 (what the worker prints for a number field).
Private Function IsPlainNumber(ByVal s As String) As Boolean
    Dim i As Long, ch As String, digits As Boolean
    If Len(s) = 0 Then Exit Function
    For i = 1 To Len(s)
        ch = Mid$(s, i, 1)
        If ch >= "0" And ch <= "9" Then
            digits = True
        ElseIf ch = "." Or ch = "-" Or ch = "+" Or ch = "E" Or ch = "e" Then
            ' allowed
        Else
            Exit Function
        End If
    Next i
    IsPlainNumber = digits
End Function

' Percent-encoding of the characters that matter in a query string.
Private Function Enc(ByVal s As String) As String
    Dim i As Long, ch As String, code As Long, out As String
    For i = 1 To Len(s)
        ch = Mid$(s, i, 1)
        code = AscW(ch) And &HFFFF&
        If (code >= 48 And code <= 57) Or (code >= 65 And code <= 90) Or (code >= 97 And code <= 122) _
           Or ch = "-" Or ch = "_" Or ch = "." Or ch = "~" Or ch = "^" Or ch = "=" Then
            out = out & ch
        ElseIf code < &H80& Then
            out = out & "%" & Right$("0" & Hex$(code), 2)
        ElseIf code < &H800& Then
            out = out & "%" & Hex$(&HC0& Or (code \ &H40&)) & "%" & Hex$(&H80& Or (code And &H3F&))
        Else
            out = out & "%" & Hex$(&HE0& Or (code \ &H1000&)) & "%" & Hex$(&H80& Or ((code \ &H40&) And &H3F&)) _
                & "%" & Hex$(&H80& Or (code And &H3F&))
        End If
    Next i
    Enc = out
End Function
