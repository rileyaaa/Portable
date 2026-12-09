// Unarmed contract checkpoint, no collector, user data, ETL or candidate code.
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using Microsoft.Windows.EventTracing;
using Microsoft.Windows.EventTracing.Disk;
using Microsoft.Windows.EventTracing.Metadata;
using Microsoft.Windows.EventTracing.Processes;
using Microsoft.Windows.EventTracing.Registry;

static class Program
{
    private static string OutDir() => Path.TrimEndingDirectorySeparator(Path.GetFullPath(AppContext.BaseDirectory));

    private static void ExactAssemblyPlace(Type t)
    {
        var f = t.Assembly.Location;
        if (string.IsNullOrEmpty(f) || !string.Equals(Path.GetDirectoryName(f), OutDir(), StringComparison.OrdinalIgnoreCase)
            || !Path.GetFileName(f).StartsWith("Microsoft.Windows.EventTracing.", StringComparison.Ordinal))
            throw new InvalidDataException("unsealed_sdk_assembly_place");
    }

    private static void Properties(Type t, params string[] expected)
    {
        ExactAssemblyPlace(t);
        var inherited = t.GetInterfaces();
        foreach (var p in expected)
        {
            if (t.GetProperty(p) is not null) continue;
            bool seen = false;
            foreach (var parent in inherited) if (parent.GetProperty(p) is not null) { seen = true; break; }
            if (!seen) throw new InvalidDataException("typed_api_property_missing");
        }
    }

    private static int Main(string[] args)
    {
        try
        {
            if (!OperatingSystem.IsWindows() || !Environment.Is64BitProcess
                || Environment.Version != new Version(10, 0, 16)
                || Environment.GetEnvironmentVariable("GITHUB_ACTIONS") != "true"
                || Environment.GetEnvironmentVariable("RUNNER_ENVIRONMENT") != "github-hosted"
                || Environment.GetEnvironmentVariable("GITHUB_REPOSITORY_ID") != "1426337408")
                throw new InvalidDataException("native_runner_sdk_scope");
            Properties(typeof(TraceProcessorSettings),"AllowLostEvents","AllowTimeInversion");
            Properties(typeof(ITraceMetadata),"StartTime","StopTime","LostEventCount","LostBufferCount");
            Properties(typeof(IProcess),"Id","CreateTime","ExitTime","Parent","Images");
            Properties(typeof(IImage),"Process","Path","LoadTime");
            Properties(typeof(IFileActivity),"IssuingProcess","IssuingThread","LoggingProcess","ErrorCode",
                                            "FileObject","Path","StartTime","StopTime");
            Properties(typeof(IRenameFileActivity),"Path","ErrorCode","IssuingProcess","FileObject");
            Properties(typeof(IRegistryValueOperation),"Key","Value","Process","Thread","ErrorCode","Operation");
            Properties(typeof(IFileActivityDataSource),"WriteFileActivity","ReadFileActivity","RenameFileActivity");
            Properties(typeof(IRegistryActivityDataSource),"ValueOperations");
            Properties(typeof(IProcessDataSource),"Processes");
            if (args.Length == 2 && args[0] == "--read-fixture") return TraceFixtureReader.Read(args[1]);
            if (args.Length != 0) throw new InvalidDataException("unexpected_probe_arguments");
            Console.WriteLine("PORTABLE_TRACEPROCESSING_STAGE={\"typed_managed_contract\":true,\"capture\":\"NOT_RUN\",\"product\":\"NOT_RUN\"}");
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException or TypeLoadException or IOException or BadImageFormatException or ReflectionTypeLoadException)
        {
            Console.WriteLine("PORTABLE_TRACEPROCESSING_STAGE={\"typed_managed_contract\":false,\"capture\":\"NOT_RUN\",\"product\":\"NOT_RUN\"}");
            return 7;
        }
    }
}
