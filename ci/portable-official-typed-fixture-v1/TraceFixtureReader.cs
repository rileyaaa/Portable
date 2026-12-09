// Official typed native reader for a fixed synthetic fixture. Never product.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.Windows.EventTracing;
using Microsoft.Windows.EventTracing.Disk;
using Microsoft.Windows.EventTracing.Processes;
using Microsoft.Windows.EventTracing.Registry;

static class TraceFixtureReader
{
    private static bool Eq(string left,string right) =>
        string.Equals(left,right,StringComparison.OrdinalIgnoreCase);

    private static bool In(string s,List<string> aliases) =>
        !string.IsNullOrEmpty(s) && aliases.Any(a=>Eq(a,s));

    private static void Need(bool condition,string code)
    {
        if (!condition) throw new InvalidDataException(code);
    }

    private static bool Actor(IProcess x,IProcess y) => x != null && y != null &&
        x.Id==y.Id && x.CreateTime.HasValue && y.CreateTime.HasValue &&
        x.CreateTime.Value==y.CreateTime.Value && x.ObjectAddress.UnsignedValue!=0 &&
        x.ObjectAddress.UnsignedValue==y.ObjectAddress.UnsignedValue;

    private static long Time(TraceTimestamp t)
    {
        Need(t.HasValue&&!t.IsPartial&&t.Nanoseconds>=0,"missing_or_partial_native_timestamp");
        return t.Nanoseconds;
    }

    private static bool During(TraceTimestamp a,TraceTimestamp b,long lo,long hi) =>
        Time(a)>lo && Time(b)<hi && Time(a)<=Time(b);

    private sealed class Input
    {
        public Input() { }
        public string TraceSha256 {get;set;}="";
        public int ChildPid {get;set;}
        public int WrapperPid {get;set;}
        public bool JobMembershipAndDrain {get;set;}
        public bool OwnedSessionAndStop {get;set;}
        public bool BeforeAndAfterProducerLossProved {get;set;}
        public bool SameHeldAndIndependentlyReopenedFileId {get;set;}
        public bool RegistryCleanupProved {get;set;}
        public long[] ProducerLoss {get;set;}=Array.Empty<long>();
        public List<string> Source {get;set;}=new();
        public List<string> Destination {get;set;}=new();
        public List<string> Outside {get;set;}=new();
        public List<string> Module {get;set;}=new();
        public List<string> Registry {get;set;}=new();
    }

    private static void Plain(string path)
    {
        var i=new FileInfo(path);
        Need(i.Exists&&!i.Attributes.HasFlag(FileAttributes.ReparsePoint)&&i.LinkTarget is null,"unproved_owned_input_path");
    }

    private static void Root(string d)
    {
        for (DirectoryInfo p=new DirectoryInfo(d);p!=null;p=p.Parent)
            Need(p.Exists&&!p.Attributes.HasFlag(FileAttributes.ReparsePoint)&&p.LinkTarget is null,"unproved_owned_directory");
    }

    private static string Hash(string path)
    {
        using var file=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read);
        return Convert.ToHexString(SHA256.HashData(file)).ToLowerInvariant();
    }

    private static Input Open(string root,string path)
    {
        Plain(path);
        Need(new FileInfo(path).Length is >0 and <=16384,"fixture_input_bound");
        var q=JsonSerializer.Deserialize<Input>(File.ReadAllBytes(path),new JsonSerializerOptions {
            UnmappedMemberHandling=System.Text.Json.Serialization.JsonUnmappedMemberHandling.Disallow
        });
        Need(q != null && q.TraceSha256!=null&&q.TraceSha256.Length==64&&q.TraceSha256.All(Uri.IsHexDigit)&&
             q.ChildPid>1&&q.WrapperPid>1&&q.ChildPid!=q.WrapperPid&&q.JobMembershipAndDrain&&q.OwnedSessionAndStop&&
             q.BeforeAndAfterProducerLossProved&&q.SameHeldAndIndependentlyReopenedFileId&&q.RegistryCleanupProved&&
             q.ProducerLoss!=null&&q.ProducerLoss.Length==3&&q.ProducerLoss.All(x=>x==0),"fixture_controller_receipt_unproved");
        foreach(var group in new[]{q.Source,q.Destination,q.Outside,q.Module,q.Registry})
            Need(group is not null&&group.Count is >=1 and <=4&&group.Distinct(StringComparer.OrdinalIgnoreCase).Count()==group.Count&&
                 group.All(x=>x!=null&&x.Length<=2048&&x.IndexOf('\0')<0),"exact_fixture_aliases_unproved");
        Need(In(Path.Combine(root,"inside","held-source.fixture"),q.Source)&&
             In(Path.Combine(root,"outside-decoy","held-moved.fixture"),q.Destination)&&
             In(Path.Combine(root,"outside-decoy","independent-outside.fixture"),q.Outside)&&
             !q.Source.Any(x=>In(x,q.Destination)||In(x,q.Outside))&&
             !q.Destination.Any(x=>In(x,q.Outside)),"expected_distinct_fixture_paths_unproved");
        return q;
    }

    private static T Single<T>(IReadOnlyList<T> group,Func<T,bool> match)
    {
        Need(group.Count<=180_000,"provider_row_budget");
        var found=group.Where(match).Take(2).ToArray();
        Need(found.Length==1,"expected_single_native_witness");
        return found[0];
    }

    public static int Read(string root)
    {
        string stage=Path.GetFullPath(root);
        Root(stage);
        string temp=Path.GetFullPath(Environment.GetEnvironmentVariable("RUNNER_TEMP")??"");
        string run=Environment.GetEnvironmentVariable("GITHUB_RUN_ID")??"";
        Need(System.Text.RegularExpressions.Regex.IsMatch(run,@"^[1-9][0-9]{0,19}$")&&
             Eq(Path.GetDirectoryName(stage),Path.TrimEndingDirectorySeparator(temp))&&
             System.Text.RegularExpressions.Regex.IsMatch(Path.GetFileName(stage),"^portable-wpt-fixture-"+run+"-[0-9a-f]{32}$"),
             "outside_authorized_fixture");
        string proof=Path.Combine(stage,"typed-verified-input.json");
        string etl=Path.Combine(stage,"fixture.etl");
        Plain(etl);
        var q=Open(stage,proof);
        Need(new FileInfo(etl).Length is >0 and <64L*1024*1024&&Eq(Hash(etl),q.TraceSha256),
             "fixture_trace_hash_or_budget");
        string toolkit=Path.Combine(AppContext.BaseDirectory,"wpt");
        Root(toolkit);
        Root(Path.Combine(toolkit,"Catalog"));
        using(var trace=TraceProcessor.Create(etl,new TraceProcessorSettings {
            AllowLostEvents=false, AllowTimeInversion=false, ToolkitPath=toolkit,
            CatalogPath=Path.Combine(toolkit,"Catalog"), SuppressFirstTimeSetupMessage=true
        }))
        {
            var meta=trace.UseMetadata();
            Need(meta.LostEventCount==0&&meta.LostBufferCount==0&&!meta.Is32Bit&&meta.StopTime>meta.StartTime,
                 "finalized_capture_loss_or_invalid_clock");
            var proc=trace.UseProcesses();
            var file=trace.UseFileIOData();
            var registry=trace.UseRegistryData();
            var statistics=trace.UseTraceStatistics();
            trace.Process();
            Need(meta.LostEventCount==0&&meta.LostBufferCount==0&&Eq(Path.GetFullPath(meta.TracePath),etl)&&
                 statistics.Result.ClassicProviders.Count>0,"verification_of_finalized_bytes");
            var parent=Single(proc.Result.Processes,p=>p.Id==q.WrapperPid&&p.CreateTime.HasValue&&p.ExitTime.HasValue&&p.ExitCode==0);
            var child=Single(proc.Result.Processes,p=>p.Id==q.ChildPid&&p.ParentId==q.WrapperPid&&Actor(p.Parent,parent)&&
                p.CreateTime.HasValue&&p.ExitTime.HasValue&&p.ExitCode==0&&p.ObjectAddress.UnsignedValue!=0);
            long lo=Time(child.CreateTime.Value),hi=Time(child.ExitTime.Value);
            Need(Time(parent.CreateTime.Value)<lo&&lo<hi&&hi<Time(parent.ExitTime.Value),"fixture_process_lifetime_unproved");
            var image=Single(child.Images,p=>p.LoadTime.HasValue&&Actor(p.Process,child)&&In(p.Path,q.Module)&&
                During(p.LoadTime.Value,p.LoadTime.Value,lo,hi));
            var fd=file.Result;
            bool Operation(IFileActivity x,List<string> names) => In(x.Path,names)&&Actor(x.IssuingProcess,child)&&
                x.IssuingThread!=null&&Actor(x.IssuingThread.Process,child)&&x.FileObject.UnsignedValue!=0&&
                x.ErrorCode==0&&During(x.StartTime,x.StopTime,lo,hi);
            var write=Single(fd.WriteFileActivity,x=>Operation(x,q.Source));
            var rename=Single(fd.RenameFileActivity,x=>(Operation(x,q.Source)||Operation(x,q.Destination))&&
                x.FileObject.UnsignedValue==write.FileObject.UnsignedValue&&Time(x.StartTime)>Time(write.StopTime));
            var read=Single(fd.ReadFileActivity,x=>Operation(x,q.Destination)&&x.FileObject.UnsignedValue==write.FileObject.UnsignedValue&&
                Time(x.StartTime)>Time(rename.StopTime));
            var outside=Single(fd.WriteFileActivity,x=>Operation(x,q.Outside)&&x.FileObject.UnsignedValue!=write.FileObject.UnsignedValue&&
                Time(x.StartTime)>Time(read.StopTime));
            var set=Single(registry.Result.ValueOperations,x=>In(x.Key,q.Registry)&&Eq(x.Value,"Witness")&&
                x.Operation==RegistryOperation.NtSetValueKey&&x.ErrorCode==0&&Actor(x.Process,child)&&x.Thread!=null&&
                Actor(x.Thread.Process,child)&&During(x.StartTime,x.StopTime,lo,hi));
        }
        Need(Eq(Hash(etl),q.TraceSha256),"fixture_trace_changed_during_read");
        // No raw paths/PIDs/keys/file addresses in this result. A passing
        // synthetic write does not certify any Portable process or product.
        Console.WriteLine("PORTABLE_TRACEPROCESSING_STAGE={\"fixture\":\"CORRELATED_SYNTHETIC_ONLY\",\"product\":\"NOT_RUN\",\"held_rename_and_destination\":true,\"issue_actor\":true,\"outside_positive\":true,\"registry_positive\":true,\"image_positive\":true,\"producer_loss\":0,\"final_lost_events\":0,\"final_lost_buffers\":0}");
        return 0;
    }
}
