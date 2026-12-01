"""
sw_macro.py - generates the SolidWorks import macro written next to every export.

The macro (VBA, late-bound so it runs as a plain-text .swb or imported .bas):
  * finds the all_curves folder (next to the macro -> last export -> default -> browse)
  * inserts every curve (Insert > Curve > Curve Through XYZ Points)
  * for every aerofoil profile (P##_..._E#_...txt):
      - 3-D sketch with 3 helper points on the profile, plane through them
      - sketch on that plane, Convert Entities of the curve
        (falls back to a spline through the points if Convert is refused)
      - closing line across a blunt trailing edge, made coincident with both spline ends
"""

import datetime

ALL_CURVES_INFO = "_export_info.ini"


def macro_text(default_folder: str, for_bas: bool = False) -> str:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    folder = default_folder.replace('"', '""')
    head = 'Attribute VB_Name = "FrontWingImport"\r\n' if for_bas else ""
    body = r'''' ============================================================================
' Front Wing Designer - SolidWorks import macro                 (generated %STAMP%)
' Run:  Tools > Macro > Run > Import_to_SolidWorks.swb   (file type *.swb)
'   or: Tools > Macro > New (.swp) > VBA editor File > Import File > the .bas
'
' 1. Inserts every curve .txt from the all_curves folder.
' 2. For every aerofoil profile (Main_P0, Flap1_P2 ...): a plane through it
'    (Main_P0_pl), a sketch on that plane (Main_P0) with the curve converted into
'    it, and a line closing the blunt trailing edge (coincident with both ends).
'    P0 = midplane, numbers count outboard. Curves: Main_P0_c, Main_path ...
' Open (or create) a PART in millimetres first.
' ============================================================================
Option Explicit

Const DEFAULT_FOLDER As String = "%FOLDER%"
Const MAKE_PROFILE_SKETCHES As Boolean = True   ' planes + converted sketches for aerofoils
Const CLOSE_TRAILING_EDGE As Boolean = True     ' line across the blunt trailing edge
Const SKIP_CORNER_VERTICES As Boolean = True    ' skip EP_corners.txt (endplate corner points)
Const HIDE_HELPER_POINTS As Boolean = True      ' hide the 3-point helper 3D sketches

Dim swApp As Object
Dim swModel As Object
Dim unitToM As Double
Dim nTE As Long
Dim nJoined As Long

Sub main()
    Set swApp = Application.SldWorks
    Set swModel = swApp.ActiveDoc
    If swModel Is Nothing Then
        MsgBox "Open a part first.", vbExclamation, "Front Wing import"
        Exit Sub
    End If
    If swModel.GetType <> 1 Then
        MsgBox "The active document is not a part.", vbExclamation, "Front Wing import"
        Exit Sub
    End If

    CloseSketch
    Dim folder As String
    folder = FindFolder()
    If folder = "" Then Exit Sub
    unitToM = ReadUnits(folder)

    Dim files() As String, nf As Long, nProf As Long, f As String
    ReDim files(0)
    f = Dir(folder & "\*.txt")
    Do While f <> ""
        If Not (SKIP_CORNER_VERTICES And InStr(1, f, "corner", vbTextCompare) > 0) Then
            ReDim Preserve files(nf)
            files(nf) = f
            nf = nf + 1
            If IsProfile(f) Then nProf = nProf + 1
        End If
        f = Dir()
    Loop
    If nf = 0 Then
        MsgBox "No .txt curve files found in:" & vbCrLf & folder, vbExclamation, "Front Wing import"
        Exit Sub
    End If

    Dim skm As Object, fm As Object
    Set skm = swModel.SketchManager
    Set fm = swModel.FeatureManager
    Dim oldAdd As Boolean, oldDisp As Boolean
    oldAdd = skm.AddToDB
    oldDisp = skm.DisplayWhenAdded
    skm.AddToDB = True
    skm.DisplayWhenAdded = False
    On Error Resume Next
    swModel.ActiveView.EnableGraphicsUpdate = False
    On Error GoTo 0

    Dim i As Long, nCurves As Long, nSk As Long, failed As String, warn As String
    Dim fp As String, base As String, msg As String
    Dim curveFeat As Object
    For i = 0 To nf - 1
        fp = folder & "\" & files(i)
        base = Left(files(i), Len(files(i)) - 4)
        swModel.ClearSelection2 True
        If swModel.InsertCurveFile(fp) Then
            nCurves = nCurves + 1
            Set curveFeat = swModel.FeatureByPositionReverse(0)
            SafeName curveFeat, IIf(IsProfile(files(i)), base & "_c", base)
            If MAKE_PROFILE_SKETCHES And IsProfile(files(i)) Then
                msg = MakeProfileSketch(curveFeat, fp, base)
                If msg = "" Or Left(msg, 5) = "note:" Then nSk = nSk + 1
                If msg <> "" Then warn = warn & base & ": " & Replace(msg, "note: ", "") & vbCrLf
            End If
        Else
            failed = failed & files(i) & vbCrLf
        End If
    Next i

    skm.AddToDB = oldAdd
    skm.DisplayWhenAdded = oldDisp
    On Error Resume Next
    swModel.ActiveView.EnableGraphicsUpdate = True
    On Error GoTo 0
    swModel.ClearSelection2 True
    swModel.GraphicsRedraw2
    swModel.ViewZoomtofit2

    Dim rep As String
    rep = nCurves & " of " & nf & " curves inserted"
    If MAKE_PROFILE_SKETCHES Then rep = rep & vbCrLf & nSk & " of " & nProf & " aerofoil sketches created (plane + converted curve)"
    If MAKE_PROFILE_SKETCHES And CLOSE_TRAILING_EDGE Then rep = rep & vbCrLf & nTE & " trailing-edge lines drawn, " & nJoined & " fully joined (closed sketches)"
    If failed <> "" Then rep = rep & vbCrLf & vbCrLf & "Curve import failed:" & vbCrLf & failed
    If warn <> "" Then rep = rep & vbCrLf & vbCrLf & "Warnings:" & vbCrLf & warn
    MsgBox rep, vbInformation, "Front Wing import"
End Sub

' ---------------------------------------------------------------- profile sketch
' Closes whatever sketch is open (2D or 3D) - never toggle blindly
Sub CloseSketch()
    Dim ask As Object
    Set ask = swModel.GetActiveSketch2
    If ask Is Nothing Then Exit Sub
    If ask.Is3D Then
        swModel.SketchManager.Insert3DSketch True
    Else
        swModel.SketchManager.InsertSketch True
    End If
End Sub

Function MakeProfileSketch(ByVal curveFeat As Object, ByVal fp As String, ByVal nm As String) As String
    Dim px() As Double, py() As Double, pz() As Double, n As Long
    n = ReadPoints(fp, px, py, pz)
    If n < 6 Then
        MakeProfileSketch = "too few points"
        Exit Function
    End If
    Dim skm As Object
    Set skm = swModel.SketchManager
    CloseSketch

    ' --- 3 helper points on the profile (TE, mid upper, mid lower) in a 3D sketch
    Dim i1 As Long, i2 As Long, i3 As Long
    i1 = 0: i2 = n \ 4: i3 = (3 * n) \ 4
    swModel.ClearSelection2 True
    skm.Insert3DSketch True
    Dim p1 As Object, p2 As Object, p3 As Object
    Set p1 = skm.CreatePoint(px(i1), py(i1), pz(i1))
    Set p2 = skm.CreatePoint(px(i2), py(i2), pz(i2))
    Set p3 = skm.CreatePoint(px(i3), py(i3), pz(i3))
    CloseSketch
    Dim ptsFeat As Object
    Set ptsFeat = swModel.FeatureByPositionReverse(0)
    SafeName ptsFeat, nm & "_pts"
    If p1 Is Nothing Or p2 Is Nothing Or p3 Is Nothing Then
        MakeProfileSketch = "could not create helper points"
        Exit Function
    End If

    ' --- plane through the 3 points (swRefPlaneReferenceConstraint_Coincident = 4)
    swModel.ClearSelection2 True
    Dim sd As Object
    Set sd = swModel.SelectionManager.CreateSelectData
    sd.Mark = 0: p1.Select4 False, sd
    sd.Mark = 1: p2.Select4 True, sd
    sd.Mark = 2: p3.Select4 True, sd
    Dim pl As Object
    Set pl = swModel.FeatureManager.InsertRefPlane(4, 0, 4, 0, 4, 0)
    If pl Is Nothing Then
        MakeProfileSketch = "plane could not be created"
        Exit Function
    End If
    Dim plFeat As Object
    Set plFeat = swModel.FeatureByPositionReverse(0)
    If plFeat.GetTypeName2 <> "RefPlane" Then
        MakeProfileSketch = "new plane not found in the tree"
        Exit Function
    End If
    SafeName plFeat, nm & "_pl"
    If HIDE_HELPER_POINTS Then
        swModel.ClearSelection2 True
        ptsFeat.Select2 False, 0
        swModel.BlankSketch
    End If

    ' --- new sketch ON THAT PLANE
    swModel.ClearSelection2 True
    If Not swModel.Extension.SelectByID2(plFeat.Name, "PLANE", 0, 0, 0, False, 0, Nothing, 0) Then
        plFeat.Select2 False, 0
    End If
    skm.InsertSketch True
    Dim sk As Object
    Set sk = swModel.GetActiveSketch2
    If sk Is Nothing Then
        MakeProfileSketch = "sketch could not be opened on " & plFeat.Name
        Exit Function
    End If

    ' --- Convert Entities of the curve (fallback: spline through the points)
    Dim before As Long, ok As Boolean, note As String
    before = SegCount(sk)
    swModel.ClearSelection2 True
    curveFeat.Select2 False, 0
    On Error Resume Next
    ok = skm.SketchUseEdge3(False, False)
    If Err.Number <> 0 Then
        Err.Clear
        ok = swModel.SketchUseEdge2(False)
    End If
    On Error GoTo 0
    swModel.ClearSelection2 True
    If SegCount(sk) = before Then
        Dim arr() As Double, k As Long, s As Variant
        ReDim arr(3 * n - 1)
        For k = 0 To n - 1
            s = ToSketch(sk, px(k), py(k), pz(k))
            arr(3 * k) = CDbl(s(0)): arr(3 * k + 1) = CDbl(s(1)): arr(3 * k + 2) = 0#
        Next k
        skm.CreateSpline2 (arr), False
        note = note & " Convert Entities refused - spline drawn from the points instead."
    End If

    ' --- closing line across a blunt trailing edge, built from the spline's own end points
    '     (sketch coordinates straight from the sketch - no model/sketch transform involved)
    If CLOSE_TRAILING_EDGE Then
        Dim gap As Double
        gap = Sqr((px(0) - px(n - 1)) ^ 2 + (py(0) - py(n - 1)) ^ 2 + (pz(0) - pz(n - 1)) ^ 2)
        If gap > 0.0000001 Then
            Dim pts As Variant, i As Long, j As Long, bi As Long, bj As Long
            Dim dd As Double, er As Double, bestEr As Double
            pts = sk.GetSketchPoints2
            bi = -1: bj = -1: bestEr = 1E+30
            If Not IsEmpty(pts) Then
                For i = 0 To UBound(pts) - 1
                    For j = i + 1 To UBound(pts)
                        dd = Sqr((pts(i).X - pts(j).X) ^ 2 + (pts(i).Y - pts(j).Y) ^ 2)
                        er = Abs(dd - gap)
                        If er < bestEr Then
                            bestEr = er: bi = i: bj = j
                        End If
                    Next j
                Next i
            End If
            Dim ax As Double, ay As Double, bx As Double, by As Double, found As Boolean
            If bi >= 0 And bestEr < 0.25 * gap + 0.00001 Then
                ax = pts(bi).X: ay = pts(bi).Y: bx = pts(bj).X: by = pts(bj).Y
                found = True
            Else
                found = SplineEnds(sk, ax, ay, bx, by)
            End If
            If found Then
                skm.CreateLine ax, ay, 0#, bx, by, 0#
                nTE = nTE + 1
                If JoinAt(sk, ax, ay) And JoinAt(sk, bx, by) Then
                    nJoined = nJoined + 1
                Else
                    note = note & " TE line drawn but its ends could not be merged - add Merge relations by hand."
                End If
            Else
                note = note & " Trailing-edge ends not found - close the TE by hand."
            End If
        End If
    End If

    swModel.ClearSelection2 True
    CloseSketch
    Dim skFeat As Object
    Set skFeat = swModel.FeatureByPositionReverse(0)
    SafeName skFeat, nm
    swModel.ClearSelection2 True
    If note <> "" Then MakeProfileSketch = "note:" & note
End Function

' Number of sketch points sitting at (x, y)
Function CountAt(ByVal sk As Object, ByVal x As Double, ByVal y As Double) As Long
    Dim pts As Variant, i As Long
    pts = sk.GetSketchPoints2
    If IsEmpty(pts) Then Exit Function
    For i = 0 To UBound(pts)
        If Abs(pts(i).X - x) < 0.000001 And Abs(pts(i).Y - y) < 0.000001 Then CountAt = CountAt + 1
    Next i
End Function

Sub SelectAt(ByVal sk As Object, ByVal x As Double, ByVal y As Double)
    Dim pts As Variant, i As Long, cnt As Long
    swModel.ClearSelection2 True
    pts = sk.GetSketchPoints2
    If IsEmpty(pts) Then Exit Sub
    For i = 0 To UBound(pts)
        If Abs(pts(i).X - x) < 0.000001 And Abs(pts(i).Y - y) < 0.000001 Then
            pts(i).Select4 (cnt > 0), Nothing
            cnt = cnt + 1
        End If
    Next i
End Sub

' Join the line end to the spline end at (x, y): Merge (point-point), else Coincident.
' Returns True when the points really became one (or were already one).
Function JoinAt(ByVal sk As Object, ByVal x As Double, ByVal y As Double) As Boolean
    If CountAt(sk, x, y) < 2 Then
        JoinAt = True
        Exit Function
    End If
    SelectAt sk, x, y
    swModel.SketchAddConstraints "sgMERGEPOINTS"
    swModel.ClearSelection2 True
    If CountAt(sk, x, y) >= 2 Then
        SelectAt sk, x, y
        swModel.SketchAddConstraints "sgCOINCIDENT"
        swModel.ClearSelection2 True
    End If
    JoinAt = (CountAt(sk, x, y) < 2)
End Function

' End points of the (converted) spline, read from the spline itself
Function SplineEnds(ByVal sk As Object, ByRef ax As Double, ByRef ay As Double, _
                    ByRef bx As Double, ByRef by As Double) As Boolean
    Dim segs As Variant, i As Long, v As Variant
    segs = sk.GetSketchSegments
    If IsEmpty(segs) Then Exit Function
    On Error Resume Next
    For i = 0 To UBound(segs)
        ' GetType 3 = swSketchSPLINE
        If segs(i).GetType = 3 Then
            v = Empty
            v = segs(i).GetPoints2
            If Not IsEmpty(v) Then
                If UBound(v) >= 1 Then
                    ax = v(0).X: ay = v(0).Y
                    bx = v(UBound(v)).X: by = v(UBound(v)).Y
                    If Err.Number = 0 Then
                        SplineEnds = True
                        Exit For
                    End If
                End If
            End If
            Err.Clear
        End If
    Next i
    On Error GoTo 0
End Function

Function ToSketch(ByVal sk As Object, ByVal x As Double, ByVal y As Double, ByVal z As Double) As Variant
    Dim mu As Object, mp As Object, d(2) As Double
    Set mu = swApp.GetMathUtility
    d(0) = x: d(1) = y: d(2) = z
    Set mp = mu.CreatePoint(d)
    Set mp = mp.MultiplyTransform(sk.ModelToSketchTransform)
    ToSketch = mp.ArrayData
End Function

Function SegCount(ByVal sk As Object) As Long
    Dim v As Variant
    v = sk.GetSketchSegments
    If IsEmpty(v) Then
        SegCount = 0
    Else
        SegCount = UBound(v) - LBound(v) + 1
    End If
End Function

' ---------------------------------------------------------------- files
' all_curves short names: Main_P0.txt, Flap1_P12.txt ... are aerofoil profiles
Function IsProfile(ByVal f As String) As Boolean
    Dim b As String
    b = f
    If LCase(Right(b, 4)) = ".txt" Then b = Left(b, Len(b) - 4)
    IsProfile = (b Like "*_P#") Or (b Like "*_P##")
End Function

Function ReadPoints(ByVal fp As String, px() As Double, py() As Double, pz() As Double) As Long
    Dim ff As Integer, ln As String, t As Variant, j As Long, n As Long, v(2) As Double, c As Long
    ReDim px(0): ReDim py(0): ReDim pz(0)
    ff = FreeFile
    Open fp For Input As #ff
    Do While Not EOF(ff)
        Line Input #ff, ln
        ln = Replace(Replace(ln, vbTab, " "), ",", " ")
        t = Split(Trim(ln), " ")
        c = 0
        For j = 0 To UBound(t)
            If Len(t(j)) > 0 And c < 3 Then
                v(c) = Val(t(j)) * unitToM
                c = c + 1
            End If
        Next j
        If c = 3 Then
            ReDim Preserve px(n): ReDim Preserve py(n): ReDim Preserve pz(n)
            px(n) = v(0): py(n) = v(1): pz(n) = v(2)
            n = n + 1
        End If
    Loop
    Close #ff
    ReadPoints = n
End Function

Function ReadUnits(ByVal folder As String) As Double
    ReadUnits = 0.001
    Dim p As String, ff As Integer, ln As String
    p = folder & "\%INFO%"
    If Len(Dir(p)) = 0 Then Exit Function
    ff = FreeFile
    Open p For Input As #ff
    Do While Not EOF(ff)
        Line Input #ff, ln
        If LCase(Trim(ln)) = "units=m" Then ReadUnits = 1#
    Loop
    Close #ff
End Function

Function DirExists(ByVal p As String) As Boolean
    If p = "" Then Exit Function
    On Error Resume Next
    DirExists = (GetAttr(p) And vbDirectory) = vbDirectory
    On Error GoTo 0
End Function

Function LastExportFolder() As String
    Dim p As String, ff As Integer, ln As String
    p = Environ("APPDATA") & "\FrontWingDesigner\last_export.txt"
    If Len(Dir(p)) = 0 Then Exit Function
    ff = FreeFile
    Open p For Input As #ff
    If Not EOF(ff) Then Line Input #ff, ln
    Close #ff
    LastExportFolder = Trim(ln)
End Function

Function BrowseFolder() As String
    Dim sh As Object, fo As Object
    Set sh = CreateObject("Shell.Application")
    Set fo = sh.BrowseForFolder(0, "Select the all_curves folder from Front Wing Designer", 0)
    If Not fo Is Nothing Then BrowseFolder = fo.Self.Path
End Function

Function FindFolder() As String
    Dim cand As String, r As Long
    cand = swApp.GetCurrentMacroPathFolder & "\all_curves"
    If Not DirExists(cand) Then cand = LastExportFolder()
    If Not DirExists(cand) Then cand = DEFAULT_FOLDER
    If DirExists(cand) Then
        r = MsgBox("Import curves from:" & vbCrLf & cand & vbCrLf & vbCrLf & _
                   "Yes = import   No = choose another folder", vbYesNoCancel + vbQuestion, "Front Wing import")
        If r = vbYes Then
            FindFolder = cand
            Exit Function
        End If
        If r = vbCancel Then Exit Function
    End If
    FindFolder = BrowseFolder()
End Function

Sub SafeName(ByVal feat As Object, ByVal nm As String)
    If feat Is Nothing Then Exit Sub
    On Error Resume Next
    feat.Name = nm
    On Error GoTo 0
End Sub
'''
    body = body.replace("%STAMP%", stamp).replace("%FOLDER%", folder).replace("%INFO%", ALL_CURVES_INFO)
    return (head + body).replace("\r\n", "\n").replace("\n", "\r\n")
