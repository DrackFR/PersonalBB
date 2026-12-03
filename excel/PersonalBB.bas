Attribute VB_Name = "PersonalBB"
'
' PersonalBB - Excel worksheet functions over the local PersonalBB worker (Windows Excel 2010 or later).
'
'   =PBDP("PETR4"; "PX_LAST")                                one value
'   =PBDP("PETR4"; "PX_LAST,COMP_PE,DY_12M")                 several fields -> one row
'   =PBDH("PETR4"; "PX_LAST"; "2024-01-01"; "2024-12-31"; "W")   history, first column = date
'   =PBDH("SGS:432"; "PX_LAST"; "-5Y"; ; "M")                 macro series, last 5 years, monthly
'   =PBDS("PETR4"; "DVD_HIST")                               bulk table (DVD_HIST, INDX_MEMBERS, FOCUS_TABLE,
'                                                            FOCUS_COPOM, DI1_CURVE, TD_CURVE, RAT_TABLE)
'   =PBFLDS("dividend")                                      the supported fields
'   =PBECO("BR:IPCA"; "SURVEY,ACTUAL,SURPRISE")              economic release: consensus, released value, surprise
'   =PBECOH("US:CPI"; "-2Y")                                 release history of an indicator
'   =PBECOCAL("US"; ; "+30D"; 3)                             economic calendar (country or region, minimum relevance)
'   =PBECOLIST("BR")                                         the indicators of a country or region
'   =PBECODATA("WMA"; "ds=BR.IPCA&tr=yoy")                    contribution values by period
'   =PBSERIES("SGS:433")                                     series metadata: title, source, unit, frequency...
'
' (Use ";" between arguments in pt-BR Excel and "," in English Excel.)
' Tables spill in Excel 365; in older Excel select the output range and confirm with Ctrl+Shift+Enter.
' Run the macro PBRefresh (Alt+F8) to drop the 60-second memory cache and recalculate everything.
'
' Securities: B3 tickers (PETR4), AAPL.US, BTC-USD.CRYPTO, ^BVSP, macro series (SGS:432, FRED:DGS10,
' PTAX:USD), Focus (FOCUS:IPCA with "ref=2027"), index codes for INDX_MEMBERS (IBOV, SMLL, IDIV), economic
' indicators (ECO:BR:IPCA, ECO:US:CPI).
' Optional overrides go in the last argument as name=value pairs joined by "&": "period=YTD", "ref=2027&base=1",
' "doc=ITR".
'
' Only talks to the PersonalBB worker on this computer (127.0.0.1). It needs no admin rights and changes no
' Excel, Trust Center or registry setting. Keep this file ASCII: the VBA editor imports it as ANSI text.
'
Option Explicit

' Port of the PersonalBB worker. Change it here if your worker listens on another port.
Public Const PBB_PORT As Long = 18100
Private Const PBB_HOST As String = "127.0.0.1"

' Timeouts in milliseconds: name resolution, connect, send, receive. The first call of a fundamentals field
' (RAT_*, COMP_*) may download filings, so the receive timeout is generous.
Private Const T_RESOLVE As Long = 2000
Private Const T_CONNECT As Long = 3000
Private Const T_SEND As Long = 10000
Private Const T_RECEIVE As Long = 120000

' Identical requests within this many seconds are answered from memory (one call for many recalcs). 0 = off.
Private Const CACHE_SECONDS As Double = 60

Private mCache As Object   ' Scripting.Dictionary: url -> Array(time fetched, response text)


' ---------------------------------------------------------------- worksheet functions

' One value (or one row for several comma-separated fields). Dates come back as Excel dates.
Public Function PBDP(ByVal sec As Variant, ByVal fld As Variant, Optional ByVal overrides As Variant) As Variant
    On Error GoTo Fail
    Dim path As String
    path = "/api/xl/bdp?sec=" & Enc(ArgText(sec)) & "&fld=" & Enc(ArgText(fld)) & Extra(overrides)
    PBDP = ToResult(Fetch(path), False)
    Exit Function
Fail:
    PBDP = "#N/A PersonalBB: " & Err.Description
End Function

' History: first column = date, one column per field. startDate/endDate: Excel dates, "2024-01-01",
' 20240101, "-1Y", "-6M", "-30D" or "YTD"; endDate empty = today. per: D, W, M, Q or Y.
Public Function PBDH(ByVal sec As Variant, ByVal fld As Variant, ByVal startDate As Variant, _
                     Optional ByVal endDate As Variant, Optional ByVal per As Variant, _
                     Optional ByVal headers As Variant, Optional ByVal overrides As Variant) As Variant
    On Error GoTo Fail
    Dim path As String
    path = "/api/xl/bdh?sec=" & Enc(ArgText(sec)) & "&fld=" & Enc(ArgText(fld)) & Param("start", DateArg(startDate)) _
         & Param("end", DateArg(endDate)) & Param("per", ArgText(per)) & "&hdr=" & IIf(Flag(headers, True), "1", "0") _
         & Extra(overrides)
    PBDH = ToResult(Fetch(path), True)
    Exit Function
Fail:
    PBDH = "#N/A PersonalBB: " & Err.Description
End Function

' Bulk table: DVD_HIST, INDX_MEMBERS (sec = IBOV, SMLL...), FOCUS_TABLE, FOCUS_COPOM, DI1_CURVE, TD_CURVE, RAT_TABLE.
Public Function PBDS(ByVal sec As Variant, ByVal fld As Variant, Optional ByVal headers As Variant, _
                     Optional ByVal overrides As Variant) As Variant
    On Error GoTo Fail
    Dim path As String
    path = "/api/xl/bds?sec=" & Enc(ArgText(sec)) & "&fld=" & Enc(ArgText(fld)) & "&hdr=" & IIf(Flag(headers, True), "1", "0") _
         & Extra(overrides)
    PBDS = ToResult(Fetch(path), True)
    Exit Function
Fail:
    PBDS = "#N/A PersonalBB: " & Err.Description
End Function

' The supported fields (id, routes, markets, unit, names, aliases, overrides), optionally filtered by a search text.
Public Function PBFLDS(Optional ByVal query As Variant) As Variant
    On Error GoTo Fail
    PBFLDS = ToResult(Fetch("/api/xl/flds?q=" & Enc(ArgText(query))), True)
    Exit Function
Fail:
    PBFLDS = "#N/A PersonalBB: " & Err.Description
End Function

' Economic release of an indicator: the consensus before it, the released value, the surprise.
'   indicator: "BR:IPCA", "US:CPI", "US:PAYROLL", "US:TV:<TITLE>" (with or without "ECO:" in front); =PBECOLIST("BR") lists them
'   fld: one or several of SURVEY, ACTUAL, PRIOR, REVISED, SURPRISE, SURPRISE_Z, RELEASE_DT, RELEASE_TIME,
'        RELEASE_LOCAL, REF_PERIOD, RELEVANCE, ECO_NAME, ECO_UNIT, NEXT_DT, NEXT_LOCAL, NEXT_SURVEY (default: ACTUAL)
'   asOf: the latest release on or before this date (default: the latest one)
Public Function PBECO(ByVal indicator As Variant, Optional ByVal fld As Variant, Optional ByVal asOf As Variant) As Variant
    On Error GoTo Fail
    Dim f As String
    f = ArgText(fld)
    If Len(f) = 0 Then f = "ECO_ACTUAL"
    PBECO = ToResult(Fetch("/api/xl/bdp?sec=" & Enc(EcoSec(indicator)) & "&fld=" & Enc(f) & Param("asof", DateArg(asOf))), False)
    Exit Function
Fail:
    PBECO = "#N/A PersonalBB: " & Err.Description
End Function

' Releases of an indicator, oldest first: date, UTC time, local time, period, survey, actual, prior, revised,
' surprise, standardised surprise, unit, survey source, relevance. The last row may be the next scheduled release.
Public Function PBECOH(ByVal indicator As Variant, Optional ByVal startDate As Variant, Optional ByVal endDate As Variant, _
                       Optional ByVal headers As Variant) As Variant
    On Error GoTo Fail
    PBECOH = ToResult(Fetch("/api/xl/bds?sec=" & Enc(EcoSec(indicator)) & "&fld=ECO_RELEASES" & Param("start", DateArg(startDate)) _
           & Param("end", DateArg(endDate)) & "&hdr=" & IIf(Flag(headers, True), "1", "0")), True)
    Exit Function
Fail:
    PBECOH = "#N/A PersonalBB: " & Err.Description
End Function

' Economic calendar of a country or region: "BR", "US", "ALL" (Brazil + US, the default), "GLOBAL", "EU", "UK", "JP"...
' Default window: 3 days back to 21 days ahead; endDate also takes "+30D". relevance: 1 to 4 (the minimum).
Public Function PBECOCAL(Optional ByVal region As Variant, Optional ByVal startDate As Variant, Optional ByVal endDate As Variant, _
                         Optional ByVal relevance As Variant, Optional ByVal headers As Variant) As Variant
    On Error GoTo Fail
    PBECOCAL = ToResult(Fetch("/api/xl/bds?sec=" & Enc(EcoSec(region)) & "&fld=ECO_CALENDAR" & Param("start", DateArg(startDate)) _
             & Param("end", DateArg(endDate)) & Param("relevance", ArgText(relevance)) & "&hdr=" & IIf(Flag(headers, True), "1", "0")), True)
    Exit Function
Fail:
    PBECOCAL = "#N/A PersonalBB: " & Err.Description
End Function

' Indicators of a country or region (the ids PBECO takes), with relevance, series and recorded releases.
Public Function PBECOLIST(Optional ByVal region As Variant, Optional ByVal relevance As Variant, Optional ByVal headers As Variant) As Variant
    On Error GoTo Fail
    PBECOLIST = ToResult(Fetch("/api/xl/bds?sec=" & Enc(EcoSec(region)) & "&fld=ECO_INDICATORS" & Param("relevance", ArgText(relevance)) _
              & "&hdr=" & IIf(Flag(headers, True), "1", "0")), True)
    Exit Function
Fail:
    PBECOLIST = "#N/A PersonalBB: " & Err.Description
End Function

' Economics datasets (WMA, ECFC, TRADE_HISTORY, WES_TABLE, FEDSENT, etc.).
' overrides: route parameters as "name=value&name=value"; view: one of the tables listed by PBFLDS.
Public Function PBECODATA(ByVal dataset As Variant, Optional ByVal overrides As Variant, Optional ByVal view As Variant, _
                          Optional ByVal headers As Variant) As Variant
    On Error GoTo Fail
    Dim f As String
    f = UCase$(ArgText(dataset))
    If Left$(f, 4) <> "ECO_" Then f = "ECO_" & f
    PBECODATA = ToResult(Fetch("/api/xl/bds?sec=ECO" & Extra(overrides) & Param("view", ArgText(view)) _
               & "&fld=" & Enc(f) & "&hdr=" & IIf(Flag(headers, True), "1", "0") & "&fmt=tsv"), True)
    Exit Function
Fail:
    PBECODATA = "#N/A PersonalBB: " & Err.Description
End Function

' Metadata of a macro series (SGS:433, FRED:CPIAUCSL, IPEA:..., IMF:..., DBN:...). fld: one or several of TITLE,
' SOURCE, UNIT, FREQ, SEASONAL_ADJ, LAST_OBS_DT, LAST_UPDATE, NEXT_RELEASE. Without fld: all eight, with a header row.
Public Function PBSERIES(ByVal series As Variant, Optional ByVal fld As Variant, Optional ByVal headers As Variant) As Variant
    On Error GoTo Fail
    Dim f As String, hdr As Boolean
    f = ArgText(fld)
    hdr = Flag(headers, Len(f) = 0)
    If Len(f) = 0 Then f = "TITLE,SOURCE,UNIT,FREQ,SEASONAL_ADJ,LAST_OBS_DT,LAST_UPDATE,NEXT_RELEASE"
    PBSERIES = ToResult(Fetch("/api/xl/bdp?sec=" & Enc(ArgText(series)) & "&fld=" & Enc(f) & "&hdr=" & IIf(hdr, "1", "0")), hdr)
    Exit Function
Fail:
    PBSERIES = "#N/A PersonalBB: " & Err.Description
End Function

' Macro: forget cached answers and recalculate every formula (Alt+F8 > PBRefresh).
Public Sub PBRefresh()
    Set mCache = Nothing
    Application.CalculateFull
End Sub


' ---------------------------------------------------------------- HTTP

Private Function Fetch(ByVal path As String) As String
    Dim url As String, hit As Variant, txt As String, http As Object
    url = "http://" & PBB_HOST & ":" & CStr(PBB_PORT) & path

    If CACHE_SECONDS > 0 Then
        If mCache Is Nothing Then Set mCache = CreateObject("Scripting.Dictionary")
        If mCache.Exists(url) Then
            hit = mCache(url)
            If (Now - hit(0)) * 86400# < CACHE_SECONDS Then
                Fetch = hit(1)
                Exit Function
            End If
        End If
    End If

    On Error Resume Next
    Set http = CreateObject("MSXML2.ServerXMLHTTP.6.0")
    If http Is Nothing Then Set http = CreateObject("WinHttp.WinHttpRequest.5.1")
    On Error GoTo Offline
    If http Is Nothing Then
        Fetch = "#N/A PersonalBB: no HTTP client (MSXML2.ServerXMLHTTP.6.0 / WinHttp.WinHttpRequest.5.1)"
        Exit Function
    End If

    http.setTimeouts T_RESOLVE, T_CONNECT, T_SEND, T_RECEIVE
    http.Open "GET", url, False
    http.setRequestHeader "Accept", "text/plain, text/tab-separated-values, */*"
    http.send
    If http.Status = 200 Then
        txt = http.responseText
        If CACHE_SECONDS > 0 And Left$(txt, 4) <> "#N/A" Then mCache(url) = Array(Now, txt)
    Else
        txt = "#N/A PersonalBB HTTP " & CStr(http.Status) & ": " & ErrText(http.responseText)
    End If
    Fetch = txt
    Exit Function

Offline:
    Fetch = "#N/A PersonalBB worker unreachable at " & PBB_HOST & ":" & CStr(PBB_PORT) & " (" & Trim$(Err.Description) & ")"
End Function

' Pull "error" out of a JSON error body; otherwise the first 200 characters.
Private Function ErrText(ByVal body As String) As String
    Dim p As Long, q As Long
    p = InStr(1, body, """error"": """)
    If p > 0 Then
        p = p + 10
        q = InStr(p, body, """")
        If q > p Then
            ErrText = Mid$(body, p, q - p)
            Exit Function
        End If
    End If
    ErrText = Left$(Replace(Replace(body, vbCr, " "), vbLf, " "), 200)
End Function


' ---------------------------------------------------------------- arguments

' Cell or literal -> trimmed text ("" when missing, empty or an error value).
Private Function ArgText(ByVal x As Variant) As String
    If IsMissing(x) Then Exit Function
    If IsObject(x) Then
        If TypeName(x) <> "Range" Then Exit Function
        x = x.Cells(1, 1).Value
    End If
    If IsEmpty(x) Or IsError(x) Or IsNull(x) Then Exit Function
    Select Case VarType(x)
        Case vbDouble, vbSingle, vbCurrency, vbDecimal
            ArgText = NumText(CDbl(x))
        Case Else
            ArgText = Trim$(CStr(x))
    End Select
End Function

' Dates as the worker reads them: an Excel date -> "yyyy-mm-dd"; 20240101 stays; text ("-1Y", "2024-01-01") as is.
Private Function DateArg(ByVal x As Variant) As String
    If IsMissing(x) Then Exit Function
    If IsObject(x) Then
        If TypeName(x) <> "Range" Then Exit Function
        x = x.Cells(1, 1).Value
    End If
    If IsEmpty(x) Or IsError(x) Or IsNull(x) Then Exit Function
    Select Case VarType(x)
        Case vbDate
            DateArg = Format$(x, "yyyy\-mm\-dd")
        Case vbDouble, vbSingle, vbInteger, vbLong, vbCurrency, vbDecimal
            If x >= 19000101 And x <= 99991231 Then
                DateArg = CStr(CLng(x))
            Else
                DateArg = Format$(CDate(x), "yyyy\-mm\-dd")
            End If
        Case Else
            DateArg = Trim$(CStr(x))
    End Select
End Function

' "BR:IPCA" -> "ECO:BR:IPCA"; "US" -> "ECO:US"; nothing -> "ECO:ALL"; "ECO:..." stays.
Private Function EcoSec(ByVal x As Variant) As String
    Dim s As String
    s = UCase$(ArgText(x))
    If Len(s) = 0 Then s = "ALL"
    If Left$(s, 4) <> "ECO:" Then s = "ECO:" & s
    EcoSec = s
End Function

Private Function Flag(ByVal x As Variant, ByVal dflt As Boolean) As Boolean
    Dim s As String
    Flag = dflt
    s = LCase$(ArgText(x))
    If Len(s) = 0 Then Exit Function
    Flag = Not (s = "0" Or s = "false" Or s = "falso" Or s = "no" Or s = "nao" Or s = "n")
End Function

Private Function Param(ByVal key As String, ByVal value As String) As String
    If Len(value) > 0 Then Param = "&" & key & "=" & Enc(value)
End Function

' "period=YTD&ref=2027" -> "&period=YTD&ref=2027" with each value URL-encoded.
Private Function Extra(ByVal overrides As Variant) As String
    Dim s As String, acc As String, parts() As String, i As Long, k As Long
    s = ArgText(overrides)
    If Len(s) = 0 Then Exit Function
    parts = Split(Replace(s, ";", "&"), "&")
    For i = LBound(parts) To UBound(parts)
        k = InStr(1, parts(i), "=")
        If k > 1 Then acc = acc & "&" & Enc(Trim$(Left$(parts(i), k - 1))) & "=" & Enc(Trim$(Mid$(parts(i), k + 1)))
    Next i
    Extra = acc
End Function

' A number typed in a cell -> text with a dot decimal, whatever the Windows locale.
Private Function NumText(ByVal d As Double) As String
    Dim t As String
    t = Trim$(Str$(d))                      ' Str$ always writes a dot decimal
    If Left$(t, 1) = "." Then t = "0" & t
    If Left$(t, 2) = "-." Then t = "-0" & Mid$(t, 2)
    NumText = t
End Function

' Percent-encode as UTF-8 (letters, digits and - _ . ~ : , stay as they are).
Private Function Enc(ByVal s As String) As String
    Dim i As Long, ch As String, code As Long, out As String
    For i = 1 To Len(s)
        ch = Mid$(s, i, 1)
        code = AscW(ch) And &HFFFF&
        If (code >= 48 And code <= 57) Or (code >= 65 And code <= 90) Or (code >= 97 And code <= 122) _
           Or ch = "-" Or ch = "_" Or ch = "." Or ch = "~" Or ch = ":" Or ch = "," Then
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


' ---------------------------------------------------------------- response -> cells

' Tab-separated text -> a scalar (one cell, unless asTable) or a 2-D array that spills.
Private Function ToResult(ByVal txt As String, ByVal asTable As Boolean) As Variant
    Dim lines() As String, cells() As String, out() As Variant
    Dim r As Long, c As Long, nr As Long, nc As Long

    txt = Replace(txt, vbCr, "")
    If Len(txt) = 0 Then
        ToResult = "#N/A PersonalBB: empty response"
        Exit Function
    End If
    If Left$(txt, 4) = "#N/A" And InStr(1, txt, vbLf) = 0 And InStr(1, txt, vbTab) = 0 Then
        ToResult = txt
        Exit Function
    End If

    lines = Split(txt, vbLf)
    nr = UBound(lines) - LBound(lines) + 1
    For r = 0 To nr - 1
        cells = Split(lines(r), vbTab)
        If UBound(cells) + 1 > nc Then nc = UBound(cells) + 1
    Next r
    If nc = 0 Then nc = 1

    If nr = 1 And nc = 1 And Not asTable Then
        ToResult = CellValue(lines(0))
        Exit Function
    End If

    ReDim out(0 To nr - 1, 0 To nc - 1)
    For r = 0 To nr - 1
        cells = Split(lines(r), vbTab)
        For c = 0 To nc - 1
            If c <= UBound(cells) Then
                out(r, c) = CellValue(cells(c))
            Else
                out(r, c) = ""
            End If
        Next c
    Next r
    ToResult = out
End Function

' "2024-01-02" -> date; "2024-01-02 09:30" -> date and time; "38.12" -> number (dot decimal, any locale);
' anything else stays text (UTC stamps such as 2024-01-02T12:30:00Z included).
Private Function CellValue(ByVal s As String) As Variant
    If Len(s) = 0 Then
        CellValue = ""
    ElseIf Len(s) = 10 And s Like "####-##-##" Then
        CellValue = DateSerial(CInt(Left$(s, 4)), CInt(Mid$(s, 6, 2)), CInt(Mid$(s, 9, 2)))
    ElseIf Len(s) = 16 And s Like "####-##-## ##:##" Then
        CellValue = DateSerial(CInt(Left$(s, 4)), CInt(Mid$(s, 6, 2)), CInt(Mid$(s, 9, 2))) _
                  + TimeSerial(CInt(Mid$(s, 12, 2)), CInt(Mid$(s, 15, 2)), 0)
    ElseIf IsNumText(s) Then
        CellValue = Val(s)
    Else
        CellValue = s
    End If
End Function

Private Function IsNumText(ByVal s As String) As Boolean
    Dim i As Long, ch As String, digits As Long, dots As Long, first As Long
    first = 1
    If Left$(s, 1) = "-" Then first = 2
    If first > Len(s) Then Exit Function
    For i = first To Len(s)
        ch = Mid$(s, i, 1)
        If ch = "." Then
            dots = dots + 1
            If dots > 1 Then Exit Function
        ElseIf ch >= "0" And ch <= "9" Then
            digits = digits + 1
        Else
            Exit Function
        End If
    Next i
    IsNumText = digits > 0
End Function
