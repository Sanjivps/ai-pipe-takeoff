// estimator-dwg2dxf: converts an AutoCAD DWG drawing to an ASCII DXF for Estimator's CAD intake
// (backend/app/pipeline/dwg_convert.py). Built on ACadSharp (MIT, https://github.com/DomCR/ACadSharp).
// Reads DWG R14 to 2018 (AC1014-AC1032). R13 and older (AC1012 and before) are refused with exit 3:
// ACadSharp has R13 code, but it is untested here.
//
//   estimator-dwg2dxf <in.dwg> <out.dxf>                    DWG -> DXF (same version as the DWG)
//   estimator-dwg2dxf --to-dwg <AC1032|...> <in.dxf> <out.dwg>   DXF -> DWG (test fixtures only)
//   estimator-dwg2dxf --version
//
// Exit codes: 0 converted; 2 usage; 3 the input could not be read; 4 the output could not be
// written; 5 out of memory. A one-line reason goes to stderr. The output is written to a
// temporary file next to it and renamed, so a failed run never leaves a partial DXF.
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.Header;
using ACadSharp.Tables;
using CSMath;
using ACadSharp.IO;

namespace Estimator.Dwg2Dxf;

public static class Program
{
    const int Ok = 0, Usage = 2, Unreadable = 3, WriteFailed = 4, OutOfMemory = 5;

    /// <summary>Reader warnings echoed to stderr (a damaged file can produce thousands).</summary>
    const int MaxWarnings = 20;

    static int _warnings;

    public static int Main(string[] args)
    {
        // Pre-2007 DWGs store text in a Windows code page (1252, 932 ...).
        Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        try
        {
            if (args.Length == 1 && args[0] == "--version")
            {
                Console.WriteLine($"estimator-dwg2dxf {Version(typeof(Program))} (ACadSharp {Version(typeof(CadDocument))}, .NET {Environment.Version})");
                return Ok;
            }
            if (args.Length == 2 && !args[0].StartsWith("-"))
                return DwgToDxf(args[0], args[1]);
            if (args.Length == 4 && args[0] == "--to-dwg")
                return DxfToDwg(args[1], args[2], args[3]);
            Console.Error.WriteLine("usage: estimator-dwg2dxf <in.dwg> <out.dxf> | --to-dwg <version> <in.dxf> <out.dwg> | --version");
            return Usage;
        }
        catch (OutOfMemoryException)
        {
            Console.Error.WriteLine("out of memory");
            return OutOfMemory;
        }
    }

    static int DwgToDxf(string input, string output)
    {
        if (TooOld(input))
        {
            Console.Error.WriteLine("DWG R13 and older are not supported");
            return Unreadable;
        }
        CadDocument doc;
        try
        {
            var config = new DwgReaderConfiguration
            {
                Failsafe = true,          // skip an object it cannot read instead of failing the file
                CrcCheck = false,
                ReadSummaryInfo = false,
                KeepUnknownEntities = false,
                KeepUnknownNonGraphicalObjects = false,
            };
            doc = DwgReader.Read(input, config, OnNotification);
        }
        catch (OutOfMemoryException) { throw; }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"cannot read the DWG: {OneLine(ex)}");
            return Unreadable;
        }
        TablesAsInserts(doc);
        TwoPointSplines(doc);
        return Write(output, tmp =>
        {
            var config = new DxfWriterConfiguration { WriteAllHeaderVariables = true };
            DxfWriter.Write(tmp, doc, binary: false, config, OnNotification);
        });
    }

    /// <summary>
    /// ACadSharp does not write ACAD_TABLE entities to DXF. A table's graphics live in its
    /// anonymous block (*T...), so each table becomes an INSERT of that block at the table's
    /// insertion point with the table's layer and pen: what a DXF reader (ezdxf) draws for
    /// an ACAD_TABLE that AutoCAD itself wrote.
    /// </summary>
    static void TablesAsInserts(CadDocument doc)
    {
        foreach (BlockRecord record in doc.BlockRecords.ToList())
        {
            foreach (TableEntity table in record.Entities.OfType<TableEntity>().ToList())
            {
                if (table.Block is null)
                    continue;
                var insert = new Insert(table.Block) { InsertPoint = table.InsertPoint, Normal = table.Normal };
                insert.MatchProperties(table);
                record.Entities.Remove(table);
                record.Entities.Add(insert);
            }
        }
    }

    /// <summary>
    /// A spline drawn through two fit points with end tangents is stored in a DWG by its fit
    /// data only. AutoCAD writes it to DXF as the cubic Bezier those tangents define (control
    /// points p0, p0 + t0/3, p1 - t1/3, p1); a DXF reader given only the fit data guesses the
    /// tangents' length and draws a flatter curve. Splines through more points keep their fit
    /// data (the reader's interpolation matches CAD programs there).
    /// </summary>
    static void TwoPointSplines(CadDocument doc)
    {
        foreach (BlockRecord record in doc.BlockRecords)
        {
            foreach (Spline spline in record.Entities.OfType<Spline>())
            {
                if (spline.ControlPoints.Count > 0 || spline.FitPoints.Count != 2 || spline.Degree != 3
                    || IsZero(spline.StartTangent) || IsZero(spline.EndTangent))
                    continue;
                XYZ p0 = spline.FitPoints[0], p1 = spline.FitPoints[1];
                spline.ControlPoints.AddRange(new[] { p0, p0 + spline.StartTangent / 3.0, p1 - spline.EndTangent / 3.0, p1 });
                spline.Knots.Clear();
                spline.Knots.AddRange(new[] { 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0 });
                spline.Weights.Clear();
            }
        }
    }

    static bool IsZero(XYZ v) => !(double.IsFinite(v.X) && double.IsFinite(v.Y) && double.IsFinite(v.Z))
                                 || (v.X == 0 && v.Y == 0 && v.Z == 0);

    /// <summary>True for a DWG whose version string ("AC1012", the first six bytes) is older than R14 (AC1014).</summary>
    static bool TooOld(string input)
    {
        var head = new byte[6];
        try
        {
            using var f = File.OpenRead(input);
            if (f.Read(head, 0, 6) < 6)
                return false;  // the reader reports a short file
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        string version = Encoding.ASCII.GetString(head);
        return version.StartsWith("AC10") && int.TryParse(version.AsSpan(2), out int n) && n < 1014;
    }

    static int DxfToDwg(string versionName, string input, string output)
    {
        if (!Enum.TryParse(versionName.Trim().ToUpperInvariant(), out ACadVersion version)
            || version < ACadVersion.AC1014)
        {
            Console.Error.WriteLine($"unknown DWG version {versionName} (AC1014, AC1015, AC1018, AC1024, AC1027, AC1032)");
            return Usage;
        }
        CadDocument doc;
        try
        {
            doc = DxfReader.Read(input, OnNotification);
        }
        catch (OutOfMemoryException) { throw; }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"cannot read the DXF: {OneLine(ex)}");
            return Unreadable;
        }
        doc.Header.Version = version;
        FixHeaderReferences(doc);
        return Write(output, tmp => DwgWriter.Write(tmp, doc, null, OnNotification));
    }

    /// <summary>
    /// A DXF header may name a current style that is not in its tables (ezdxf writes
    /// $DIMSTYLE ISO-25 with only Standard defined); the DWG header stores a handle, so
    /// fall back to the default entries.
    /// </summary>
    static void FixHeaderReferences(CadDocument doc)
    {
        CadHeader h = doc.Header;
        if (!doc.DimensionStyles.Contains(h.CurrentDimensionStyleName))
            h.CurrentDimensionStyleName = DimensionStyle.DefaultName;
        if (!doc.TextStyles.Contains(h.CurrentTextStyleName))
            h.CurrentTextStyleName = TextStyle.DefaultName;
        if (!doc.TextStyles.Contains(h.DimensionTextStyleName))
            h.DimensionTextStyleName = TextStyle.DefaultName;
        if (!doc.Layers.Contains(h.CurrentLayerName))
            h.CurrentLayerName = Layer.DefaultName;
        if (!doc.LineTypes.Contains(h.CurrentLineTypeName))
            h.CurrentLineTypeName = LineType.ByLayerName;
    }

    static int Write(string output, Action<string> write)
    {
        string full = Path.GetFullPath(output);
        string tmp = Path.Combine(Path.GetDirectoryName(full) ?? ".", $".{Path.GetFileName(full)}.{Environment.ProcessId}.tmp");
        try
        {
            write(tmp);
            File.Move(tmp, full, overwrite: true);
            return Ok;
        }
        catch (OutOfMemoryException) { throw; }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"cannot write {Path.GetFileName(full)}: {OneLine(ex)}");
            return WriteFailed;
        }
        finally
        {
            try { File.Delete(tmp); } catch (Exception) { /* already moved or never written */ }
        }
    }

    static void OnNotification(object? sender, NotificationEventArgs e)
    {
        if (e.NotificationType != NotificationType.Error && e.NotificationType != NotificationType.Warning)
            return;
        if (++_warnings <= MaxWarnings)
            Console.Error.WriteLine($"{e.NotificationType.ToString().ToLowerInvariant()}: {OneLine(e.Message)}");
        else if (_warnings == MaxWarnings + 1)
            Console.Error.WriteLine("(more warnings not shown)");
    }

    static string OneLine(Exception ex) =>
        Environment.GetEnvironmentVariable("DWG2DXF_DEBUG") == "1" ? ex.ToString() : OneLine($"{ex.GetType().Name}: {ex.Message}");

    static string OneLine(string? text)
    {
        string s = (text ?? "").Replace('\r', ' ').Replace('\n', ' ').Trim();
        return s.Length > 300 ? s[..300] + "..." : s;
    }

    static string Version(Type t) =>
        t.Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion.Split('+')[0]
        ?? t.Assembly.GetName().Version?.ToString() ?? "?";
}
