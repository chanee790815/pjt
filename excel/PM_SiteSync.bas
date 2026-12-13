Attribute VB_Name = "PM_SiteSync"
Option Explicit
' ============================================================================
' PM_SiteSync - import the weekly report file downloaded from the PM site
' (pmteampjt26.streamlit.app > 06 weekly report > Excel download).
'
'  1) Merges the site's DB_PM weekly rows into this workbook's DB_PM weekly sheet
'     (site wins: same contract + same report Monday is overwritten; PM / status
'     follow the site when they differ). Existing PM_WebUI screens then show it.
'  2) Copies the 4 report tables into hidden DB_site* sheets.
'  3) Draws the site dashboard / weekly report on the visible sheet PM_site view.
'
' Run: Alt+F8 > PM_SiteImport  (or the button on the PM_site view sheet)
' This module does not change PM_WebUI.
' ============================================================================

Private Const SRC_COLS As Long = 11

Private Function uK(ByVal s As String) As String
    Dim i As Long, t As String
    i = 1
    Do While i <= Len(s)
        If Mid$(s, i, 1) = "~" And Mid$(s, i + 5, 1) = "~" Then
            t = t & ChrW(CLng("&H" & Mid$(s, i + 1, 4)))
            i = i + 6
        Else
            t = t & Mid$(s, i, 1)
            i = i + 1
        End If
    Loop
    uK = t
End Function

' ---- names -----------------------------------------------------------------
Private Function NmWeekly() As String: NmWeekly = uK("DB_PM~C8FC~~AC04~"): End Function
Private Function NmSrcStatus() As String: NmSrcStatus = uK("DB_PM~D604~~D669~"): End Function
Private Function NmSrcIssues() As String: NmSrcIssues = uK("DB_PM~C870~~CE58~"): End Function
Private Function NmSrcGates() As String: NmSrcGates = uK("DB_PM~AC8C~~C774~~D2B8~"): End Function
Private Function NmCopyWeekly() As String: NmCopyWeekly = uK("DB_~C0AC~~C774~~D2B8~~C8FC~~AC04~"): End Function
Private Function NmCopyStatus() As String: NmCopyStatus = uK("DB_~C0AC~~C774~~D2B8~~D604~~D669~"): End Function
Private Function NmCopyIssues() As String: NmCopyIssues = uK("DB_~C0AC~~C774~~D2B8~~C870~~CE58~"): End Function
Private Function NmCopyGates() As String: NmCopyGates = uK("DB_~C0AC~~C774~~D2B8~~AC8C~~C774~~D2B8~"): End Function
Private Function NmCopyInfo() As String: NmCopyInfo = uK("DB_~C0AC~~C774~~D2B8~~C815~~BCF4~"): End Function
Private Function NmView() As String: NmView = uK("PM_~C0AC~~C774~~D2B8~~C7A5~~D45C~"): End Function

' ---- small helpers -----------------------------------------------------------
Private Function HasSheet(ByVal wb As Workbook, ByVal nm As String) As Boolean
    Dim w As Worksheet
    On Error Resume Next
    Set w = wb.Worksheets(nm)
    HasSheet = Not (w Is Nothing)
    On Error GoTo 0
End Function

Private Function SheetOrNew(ByVal nm As String, ByVal hidden As Boolean) As Worksheet
    Dim w As Worksheet
    If HasSheet(ThisWorkbook, nm) Then
        Set w = ThisWorkbook.Worksheets(nm)
    Else
        Set w = ThisWorkbook.Worksheets.Add(After:=ThisWorkbook.Worksheets(ThisWorkbook.Worksheets.Count))
        w.Name = nm
    End If
    If hidden Then
        w.Visible = xlSheetHidden
    Else
        w.Visible = xlSheetVisible
    End If
    Set SheetOrNew = w
End Function

' last row with a value in column c (scans the used range; does not rely on End(xlUp))
Private Function LastRowK(ByVal w As Worksheet, ByVal c As Long) As Long
    Dim ur As Range, r As Long, v As Variant
    Set ur = w.UsedRange
    r = ur.Row + ur.Rows.Count - 1
    If r < 1 Then LastRowK = 1: Exit Function
    If r = 1 Then LastRowK = 1: Exit Function
    v = w.Range(w.Cells(1, c), w.Cells(r, c)).Value2
    Do While r > 1
        If HasV(v(r, 1)) Then Exit Do
        r = r - 1
    Loop
    LastRowK = r
End Function

' last column with a value in row 1
Private Function LastColK(ByVal w As Worksheet) As Long
    Dim ur As Range, c As Long, v As Variant
    Set ur = w.UsedRange
    c = ur.Column + ur.Columns.Count - 1
    If c <= 1 Then LastColK = 1: Exit Function
    v = w.Range(w.Cells(1, 1), w.Cells(1, c)).Value2
    Do While c > 1
        If HasV(v(1, c)) Then Exit Do
        c = c - 1
    Loop
    LastColK = c
End Function

Private Function KeyK(ByVal v As Variant) As String
    If IsError(v) Or IsNull(v) Or IsEmpty(v) Then Exit Function
    KeyK = UCase$(Trim$(Replace(CStr(v), ChrW(160), " ")))
End Function

Private Function HasV(ByVal v As Variant) As Boolean
    If IsError(v) Or IsNull(v) Or IsEmpty(v) Then Exit Function
    HasV = Len(Trim$(CStr(v))) > 0
End Function

Private Function DayK(ByVal v As Variant) As Long
    On Error GoTo Bad
    If IsError(v) Or IsNull(v) Or IsEmpty(v) Then Exit Function
    If VarType(v) = vbString Then
        If Len(Trim$(v)) = 0 Then Exit Function
        If IsNumeric(v) Then
            DayK = CLng(Int(CDbl(v)))
        ElseIf IsDate(v) Then
            DayK = CLng(Int(CDbl(CDate(v))))
        End If
    ElseIf IsNumeric(v) Then
        DayK = CLng(Int(CDbl(v)))
    ElseIf IsDate(v) Then
        DayK = CLng(Int(CDbl(CDate(v))))
    End If
    Exit Function
Bad:
    DayK = 0
End Function

' Excel status words -> site words (for comparing only)
Private Function StateAsSite(ByVal v As Variant) As String
    Dim s As String
    s = Trim$(CStr(IIf(HasV(v), v, "")))
    Select Case s
        Case uK("~BBF8~~D655~~C778~"), uK("~C778~~C218~~C778~~ACC4~ ~D655~~C778~"): StateAsSite = uK("~C9C4~~D589~")
        Case uK("~AD00~~B9AC~~C885~~B8CC~"): StateAsSite = uK("~C900~~ACF5~")
        Case Else: StateAsSite = s
    End Select
End Function

' site status -> word written to Excel (Excel has no separate end-of-management state)
Private Function StateForExcel(ByVal v As Variant) As String
    Dim s As String
    s = Trim$(CStr(IIf(HasV(v), v, "")))
    If s = uK("~AD00~~B9AC~~C885~~B8CC~") Then s = uK("~C900~~ACF5~")
    StateForExcel = s
End Function

' write text so Excel never parses it ("-abc", "1/2", "00123" stay text)
Private Sub PutText(ByVal r As Range, ByVal v As Variant)
    If HasV(v) Then
        r.Value2 = "'" & CStr(v)
    Else
        r.ClearContents
    End If
End Sub

' Collection used as a key -> row index (works in Excel and LibreOffice)
Private Function IdxGet(ByVal c As Collection, ByVal key As String) As Long
    On Error Resume Next
    IdxGet = c("k" & key)
    If Err.Number <> 0 Then IdxGet = 0
    Err.Clear
End Function

Private Sub IdxPut(ByVal c As Collection, ByVal key As String, ByVal v As Long)
    If IdxGet(c, key) = 0 Then c.Add v, "k" & key
End Sub

Private Function FindCol(ByVal a As Variant, ByVal nm As String) As Long
    Dim j As Long
    For j = LBound(a, 2) To UBound(a, 2)
        If Trim$(CStr(IIf(IsError(a(1, j)), "", a(1, j)))) = nm Then FindCol = j: Exit Function
    Next j
End Function

Private Function TableValues(ByVal w As Worksheet) As Variant
    Dim lr As Long, lc As Long
    lr = LastRowK(w, 1)
    lc = LastColK(w)
    If lr < 1 Or lc < 1 Then Exit Function
    If lr = 1 And lc = 1 Then
        Dim one(1 To 1, 1 To 1) As Variant
        one(1, 1) = w.Cells(1, 1).Value2
        TableValues = one
    Else
        TableValues = w.Range(w.Cells(1, 1), w.Cells(lr, lc)).Value2
    End If
End Function

' ---- Excel -> site: copy only non-management columns ------------------------
Private Function NmSend() As String
    NmSend = uK("PM_~C0AC~~C774~~D2B8~~BCF4~~B0B4~~AE30~")
End Function

Private Function SendCols() As Variant
    SendCols = Array(uK("~ACC4~~C57D~~BC88~~D638~"), uK("~ACC4~~C57D~~BA85~"), uK("~AD6C~~BD84~"), uK("~B2F4~~B2F9~ PM"), uK("~AD00~~B9AC~~C0C1~~D0DC~"), uK("~C900~~ACF5~~C608~~C815~~C77C~"), uK("~C778~~C218~~C778~~ACC4~ ~D655~~C778~"))
End Function

' ---- public entry points -----------------------------------------------------
' newest site weekly-report file (PM*.xlsx) in a folder, by file time; "" if none
Private Function NewestSiteFile(ByVal folder As String) As String
    Dim f As String, best As String, bestT As Date, t As Date
    If Len(folder) = 0 Then Exit Function
    If Right$(folder, 1) <> Application.PathSeparator Then folder = folder & Application.PathSeparator
    On Error Resume Next
    f = Dir$(folder & "PM*.xlsx")
    Do While Len(f) > 0
        If InStr(1, f, uK("~C8FC~~AC04~~BCF4~~ACE0~"), vbTextCompare) > 0 And Left$(f, 2) <> "~$" Then
            t = FileDateTime(folder & f)
            If Len(best) = 0 Or t > bestT Then best = folder & f: bestT = t
        End If
        f = Dir$()
    Loop
    NewestSiteFile = best
End Function

Private Function BackDbFolder() As String
    BackDbFolder = ThisWorkbook.Path & Application.PathSeparator & "01.BackDB"
End Function

' 01.BackDB first (same place as the SAP files); if nothing there, ask for the file
Public Sub PM_SiteImport()
    Dim f As Variant, p As String, ans As VbMsgBoxResult
    p = NewestSiteFile(BackDbFolder())
    If Len(p) > 0 Then
        ans = MsgBox(uK("01.BackDB~C758~ ~CD5C~~C2E0~ ~C0AC~~C774~~D2B8~ ~D30C~~C77C~~C744~ ~BC18~~C601~~D569~~B2C8~~B2E4~.") & vbLf & vbLf & Mid$(p, InStrRev(p, Application.PathSeparator) + 1) & _
                  vbLf & uK("(~C800~~C7A5~ ~C2DC~~AC01~ ") & Format$(FileDateTime(p), "yyyy-mm-dd hh:mm") & ")" & vbLf & vbLf & _
                  uK("[~C608~] ~C774~ ~D30C~~C77C~ ~BC18~~C601~   [~C544~~B2C8~~C694~] ~B2E4~~B978~ ~D30C~~C77C~ ~ACE0~~B974~~AE30~"), vbYesNoCancel + vbQuestion, uK("~C0AC~~C774~~D2B8~ ~B370~~C774~~D130~ ~BD88~~B7EC~~C624~~AE30~"))
        If ans = vbCancel Then Exit Sub
        If ans = vbYes Then PM_SiteImportFrom p, True: Exit Sub
    End If
    f = Application.GetOpenFilename("Excel (*.xlsx), *.xlsx", , uK("~C0AC~~C774~~D2B8~~C5D0~~C11C~ ~B0B4~~B824~~BC1B~~C740~ ~C8FC~~AC04~~BCF4~~ACE0~ ~D30C~~C77C~ ~C120~~D0DD~ (PM~D300~_~C8FC~~AC04~~BCF4~~ACE0~_YYYYMMDD.xlsx)"))
    If VarType(f) = vbBoolean Then Exit Sub
    PM_SiteImportFrom CStr(f), True
End Sub

' first contract date per contract no. from DB_OrderBacklog (SAP order backlog)
Private Function ContractDates() As Collection
    Dim c As New Collection, a As Variant, i As Long, kc As Long, dc As Long, k As String, d As Double, old As Double
    Set ContractDates = c
    If Not HasSheet(ThisWorkbook, "DB_OrderBacklog") Then Exit Function
    a = TableValues(ThisWorkbook.Worksheets("DB_OrderBacklog"))
    If Not IsArray(a) Then Exit Function
    kc = FindCol(a, uK("~ACC4~~C57D~~BC88~~D638~")): dc = FindCol(a, uK("~CD5C~~CD08~~ACC4~~C57D~~C77C~"))
    If kc = 0 Or dc = 0 Then Exit Function
    For i = 2 To UBound(a, 1)
        If HasV(a(i, kc)) And Not IsError(a(i, dc)) Then
            If IsNumeric(a(i, dc)) Then
                d = CDbl(a(i, dc))
            ElseIf IsDate(a(i, dc)) Then
                d = CDbl(CDate(a(i, dc)))
            Else
                d = 0
            End If
            If d > 0 Then
                k = Trim$(CStr(a(i, kc)))
                old = IdxGet(c, k)
                If old = 0 Or d < old Then
                    If old <> 0 Then c.Remove "k" & k
                    IdxPut c, k, d
                End If
            End If
        End If
    Next i
End Function

Public Sub PM_SiteCopy()
    Dim src As Variant, cols As Variant, idx() As Long, out() As Variant
    Dim w As Worksheet, i As Long, j As Long, n As Long, nr As Long, kind As Long, cd As Collection, nc As Long, dv As Double
    On Error GoTo Fail
    Set cd = ContractDates()
    If Not HasSheet(ThisWorkbook, uK("DB_~D1B5~~D569~")) Then Err.Raise 5, , uK("DB_~D1B5~~D569~ ~C2DC~~D2B8~~AC00~ ~C5C6~~C2B5~~B2C8~~B2E4~.")
    src = TableValues(ThisWorkbook.Worksheets(uK("DB_~D1B5~~D569~")))
    If Not IsArray(src) Then Err.Raise 5, , uK("DB_~D1B5~~D569~~C774~ ~BE44~~C5B4~ ~C788~~C2B5~~B2C8~~B2E4~.")
    cols = SendCols()
    ReDim idx(0 To UBound(cols))
    For j = 0 To UBound(cols)
        idx(j) = FindCol(src, CStr(cols(j)))
        If idx(j) = 0 Then Err.Raise 5, , uK("DB_~D1B5~~D569~~C5D0~ '") & cols(j) & uK("' ~CE78~~C774~ ~C5C6~~C2B5~~B2C8~~B2E4~.")
    Next j
    kind = idx(2)
    For i = 2 To UBound(src, 1)
        If HasV(src(i, idx(0))) And Trim$(CStr(src(i, kind))) = uK("~C9C4~~D589~~B9E4~~CD9C~") Then nr = nr + 1
    Next i
    nc = UBound(cols) + 2
    ReDim out(1 To nr + 1, 1 To nc)
    For j = 0 To UBound(cols): out(1, j + 1) = cols(j): Next j
    out(1, nc) = uK("~ACC4~~C57D~~C77C~")
    n = 1
    For i = 2 To UBound(src, 1)
        If HasV(src(i, idx(0))) And Trim$(CStr(src(i, kind))) = uK("~C9C4~~D589~~B9E4~~CD9C~") Then
            n = n + 1
            For j = 0 To UBound(cols)
                out(n, j + 1) = src(i, idx(j))
                If IsError(out(n, j + 1)) Then out(n, j + 1) = ""
            Next j
            If VarType(out(n, 6)) = vbDouble Then out(n, 6) = Format$(CDate(out(n, 6)), "yyyy-mm-dd")
            If VarType(out(n, 6)) = vbDate Then out(n, 6) = Format$(out(n, 6), "yyyy-mm-dd")
            dv = IdxGet(cd, Trim$(CStr(src(i, idx(0)))))
            If dv > 0 Then out(n, nc) = Format$(CDate(dv), "yyyy-mm-dd") Else out(n, nc) = ""
        End If
    Next i
    Set w = SheetOrNew(NmSend(), False)
    w.Cells.Clear
    w.Cells(1, 1).Value2 = uK("'~C0AC~~C774~~D2B8~~B85C~ ~BCF4~~B0BC~ ~B0B4~~C6A9~ (~ACBD~~C601~~C815~~BCF4~ ~C81C~~C678~: ~AE08~~C561~~00B7~~C6D0~~AC00~~00B7~~B9E4~~CD9C~~00B7~~CCAD~~AD6C~~00B7~~C218~~AE08~~00B7~~C2E4~~D589~~C608~~C0B0~~00B7~~C190~~C775~~C740~ ~B4E4~~C5B4~~AC00~~C9C0~ ~C54A~~C2B5~~B2C8~~B2E4~)")
    w.Cells(1, 1).Font.Bold = True
    w.Cells(2, 1).Value2 = uK("'~BCF5~~C0AC~~B418~~C5B4~ ~C788~~C2B5~~B2C8~~B2E4~ ~2192~ ~C0AC~~C774~~D2B8~ 04 DB ~AD00~~B9AC~ ~2192~ ~C5D1~~C140~ ~B3D9~~AE30~~D654~ ~2192~ ~BD99~~C5EC~~B123~~AE30~ ~CE78~~C5D0~ Ctrl+V")
    w.Cells(2, 1).Font.Color = RGB(23, 111, 124)
    w.Range(w.Cells(4, 1), w.Cells(4 + nr, nc)).NumberFormat = "@"
    w.Range(w.Cells(4, 1), w.Cells(4 + nr, nc)).Value2 = out
    w.Rows(4).Font.Bold = True
    w.Columns("A:H").ColumnWidth = 14
    w.Columns("B").ColumnWidth = 40
    w.Activate
    w.Range(w.Cells(4, 1), w.Cells(4 + nr, nc)).Copy
    MsgBox uK("~ACC4~~C57D~ ") & nr & uK("~AC74~~C744~ ~BCF5~~C0AC~~D588~~C2B5~~B2C8~~B2E4~.") & vbLf & vbLf & _
           uK("~C0AC~~C774~~D2B8~ 04 DB ~AD00~~B9AC~ ~2192~ ~C5D1~~C140~ ~B3D9~~AE30~~D654~ ~2192~ ~BD99~~C5EC~~B123~~AE30~ ~CE78~~C5D0~ Ctrl+V ~D558~~C138~~C694~.") & vbLf & _
           uK("~BCF4~~B0B4~~B294~ ~CE78~: ~ACC4~~C57D~~BC88~~D638~ ~00B7~ ~ACC4~~C57D~~BA85~ ~00B7~ ~AD6C~~BD84~ ~00B7~ ~B2F4~~B2F9~ PM ~00B7~ ~AD00~~B9AC~~C0C1~~D0DC~ ~00B7~ ~C900~~ACF5~~C608~~C815~~C77C~ ~00B7~ ~C778~~C218~~C778~~ACC4~ ~D655~~C778~ ~00B7~ ~ACC4~~C57D~~C77C~"), vbInformation, uK("~C0AC~~C774~~D2B8~~B85C~ ~BCF4~~B0B4~~AE30~")
    Exit Sub
Fail:
    MsgBox uK("~C0AC~~C774~~D2B8~~B85C~ ~BCF4~~B0B4~~AE30~ ~C2E4~~D328~: ") & Err.Description, vbExclamation
End Sub

Public Sub PM_SiteView()
    Dim oldSU As Boolean
    If Not HasSheet(ThisWorkbook, NmCopyWeekly()) Then
        MsgBox uK("~C544~~C9C1~ ~BD88~~B7EC~~C628~ ~C0AC~~C774~~D2B8~ ~B370~~C774~~D130~~AC00~ ~C5C6~~C2B5~~B2C8~~B2E4~. PM_SiteImport ~B85C~ ~D30C~~C77C~~C744~ ~BA3C~~C800~ ~BD88~~B7EC~~C624~~C138~~C694~."), vbInformation
        Exit Sub
    End If
    oldSU = Application.ScreenUpdating
    Application.ScreenUpdating = False
    BuildView
    Application.ScreenUpdating = oldSU
    ThisWorkbook.Worksheets(NmView()).Activate
End Sub

Public Sub PM_SiteBackToMain()
    On Error Resume Next
    Application.Run "'" & Replace(ThisWorkbook.Name, "'", "''") & "'!PM_WebUI.PM_Home"
    If Err.Number <> 0 Then
        Err.Clear
        ThisWorkbook.Worksheets("MAIN").Activate
    End If
End Sub

Public Function PM_SiteImportFrom(ByVal path As String, Optional ByVal showMsg As Boolean = False) As String
    Dim src As Workbook, oldEv As Boolean, oldSU As Boolean, msg As String, ok As Boolean
    oldEv = Application.EnableEvents: oldSU = Application.ScreenUpdating
    On Error GoTo Fail
    Application.EnableEvents = False
    Application.ScreenUpdating = False
    Set src = Workbooks.Open(Filename:=path, ReadOnly:=True, UpdateLinks:=0)
    If Not HasSheet(src, NmWeekly()) Then Err.Raise vbObjectError + 513, , uK("~C0AC~~C774~~D2B8~ ~C8FC~~AC04~~BCF4~~ACE0~ ~D30C~~C77C~~C774~ ~C544~~B2D9~~B2C8~~B2E4~ (DB_PM~C8FC~~AC04~ ~C2DC~~D2B8~~AC00~ ~C5C6~~C2B5~~B2C8~~B2E4~).")
    If Not HasSheet(ThisWorkbook, NmWeekly()) Then Err.Raise vbObjectError + 514, , uK("~C774~ ~D30C~~C77C~~C5D0~ DB_PM~C8FC~~AC04~ ~C2DC~~D2B8~~AC00~ ~C5C6~~C2B5~~B2C8~~B2E4~.")
    msg = MergeWeekly(src.Worksheets(NmWeekly()))
    CopyTable src, NmWeekly(), NmCopyWeekly()
    CopyTable src, NmSrcStatus(), NmCopyStatus()
    CopyTable src, NmSrcIssues(), NmCopyIssues()
    CopyTable src, NmSrcGates(), NmCopyGates()
    CopyTable src, uK("~C815~~BCF4~"), NmCopyInfo()
    With ThisWorkbook.Worksheets(NmCopyInfo())
        .Cells(6, 1).Value2 = uK("~BD88~~B7EC~~C628~ ~D30C~~C77C~")
        .Cells(6, 2).Value2 = "'" & src.Name
        .Cells(7, 1).Value2 = uK("~BD88~~B7EC~~C628~ ~C2DC~~AC01~")
        .Cells(7, 2).Value2 = "'" & Format$(Now, "yyyy-mm-dd hh:mm")
    End With
    src.Close SaveChanges:=False
    Set src = Nothing
    BuildView
    ok = True
    GoTo Finish
Fail:
    msg = "ERROR: " & Err.Description
    Resume Finish
Finish:
    On Error Resume Next
    If Not src Is Nothing Then src.Close SaveChanges:=False
    Application.EnableEvents = oldEv
    Application.ScreenUpdating = oldSU
    If ok Then ThisWorkbook.Worksheets(NmView()).Activate
    PM_SiteImportFrom = msg
    If showMsg Then
        If ok Then
            MsgBox msg, vbInformation, uK("~C0AC~~C774~~D2B8~ ~B370~~C774~~D130~ ~BD88~~B7EC~~C624~~AE30~")
        Else
            MsgBox uK("~BD88~~B7EC~~C624~~AE30~~B97C~ ~BA48~~CDC4~~C2B5~~B2C8~~B2E4~.") & vbCrLf & msg, vbExclamation, uK("~C0AC~~C774~~D2B8~ ~B370~~C774~~D130~ ~BD88~~B7EC~~C624~~AE30~")
        End If
    End If
End Function

' ---- 1) merge into DB_PM weekly ---------------------------------------------
Private Function MergeWeekly(ByVal s As Worksheet) As String
    Dim a As Variant, h As Worksheet, lr As Long, hb As Variant, idx As Collection
    Dim i As Long, j As Long, r As Long, id As String, dy As Long, key As String, written As Boolean
    Dim nNew As Long, nUpd As Long, nPM As Long, nSt As Long, nSkip As Long, pm As String, stt As String, cur As String
    Dim isNew As Boolean, stamp As String, rptDay As Long
    a = TableValues(s)
    If IsEmpty(a) Then Err.Raise vbObjectError + 515, , uK("~C0AC~~C774~~D2B8~ ~D30C~~C77C~~C758~ DB_PM~C8FC~~AC04~~C774~ ~BE44~~C5B4~ ~C788~~C2B5~~B2C8~~B2E4~.")
    If UBound(a, 2) < SRC_COLS Then Err.Raise vbObjectError + 516, , uK("~C0AC~~C774~~D2B8~ ~D30C~~C77C~ DB_PM~C8FC~~AC04~ ~CE78~ ~C218~~AC00~ ~B9DE~~C9C0~ ~C54A~~C2B5~~B2C8~~B2E4~.")
    If Trim$(CStr(a(1, 1))) <> uK("~ACC4~~C57D~~BC88~~D638~") Or Trim$(CStr(a(1, 3))) <> uK("~BCF4~~ACE0~~C77C~") Or Trim$(CStr(a(1, 6))) <> uK("~C2E4~~C81C~ ~ACF5~~C815~~B960~") Then
        Err.Raise vbObjectError + 517, , uK("~C0AC~~C774~~D2B8~ ~D30C~~C77C~ DB_PM~C8FC~~AC04~ ~BA38~~B9AC~~AE00~~C774~ ~B2E4~~B985~~B2C8~~B2E4~ (~ACC4~~C57D~~BC88~~D638~ / ~BCF4~~ACE0~~C77C~ / ~C2E4~~C81C~ ~ACF5~~C815~~B960~).")
    End If
    Set h = ThisWorkbook.Worksheets(NmWeekly())
    lr = LastRowK(h, 1)
    Set idx = New Collection
    If lr >= 2 Then
        hb = h.Range("A1:C" & lr).Value2
        For r = 2 To lr
            key = KeyK(hb(r, 1)) & "|" & CStr(DayK(hb(r, 3)))
            If Len(KeyK(hb(r, 1))) > 0 Then
                IdxPut idx, key, r
            End If
        Next r
    End If
    stamp = Format$(Now, "yyyy-mm-dd hh:mm:ss")
    For i = 2 To UBound(a, 1)
        id = KeyK(a(i, 1)): dy = DayK(a(i, 3))
        If Len(id) = 0 Or dy = 0 Then GoTo NextRow
        rptDay = dy
        written = HasV(a(i, 6)) Or HasV(a(i, 7)) Or HasV(a(i, 8)) Or HasV(a(i, 9)) Or HasV(a(i, 10))
        key = id & "|" & CStr(dy)
        isNew = (IdxGet(idx, key) = 0)
        If isNew Then
            If Not written Then nSkip = nSkip + 1: GoTo NextRow
            lr = lr + 1: r = lr
            PutText h.Cells(r, 1), a(i, 1)
            h.Cells(r, 3).Value2 = dy
            If lr > 2 Then h.Cells(r, 3).NumberFormat = h.Cells(2, 3).NumberFormat Else h.Cells(r, 3).NumberFormat = "yyyy-mm-dd"
            IdxPut idx, key, r
            nNew = nNew + 1
        Else
            r = IdxGet(idx, key)
        End If
        If Not HasV(h.Cells(r, 2).Value2) Then PutText h.Cells(r, 2), a(i, 2)
        pm = Trim$(CStr(IIf(HasV(a(i, 4)), a(i, 4), "")))
        If Len(pm) > 0 Then
            cur = CStr(IIf(HasV(h.Cells(r, 4).Value2), h.Cells(r, 4).Value2, ""))
            If InStr(1, cur, pm, vbTextCompare) = 0 Then
                PutText h.Cells(r, 4), pm
                If Not isNew Then nPM = nPM + 1
            End If
        End If
        stt = StateForExcel(a(i, 5))
        If Len(stt) > 0 Then
            If StateAsSite(h.Cells(r, 5).Value2) <> StateAsSite(stt) Then
                PutText h.Cells(r, 5), stt
                If Not isNew Then nSt = nSt + 1
            End If
        End If
        If written Then
            If HasV(a(i, 6)) Then
                h.Cells(r, 6).Value2 = CDbl(a(i, 6))
                h.Cells(r, 6).NumberFormat = "0%"
            Else
                h.Cells(r, 6).ClearContents
            End If
            For j = 7 To 10
                PutText h.Cells(r, j), a(i, j)
            Next j
            If DayK(a(i, 11)) > 0 Then
                h.Cells(r, 11).Value2 = DayK(a(i, 11))
                h.Cells(r, 11).NumberFormat = "yyyy-mm-dd"
            End If
            h.Cells(r, 13).Value2 = "'" & stamp
            If Not isNew Then nUpd = nUpd + 1
        End If
NextRow:
    Next i
    MergeWeekly = uK("~BCF4~~ACE0~ ~C8FC~ ") & Format$(CDate(rptDay), "yyyy-mm-dd") & vbCrLf & _
        uK("DB_PM~C8FC~~AC04~: ~C0C8~ ~BCF4~~ACE0~ ") & nNew & uK("~AC74~ ~00B7~ ~B36E~~C5B4~~C4F4~ ~BCF4~~ACE0~ ") & nUpd & uK("~AC74~") & vbCrLf & _
        uK("~B2F4~~B2F9~ PM ~BC14~~B01C~ ") & nPM & uK("~AC74~ ~00B7~ ~AD00~~B9AC~~C0C1~~D0DC~ ~BC14~~B01C~ ") & nSt & uK("~AC74~") & vbCrLf & _
        uK("~C0AC~~C774~~D2B8~ ~BBF8~~C791~~C131~ ~00B7~ ~C5D1~~C140~~C5D0~~B3C4~ ~C5C6~~C74C~(~AC74~~B108~~B700~) ") & nSkip & uK("~AC74~") & vbCrLf & vbCrLf & _
        uK("02 ~C9C4~~CC99~~D604~~D669~ ~00B7~ 03 ~C0C1~~C138~~AD00~~B9AC~~B294~ ~D654~~BA74~~C744~ ~B2E4~~C2DC~ ~C5F4~~BA74~ ~BC18~~C601~~B429~~B2C8~~B2E4~.")
End Function

' ---- 2) copy report tables (values only, no clipboard) -----------------------
Private Function ColKind(ByVal header As Variant) As String
    Select Case Trim$(CStr(IIf(IsError(header), "", header)))
        Case uK("~BCF4~~ACE0~~C77C~"), uK("~C900~~ACF5~~C608~~C815~~C77C~"), uK("~ACC4~~C57D~ ~C900~~ACF5~"), uK("~C608~~C0C1~ ~C900~~ACF5~"), uK("~B2E4~~C74C~ ~C77C~~C790~"), uK("~AE30~~D55C~"), uK("~C608~~C0C1~")
            ColKind = "date"
        Case uK("~C2E4~~C81C~ ~ACF5~~C815~~B960~")
            ColKind = "pct"
        Case uK("~C900~~ACF5~ ~C5EC~~C720~(~C77C~)"), uK("~BE68~~AC15~"), uK("~B178~~B791~")
            ColKind = "num"
        Case Else
            ColKind = "text"
    End Select
End Function

' writes a 2-D array at (r, c); formats each column before writing so text is never re-parsed
Private Sub PutArray(ByVal w As Worksheet, ByVal r As Long, ByVal c As Long, ByVal a As Variant)
    Dim nr As Long, nc As Long, i As Long, j As Long, body As Range, v As Variant
    If Not IsArray(a) Then Exit Sub
    nr = UBound(a, 1) - LBound(a, 1) + 1
    nc = UBound(a, 2) - LBound(a, 2) + 1
    w.Range(w.Cells(r, c), w.Cells(r, c + nc - 1)).NumberFormat = "@"
    If nr > 1 Then
        For j = 1 To nc
            Set body = w.Range(w.Cells(r + 1, c + j - 1), w.Cells(r + nr - 1, c + j - 1))
            Select Case ColKind(a(LBound(a, 1), LBound(a, 2) + j - 1))
                Case "date"
                    body.NumberFormat = "yyyy-mm-dd"
                    For i = LBound(a, 1) + 1 To UBound(a, 1)
                        v = a(i, LBound(a, 2) + j - 1)
                        If VarType(v) = vbString Then
                            If Len(v) >= 10 Then If IsDate(Left$(v, 10)) Then a(i, LBound(a, 2) + j - 1) = CDbl(CDate(Left$(v, 10)))
                        End If
                    Next i
                Case "pct": body.NumberFormat = "0%"
                Case "num": body.NumberFormat = "General"
                Case Else: body.NumberFormat = "@"
            End Select
        Next j
    End If
    w.Range(w.Cells(r, c), w.Cells(r + nr - 1, c + nc - 1)).Value2 = a
End Sub

Private Sub CopyTable(ByVal src As Workbook, ByVal srcName As String, ByVal dstName As String)
    Dim d As Worksheet
    Set d = SheetOrNew(dstName, True)
    d.Cells.Clear
    If Not HasSheet(src, srcName) Then Exit Sub
    PutArray d, 1, 1, TableValues(src.Worksheets(srcName))
End Sub

' ---- 3) view sheet -------------------------------------------------------------
Private Sub Band(ByVal w As Worksheet, ByVal r As Long, ByVal lastCol As Long, ByVal title As String, ByVal note As String)
    With w.Range(w.Cells(r, 2), w.Cells(r, lastCol))
        .Merge
        .Value2 = "'" & title & IIf(Len(note) > 0, "   |   " & note, "")
        .Interior.Color = RGB(17, 43, 62)
        .Font.Color = vbWhite
        .Font.Bold = True
        .Font.Size = 11
        .Font.Name = "Malgun Gothic"
        .IndentLevel = 1
        .VerticalAlignment = xlCenter
    End With
    w.Rows(r).RowHeight = 22
End Sub

Private Sub Tile(ByVal w As Worksheet, ByVal r As Long, ByVal c As Long, ByVal label As String, ByVal v As Variant, ByVal unitText As String, ByVal main As Boolean, ByVal tone As Long)
    Dim rg As Range
    Set rg = w.Range(w.Cells(r, c), w.Cells(r + 1, c + 1))
    rg.Interior.Color = IIf(main, RGB(23, 111, 124), vbWhite)
    rg.Borders.LineStyle = xlNone
    With rg.Borders(xlEdgeTop): .LineStyle = xlContinuous: .Color = RGB(231, 238, 241): End With
    With rg.Borders(xlEdgeBottom): .LineStyle = xlContinuous: .Color = RGB(231, 238, 241): End With
    With rg.Borders(xlEdgeLeft): .LineStyle = xlContinuous: .Color = RGB(231, 238, 241): End With
    With rg.Borders(xlEdgeRight): .LineStyle = xlContinuous: .Color = RGB(231, 238, 241): End With
    With w.Range(w.Cells(r, c), w.Cells(r, c + 1))
        .Merge
        .Value2 = "'" & label
        .Font.Size = 9
        .Font.Color = IIf(main, RGB(213, 235, 239), RGB(109, 130, 145))
        .IndentLevel = 1
    End With
    With w.Range(w.Cells(r + 1, c), w.Cells(r + 1, c + 1))
        .Merge
        .Value2 = "'" & CStr(v) & " " & unitText
        .Font.Size = 18
        .Font.Bold = True
        .IndentLevel = 1
        If main Then
            .Font.Color = vbWhite
        ElseIf tone <> 0 Then
            .Font.Color = tone
        Else
            .Font.Color = RGB(17, 43, 62)
        End If
    End With
End Sub

Private Function PasteTable(ByVal w As Worksheet, ByVal r As Long, ByVal srcName As String, ByVal emptyText As String, Optional ByVal markMissing As Boolean = False) As Long
    Dim a As Variant, nr As Long, nc As Long, i As Long
    a = TableValues(ThisWorkbook.Worksheets(srcName))
    If IsArray(a) Then nr = UBound(a, 1): nc = UBound(a, 2)
    If nr < 2 Then
        w.Cells(r, 2).Value2 = "'" & emptyText
        w.Cells(r, 2).Font.Color = RGB(109, 130, 145)
        PasteTable = r + 2
        Exit Function
    End If
    PutArray w, r, 2, a
    With w.Range(w.Cells(r, 2), w.Cells(r + nr - 1, nc + 1))
        .Interior.Color = vbWhite
        .Font.Name = "Malgun Gothic"
        .Font.Size = 10
        .WrapText = True
        .VerticalAlignment = xlTop
        .Borders(xlInsideHorizontal).LineStyle = xlContinuous
        .Borders(xlInsideHorizontal).Color = RGB(231, 238, 241)
        .Borders(xlEdgeBottom).LineStyle = xlContinuous
        .Borders(xlEdgeBottom).Color = RGB(214, 230, 235)
    End With
    With w.Range(w.Cells(r, 2), w.Cells(r, nc + 1))
        .Interior.Color = RGB(231, 238, 241)
        .Font.Color = RGB(32, 59, 76)
        .Font.Bold = True
        .HorizontalAlignment = xlCenter
        .VerticalAlignment = xlCenter
    End With
    w.Rows(r).RowHeight = 20
    If markMissing And nc >= 10 Then
        For i = 2 To nr
            If Not (HasV(a(i, 6)) Or HasV(a(i, 7)) Or HasV(a(i, 8)) Or HasV(a(i, 9)) Or HasV(a(i, 10))) Then
                w.Range(w.Cells(r + i - 1, 2), w.Cells(r + i - 1, nc + 1)).Interior.Color = RGB(251, 233, 231)
                w.Cells(r + i - 1, 8).Value2 = uK("'(~C774~~BC88~ ~C8FC~ ~BBF8~~C791~~C131~)")
                w.Cells(r + i - 1, 8).Font.Color = RGB(180, 35, 24)
            End If
        Next i
    End If
    PasteTable = r + nr + 1
End Function

Private Sub ViewButton(ByVal w As Worksheet, ByVal addr As String, ByVal nm As String, ByVal caption As String, ByVal macroName As String, ByVal bg As Long)
    Dim rg As Range, sh As Shape
    On Error Resume Next
    Set rg = w.Range(addr)
    Set sh = w.Shapes.AddShape(msoShapeRoundedRectangle, rg.Left + 2, rg.Top + 2, rg.Width - 4, rg.Height - 4)
    If sh Is Nothing Then Exit Sub
    sh.Name = "site_" & nm
    sh.Fill.ForeColor.RGB = bg
    sh.Line.Visible = msoFalse
    sh.Placement = xlFreeFloating
    With sh.TextFrame
        .Characters.Text = caption
        .Characters.Font.Name = "Malgun Gothic"
        .Characters.Font.Size = 10
        .Characters.Font.Bold = True
        .Characters.Font.Color = vbWhite
        .HorizontalAlignment = xlHAlignCenter
        .VerticalAlignment = xlVAlignCenter
    End With
    sh.OnAction = "'" & Replace(ThisWorkbook.Name, "'", "''") & "'!PM_SiteSync." & macroName
End Sub

Private Sub BuildView()
    Dim w As Worksheet, wk As Variant, st As Variant, iss As Variant, info As Variant
    Dim i As Long, j As Long, r As Long, n As Long, nDone As Long, nMgmt As Long, nGate As Long, nRed As Long, cGate As Long, cKind As Long
    Dim weekText As String, loadedText As String
    Set w = SheetOrNew(NmView(), False)
    For i = w.Shapes.Count To 1 Step -1
        w.Shapes(i).Delete
    Next i
    w.Cells.UnMerge
    w.Cells.Clear
    w.Cells.Font.Name = "Malgun Gothic"
    w.Cells.Font.Size = 10
    w.Cells.Font.Color = RGB(32, 59, 76)
    w.Cells.Interior.Color = RGB(241, 245, 248)
    w.Columns(1).ColumnWidth = 2
    Dim widths As Variant
    widths = Array(12, 32, 11, 10, 10, 10, 42, 36, 30, 28, 12, 12, 12, 12, 12, 12)
    For j = 0 To UBound(widths)
        w.Columns(j + 2).ColumnWidth = widths(j)
    Next j

    wk = TableValues(ThisWorkbook.Worksheets(NmCopyWeekly()))
    If HasSheet(ThisWorkbook, NmCopyStatus()) Then st = TableValues(ThisWorkbook.Worksheets(NmCopyStatus()))
    If HasSheet(ThisWorkbook, NmCopyIssues()) Then iss = TableValues(ThisWorkbook.Worksheets(NmCopyIssues()))
    If HasSheet(ThisWorkbook, NmCopyInfo()) Then info = TableValues(ThisWorkbook.Worksheets(NmCopyInfo()))
    If IsArray(info) Then
        For i = 1 To UBound(info, 1)
            If UBound(info, 2) >= 2 Then
                If CStr(info(i, 1)) = uK("~C8FC~~CC28~") Then weekText = CStr(info(i, 2))
                If CStr(info(i, 1)) = uK("~BD88~~B7EC~~C628~ ~C2DC~~AC01~") Then loadedText = CStr(info(i, 2))
            End If
        Next i
    End If
    If IsArray(wk) Then
        For i = 2 To UBound(wk, 1)
            If HasV(wk(i, 1)) Then
                n = n + 1
                If UBound(wk, 2) >= 10 Then
                    If HasV(wk(i, 6)) Or HasV(wk(i, 7)) Or HasV(wk(i, 8)) Or HasV(wk(i, 9)) Or HasV(wk(i, 10)) Then nDone = nDone + 1
                    If HasV(wk(i, 10)) Then nMgmt = nMgmt + 1
                End If
            End If
        Next i
    End If
    If IsArray(st) Then
        cGate = FindCol(st, uK("~AC8C~~C774~~D2B8~"))
        If cGate > 0 Then
            For i = 2 To UBound(st, 1)
                If CStr(IIf(IsError(st(i, cGate)), "", st(i, cGate))) = uK("~D655~~C778~ ~C694~~CCAD~") Then nGate = nGate + 1
            Next i
        End If
    End If
    If IsArray(iss) Then
        cKind = FindCol(iss, uK("~AD6C~~BD84~"))
        If cKind > 0 Then
            For i = 2 To UBound(iss, 1)
                If CStr(IIf(IsError(iss(i, cKind)), "", iss(i, cKind))) = uK("~BE68~~AC15~") Then nRed = nRed + 1
            Next i
        End If
    End If

    ' header
    With w.Range("B2:L3")
        .Merge
        .Interior.Color = RGB(17, 43, 62)
    End With
    With w.Range("B2")
        .Value2 = uK("'SHINSUNG E&G  /  ~AE30~~C220~PM~D300~      PM ~B300~~C2DC~~BCF4~~B4DC~ ~00B7~ ~C8FC~~AC04~~BCF4~~ACE0~ ~C7A5~~D45C~ (~C0AC~~C774~~D2B8~ ~AE30~~C900~)")
        .Font.Color = vbWhite
        .Font.Bold = True
        .Font.Size = 15
        .IndentLevel = 1
        .VerticalAlignment = xlCenter
    End With
    w.Rows(2).RowHeight = 20: w.Rows(3).RowHeight = 20
    w.Range("B4").Value2 = "'" & weekText & IIf(Len(loadedText) > 0, uK("   ~00B7~   ~BD88~~B7EC~~C628~ ~C2DC~~AC01~ ") & loadedText, "") & uK("   ~00B7~   ~ACF5~~C815~~B960~~C740~ ~C0AC~~C774~~D2B8~~C5D0~~C11C~~B9CC~ ~C785~~B825~")
    w.Range("B4").Font.Color = RGB(109, 130, 145)
    w.Rows(4).RowHeight = 26
    ViewButton w, "H4", "import", uK("~C0AC~~C774~~D2B8~ ~B370~~C774~~D130~ ~BD88~~B7EC~~C624~~AE30~"), "PM_SiteImport", RGB(23, 111, 124)
    ViewButton w, "J4", "send", uK("~C0AC~~C774~~D2B8~~B85C~ ~BCF4~~B0B4~~AE30~ (~BCF5~~C0AC~)"), "PM_SiteCopy", RGB(23, 111, 124)
    ViewButton w, "L4", "main", uK("MAIN ~D654~~BA74~~C73C~~B85C~"), "PM_SiteBackToMain", RGB(24, 57, 78)

    ' tiles
    w.Rows(6).RowHeight = 16: w.Rows(7).RowHeight = 30
    Tile w, 6, 2, uK("~BCF4~~ACE0~ ~B300~~C0C1~"), n, uK("~AC74~"), True, 0
    Tile w, 6, 4, uK("~C791~~C131~"), nDone, "/ " & n, False, 0
    Tile w, 6, 6, uK("~BBF8~~C791~~C131~"), n - nDone, uK("~AC74~"), False, IIf(n - nDone > 0, RGB(180, 35, 24), 0)
    Tile w, 6, 8, uK("~ACBD~~C601~~C9C4~ ~C694~~CCAD~"), nMgmt, uK("~AC74~"), False, IIf(nMgmt > 0, RGB(166, 107, 36), 0)
    Tile w, 6, 10, uK("~AC8C~~C774~~D2B8~ ~D655~~C778~ ~B300~~AE30~"), nGate, uK("~AC74~"), False, 0
    Tile w, 6, 12, uK("~C870~~CE58~ ~D544~~C694~ (~BE68~~AC15~)"), nRed, uK("~AC74~"), False, IIf(nRed > 0, RGB(180, 35, 24), 0)

    r = 9
    Band w, r, 12, uK("~2460~ ~C8FC~~AC04~~BCF4~~ACE0~"), uK("DB_PM~C8FC~~AC04~~ACFC~ ~AC19~~C740~ ~CE78~ ~C21C~~C11C~ ~00B7~ ~BBF8~~C791~~C131~~C740~ ~BD89~~C740~ ~D589~")
    r = PasteTable(w, r + 1, NmCopyWeekly(), uK("~BCF4~~ACE0~~AC00~ ~C5C6~~C2B5~~B2C8~~B2E4~."), True)
    Band w, r, 16, uK("~2461~ ~D504~~B85C~~C81D~~D2B8~ ~D604~~D669~"), uK("~B2E8~~ACC4~ ~00B7~ ~AC8C~~C774~~D2B8~ ~00B7~ ~C900~~ACF5~ ~C5EC~~C720~ ~00B7~ ~BE68~~AC15~/~B178~~B791~ ~00B7~ ~B2E4~~C74C~ ~B9C8~~C77C~~C2A4~~D1A4~ ~00B7~ ~ACF5~~C815~~B960~")
    r = PasteTable(w, r + 1, NmCopyStatus(), uK("~D504~~B85C~~C81D~~D2B8~~AC00~ ~C5C6~~C2B5~~B2C8~~B2E4~."))
    Band w, r, 10, uK("~2462~ ~C870~~CE58~ ~D544~~C694~"), uK("~AE30~~D55C~ ~C9C0~~B09C~ ~D544~~C218~ ~00B7~ ~BC00~~B9B0~ ~C77C~~C815~ ~00B7~ ~ACC4~~C57D~~00B7~~C778~~D5C8~~AC00~~00B7~REC ~AE30~~D55C~")
    r = PasteTable(w, r + 1, NmCopyIssues(), uK("~C870~~CE58~~AC00~ ~D544~~C694~~D55C~ ~D56D~~BAA9~~C774~ ~C5C6~~C2B5~~B2C8~~B2E4~."))
    Band w, r, 11, uK("~2463~ ~AC8C~~C774~~D2B8~ ~C774~~B825~"), uK("~C774~~BC88~ ~C8FC~ ~C694~~CCAD~ ~00B7~ ~C2B9~~C778~ ~00B7~ ~BC18~~B824~")
    r = PasteTable(w, r + 1, NmCopyGates(), uK("~C774~~BC88~ ~C8FC~ ~AC8C~~C774~~D2B8~ ~C694~~CCAD~~00B7~~C2B9~~C778~~00B7~~BC18~~B824~~AC00~ ~C5C6~~C2B5~~B2C8~~B2E4~."))

    On Error Resume Next
    With w.PageSetup
        .Orientation = xlLandscape
        .Zoom = False
        .FitToPagesWide = 1
        .FitToPagesTall = False
        .PrintArea = "$B$2:$Q$" & r
    End With
    w.Activate
    ActiveWindow.DisplayGridlines = False
    ActiveWindow.Zoom = 85
    w.Range("A1").Select
End Sub
