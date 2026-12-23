using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;

namespace ResourceMapLauncher
{
    /// <summary>
    /// Best-effort startup cleanup for old update scratch files and exported diagnostic logs.
    /// </summary>
    internal static class Maintenance
    {
        private static readonly TimeSpan ExtractMaxAge = TimeSpan.FromDays(2);
        private static readonly TimeSpan UpdateMaxAge = TimeSpan.FromDays(7);
        private const int MaxDiagnosticFiles = 5;
        private const long MaxDiagnosticBytes = 4L * 1024 * 1024;

        public static void Run()
        {
            _ = Task.Run(() =>
            {
                try { CleanUpdateTemp(); } catch { }
                try { CleanDiagnosticLogs(); } catch { }
            });
        }

        private static void CleanUpdateTemp()
        {
            var root = Path.Combine(Path.GetTempPath(), "PetitPlanetUpdate");
            if (!Directory.Exists(root)) return;
            var now = DateTime.UtcNow;

            foreach (var dir in Directory.GetDirectories(root))
            {
                try
                {
                    var extract = Path.Combine(dir, "extract");
                    if (Directory.Exists(extract))
                    {
                        var age = now - Directory.GetLastWriteTimeUtc(extract);
                        if (age > ExtractMaxAge)
                            Directory.Delete(extract, true);
                    }

                    foreach (var file in Directory.GetFiles(dir))
                    {
                        try
                        {
                            if (now - File.GetLastWriteTimeUtc(file) > UpdateMaxAge)
                                File.Delete(file);
                        }
                        catch { }
                    }

                    if (!Directory.EnumerateFileSystemEntries(dir).Any() &&
                        now - Directory.GetLastWriteTimeUtc(dir) > UpdateMaxAge)
                    {
                        Directory.Delete(dir, false);
                    }
                }
                catch { }
            }
        }

        private static void CleanDiagnosticLogs()
        {
            var dir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "PetitPlanetResourceMap", "logs");
            if (!Directory.Exists(dir)) return;

            var files = new DirectoryInfo(dir)
                .GetFiles("PetitPlanet-*.txt")
                .OrderByDescending(f => f.LastWriteTimeUtc)
                .ToList();

            long total = 0;
            for (int i = 0; i < files.Count; i++)
            {
                var f = files[i];
                bool overCount = i >= MaxDiagnosticFiles;
                bool overBytes = i > 0 && (total + f.Length) > MaxDiagnosticBytes;
                if (overCount || overBytes)
                {
                    try { f.Delete(); } catch { }
                }
                else
                {
                    total += f.Length;
                }
            }
        }
    }
}
