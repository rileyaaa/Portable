// Diagnostic only. No P/Invoke, process inspection, file writes or name filter.
using System;
using System.IO;
using System.Text;
using System.Threading;

internal static class OwnedDirectoryObserver
{
    private static readonly object Gate = new object();
    private static int sequence = 0;
    private static bool overflow = false;
    private static string ownedRoot;

    // Capture event-time metadata before the cross-process pipe and hash
    // workers. FileSystemWatcher itself does not report file length.
    // No content reads, native calls, name whitelist, or deletion delay.
    // A vanished entry has UNKNOWN metadata, not a guessed length.
    private static string Capture(string kind, string name)
    {
        if (String.IsNullOrEmpty(name) || Path.IsPathRooted(name)) return "unsafe\t-\t-\t-";
        try
        {
            string full = Path.GetFullPath(Path.Combine(ownedRoot, name));
            string prefix = ownedRoot.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            if (!full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ||
                !String.Equals(full, Path.Combine(ownedRoot, name), StringComparison.OrdinalIgnoreCase))
                return "unsafe\t-\t-\t-";
            foreach (string part in name.Split(new char[] {'\\', '/'}))
                if (part == "" || part == "." || part == ".." || part.Contains(":") ||
                    part.EndsWith(".") || part.EndsWith(" "))
                    return "unsafe\t-\t-\t-";
            if (kind == "Deleted" || kind == "RenamedFrom") return "absent\t-\t-\t-";
            // Read the leaf immediately; validate all ancestors before
            // reporting it as ordinary. The Python content reader still
            // applies the original exact-path/single-link/handle checks.
            FileInfo info = new FileInfo(full);
            info.Refresh();
            FileAttributes attributes = info.Attributes;
            if ((int)attributes == -1) return "gone\t-\t-\t-";
            if (((int)attributes & 0x1400) != 0 || (attributes & FileAttributes.Device) != 0)
                return "unsafe\t-\t-\t-";
            bool directory = (attributes & FileAttributes.Directory) != 0;
            long size = directory ? -1 : info.Length;
            long birth = info.CreationTimeUtc.Ticks;
            long mtime = info.LastWriteTimeUtc.Ticks;
            for (DirectoryInfo parent = info.Directory; parent != null; parent = parent.Parent)
                if ((parent.Attributes & FileAttributes.ReparsePoint) != 0 ||
                    (parent.Attributes & FileAttributes.Directory) == 0)
                    return "unsafe\t-\t-\t-";
            return (directory ? "directory" : "file") + "\t" +
                   (directory ? "-" : size.ToString(System.Globalization.CultureInfo.InvariantCulture)) +
                   "\t" + birth.ToString(System.Globalization.CultureInfo.InvariantCulture) +
                   "\t" + mtime.ToString(System.Globalization.CultureInfo.InvariantCulture);
        }
        catch (FileNotFoundException) { return "gone\t-\t-\t-"; }
        catch (DirectoryNotFoundException) { return "gone\t-\t-\t-"; }
        catch (Exception) { return "error\t-\t-\t-"; }
    }

    private static void Emit(string kind, string name)
    {
        lock (Gate)
        {
            if (sequence >= 256)
            {
                if (!overflow) Console.WriteLine("ERROR\tDetailLimit");
                overflow = true;
                return;
            }
            string encoded = Convert.ToBase64String(Encoding.UTF8.GetBytes(name ?? ""));
            long received = DateTime.UtcNow.Ticks;
            string metadata = Capture(kind, name);
            // The namespace event must independently carry the exact
            // immediate parent metadata. A later directory notice with
            // an equal count is not sufficient to explain a sampled mtime.
            string parentMetadata = "not-applicable\t-\t-\t-";
            string parentBegin = "-", parentEnd = "-";
            string relative = (name ?? "").Replace('\\', '/');
            if ((kind == "Created" || kind == "Deleted") &&
                relative.StartsWith("Temp/", StringComparison.Ordinal) &&
                relative.Length > 5 && relative.IndexOf('/', 5) < 0 &&
                relative.IndexOf(':') < 0 && !relative.EndsWith(".") && !relative.EndsWith(" "))
            {
                long begin = DateTime.UtcNow.Ticks;
                parentMetadata = Capture("Changed", "Temp");
                long end = DateTime.UtcNow.Ticks;
                parentBegin = begin.ToString(System.Globalization.CultureInfo.InvariantCulture);
                parentEnd = end.ToString(System.Globalization.CultureInfo.InvariantCulture);
            }
            Console.WriteLine("E\t{0}\t{1}\t{2}\t{3}\t{4}\t{5}\t{6}\t{7}", ++sequence,
                              received, kind, encoded, metadata, parentMetadata, parentBegin, parentEnd);
        }
    }

    private static void Changed(object sender, FileSystemEventArgs e)
    {
        Emit(e.ChangeType.ToString(), e.Name);
    }

    private static void Renamed(object sender, RenamedEventArgs e)
    {
        Emit("RenamedFrom", e.OldName);
        Emit("RenamedTo", e.Name);
    }

    private static void Error(object sender, ErrorEventArgs e)
    {
        lock (Gate)
        {
            Console.WriteLine("ERROR\t" + e.GetException().GetType().Name);
            overflow = true;
        }
    }

    public static int Main(string[] args)
    {
        if (args.Length != 1) return 2;
        string root = Path.GetFullPath(args[0]);
        ownedRoot = root;
        if (!Directory.Exists(root)) return 2;
        // The orchestrator already verifies the exact fresh owned root.
        // Check every ancestor again before enabling this read-only watch.
        for (DirectoryInfo d = new DirectoryInfo(root); d != null; d = d.Parent)
            if ((d.Attributes & FileAttributes.ReparsePoint) != 0) return 2;
        using (FileSystemWatcher watch = new FileSystemWatcher(root))
        {
            watch.Filter = "*";
            watch.IncludeSubdirectories = true;
            watch.NotifyFilter = NotifyFilters.FileName | NotifyFilters.DirectoryName |
                                 NotifyFilters.LastWrite | NotifyFilters.Size | NotifyFilters.Attributes;
            watch.InternalBufferSize = 8192;
            watch.Created += Changed;
            watch.Changed += Changed;
            watch.Deleted += Changed;
            watch.Renamed += Renamed;
            watch.Error += Error;
            watch.EnableRaisingEvents = true;
            Console.WriteLine("READY");
            Console.Out.Flush();
            if (Console.ReadLine() != "STOP") return 2;
            watch.EnableRaisingEvents = false;
        }
        lock (Gate)
        {
            Console.WriteLine("DONE\t{0}", sequence);
            return overflow ? 3 : 0;
        }
    }
}
