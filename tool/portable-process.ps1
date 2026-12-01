# Project-owned R20 subprocess lifetime helper. Windows PowerShell 5.1 / .NET 4.x.
# Callers MUST validate executable, code inputs, cwd and this file before loading it.
# No credentials, command-line contents or captured output are included in errors.
function Initialize-PortableProcessJob {
    param([Parameter(Mandatory=$true)][string]$PackageRoot,[hashtable]$FailureContext = @{})
    $FailureContext.Step = 'helper-cache'
    if ('CodexPortable.ProcessJobR20' -as [type]) { return }
    $FailureContext.Step = 'helper-root'
    $root = [IO.Path]::GetFullPath($PackageRoot).TrimEnd('\')
    $tempRoot = Join-Path $root 'tmp'
    foreach ($path in @($root, $tempRoot)) {
        $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop
        if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unsafe process-helper build directory.' }
    }
    $FailureContext.Step = 'helper-scratch'
    $build = Join-Path $tempRoot ('process-build-' + [Guid]::NewGuid().ToString('N'))
    if (Test-Path -LiteralPath $build) { throw 'Process-helper build directory already exists.' }
    [void][IO.Directory]::CreateDirectory($build)
    $oldTemp = $env:TEMP; $oldTmp = $env:TMP
    try {
        $env:TEMP = $build; $env:TMP = $build
        $FailureContext.Step = 'compiler-source'
        $source = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
namespace CodexPortable {
    public sealed class ProcessJobR20 : IDisposable {
        [StructLayout(LayoutKind.Sequential)] struct BasicLimits {
            public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
        }
        // JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION (class 1). Only query the
        // privately owned job; no process enumeration, paths or command lines.
        [StructLayout(LayoutKind.Sequential)] struct BasicAccounting {
            public long TotalUserTime, TotalKernelTime, ThisPeriodTotalUserTime, ThisPeriodTotalKernelTime;
            public uint TotalPageFaultCount, TotalProcesses, ActiveProcesses, TotalTerminatedProcesses;
        }
        [StructLayout(LayoutKind.Sequential)] struct IoCounters {
            public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount;
            public ulong ReadTransferCount, WriteTransferCount, OtherTransferCount;
        }
        [StructLayout(LayoutKind.Sequential)] struct ExtendedLimits {
            public BasicLimits BasicLimitInformation;
            public IoCounters IoInfo;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
        static extern IntPtr CreateJobObject(IntPtr attributes, string name);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool SetInformationJobObject(IntPtr job, int type, ref ExtendedLimits info, uint size);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool TerminateJobObject(IntPtr job, uint code);
        [DllImport("kernel32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool CloseHandle(IntPtr handle);
        IntPtr handle;
        public ProcessJobR20() {
            handle = CreateJobObject(IntPtr.Zero, null);
            if (handle == IntPtr.Zero) {
                var failure = new Win32Exception();
                failure.Data["PortableNativeStep"] = "create-job"; throw failure;
            }
            ExtendedLimits limits = new ExtendedLimits();
            limits.BasicLimitInformation.LimitFlags = 0x2000; // KILL_ON_JOB_CLOSE
            if (!SetInformationJobObject(handle, 9, ref limits, (uint)Marshal.SizeOf(typeof(ExtendedLimits)))) {
                int error = Marshal.GetLastWin32Error(); Dispose();
                var failure = new Win32Exception(error);
                failure.Data["PortableNativeStep"] = "job-limits"; throw failure;
            }
        }
        public void Attach(IntPtr process) {
            if (!AssignProcessToJobObject(handle, process)) throw new Win32Exception();
        }
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool QueryInformationJobObject(IntPtr job, int type, out BasicAccounting info, uint size, IntPtr returned);
        public uint[] GetProcessCounts() {
            if (handle == IntPtr.Zero) throw new ObjectDisposedException("ProcessJobR20");
            BasicAccounting info;
            if (!QueryInformationJobObject(handle, 1, out info, (uint)Marshal.SizeOf(typeof(BasicAccounting)), IntPtr.Zero))
                throw new Win32Exception();
            return new uint[] { info.TotalProcesses, info.ActiveProcesses };
        }
        // Optional finite synthetic-fixture observation. Query only this
        // private job, never the machine's process table. Hold exact handles
        // until after termination so a recycled PID cannot prove cleanup.
        [DllImport("kernel32.dll", SetLastError=true, EntryPoint="QueryInformationJobObject")]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool QueryJobList(IntPtr job, int type, IntPtr info, uint size, IntPtr returned);
        [DllImport("kernel32.dll", SetLastError=true)]
        static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool IsProcessInJob(IntPtr process, IntPtr job, [MarshalAs(UnmanagedType.Bool)] out bool inJob);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true, SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool QueryFullProcessImageNameW(IntPtr process, uint flags, System.Text.StringBuilder image, ref uint size);
        [DllImport("kernel32.dll", SetLastError=true)]
        static extern uint WaitForSingleObject(IntPtr process, uint timeout);

        public sealed class Member : IDisposable {
            IntPtr process;
            public uint Id { get; private set; }
            public string Kind { get; private set; }
            internal Member(IntPtr h, uint pid, string kind) { process=h; Id=pid; Kind=kind; }
            public bool WaitExited(int milliseconds) {
                uint result=WaitForSingleObject(process, (uint)milliseconds);
                if (result==0) return true;
                if (result==258) return false;
                throw new Win32Exception();
            }
            public void Dispose() {
                IntPtr old=process; process=IntPtr.Zero;
                if(old!=IntPtr.Zero) CloseHandle(old);
                GC.SuppressFinalize(this);
            }
            ~Member() { Dispose(); }
        }

        public Member[] CaptureFixtureMembers(string expectedExecutable) {
            if (handle == IntPtr.Zero) throw new ObjectDisposedException("ProcessJobR20");
            // JOB_OBJECT_BASIC_PROCESS_ID_LIST (class 3): two DWORD counts
            // followed by ULONG_PTR entries. A fixture with >64 members is
            // an unexpected process tree, not a partial successful snapshot.
            const int max=64;
            int size=8+max*IntPtr.Size;
            IntPtr buffer=Marshal.AllocHGlobal(size);
            var members=new System.Collections.Generic.List<Member>();
            try {
                if (!QueryJobList(handle, 3, buffer, (uint)size, IntPtr.Zero)) throw new Win32Exception();
                int assigned=Marshal.ReadInt32(buffer,0), listed=Marshal.ReadInt32(buffer,4);
                if (listed<1 || listed>max || assigned!=listed) throw new InvalidOperationException("Incomplete fixture job membership.");
                var seen=new System.Collections.Generic.HashSet<uint>();
                string conhost=System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "conhost.exe");
                for(int i=0;i<listed;i++) {
                    long raw=Marshal.ReadIntPtr(buffer,8+i*IntPtr.Size).ToInt64();
                    if(raw<=0 || raw>uint.MaxValue || !seen.Add((uint)raw))
                        throw new InvalidOperationException("Invalid fixture job membership.");
                    IntPtr member=OpenProcess(0x00101000, false, (uint)raw); // SYNCHRONIZE | QUERY_LIMITED_INFORMATION
                    if(member==IntPtr.Zero) throw new Win32Exception();
                    try {
                        bool inJob;
                        if(!IsProcessInJob(member,handle,out inJob)) throw new Win32Exception();
                        if(!inJob) throw new InvalidOperationException("Fixture job membership changed.");
                        var image=new System.Text.StringBuilder(32768);
                        uint length=(uint)image.Capacity;
                        if(!QueryFullProcessImageNameW(member,0,image,ref length)) throw new Win32Exception();
                        string kind=String.Equals(image.ToString(), expectedExecutable, StringComparison.OrdinalIgnoreCase) ? "node" :
                            String.Equals(image.ToString(), conhost, StringComparison.OrdinalIgnoreCase) ? "conhost" : "other";
                        members.Add(new Member(member,(uint)raw,kind)); member=IntPtr.Zero;
                    } finally { if(member!=IntPtr.Zero) CloseHandle(member); }
                }
                return members.ToArray();
            } catch {
                foreach(var member in members) member.Dispose();
                throw;
            } finally { Marshal.FreeHGlobal(buffer); }
        }
        public void Terminate() {
            if (handle != IntPtr.Zero && !TerminateJobObject(handle, 1)) throw new Win32Exception();
        }
        public void Dispose() {
            IntPtr old = handle; handle = IntPtr.Zero;
            if (old != IntPtr.Zero) CloseHandle(old);
            GC.SuppressFinalize(this);
        }
        ~ProcessJobR20() { Dispose(); }
    }
    public sealed class SuspendedChildR20 : IDisposable {
        [StructLayout(LayoutKind.Sequential)] struct SecurityAttributes {
            public int Length; public IntPtr SecurityDescriptor;
            [MarshalAs(UnmanagedType.Bool)] public bool InheritHandle;
        }
        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct StartupInfo {
            public int cb; public string reserved, desktop, title;
            public uint x, y, xSize, ySize, xChars, yChars, fill, flags;
            public ushort show, reservedBytes; public IntPtr reservedPtr, input, output, error;
        }
        [StructLayout(LayoutKind.Sequential)] struct StartupInfoEx {
            public StartupInfo startup; public IntPtr attributes;
        }
        [StructLayout(LayoutKind.Sequential)] struct ProcessInfo {
            public IntPtr process, thread; public uint pid, tid;
        }
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool CreatePipe(out IntPtr read, out IntPtr write, ref SecurityAttributes sa, uint size);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool SetHandleInformation(IntPtr handle, uint mask, uint flags);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true, SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool CreateProcessW(string application, System.Text.StringBuilder command,
            IntPtr processAttributes, IntPtr threadAttributes, bool inherit, uint flags,
            IntPtr environment, string cwd, ref StartupInfoEx startup, out ProcessInfo process);
        [DllImport("kernel32.dll", SetLastError=true)]
        static extern uint ResumeThread(IntPtr thread);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool TerminateProcess(IntPtr process, uint code);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool UpdateProcThreadAttribute(IntPtr list, uint flags, IntPtr attribute,
            IntPtr value, IntPtr size, IntPtr previous, IntPtr returnedSize);
        [DllImport("kernel32.dll")]
        static extern void DeleteProcThreadAttributeList(IntPtr list);
        [DllImport("kernel32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool CloseHandle(IntPtr handle);
        static void Close(ref IntPtr value) { IntPtr h=value; value=IntPtr.Zero; if(h!=IntPtr.Zero) CloseHandle(h); }
        [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
        [DllImport("kernel32.dll", SetLastError=true)] static extern IntPtr GetStdHandle(int kind);
        [DllImport("kernel32.dll", SetLastError=true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool DuplicateHandle(IntPtr sourceProcess, IntPtr source, IntPtr targetProcess,
            out IntPtr duplicate, uint access, bool inherit, uint options);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
        static extern IntPtr CreateFile(string name, uint access, uint share, ref SecurityAttributes sa,
            uint disposition, uint attributes, IntPtr template);
        static IntPtr InheritStandardHandle(int kind, bool input) {
            IntPtr source=GetStdHandle(kind), duplicate;
            if(source!=IntPtr.Zero && source!=new IntPtr(-1)) {
                IntPtr process=GetCurrentProcess();
                if(!DuplicateHandle(process,source,process,out duplicate,0,true,2)) throw new Win32Exception();
                return duplicate;
            }
            // A GUI caller may have no standard stream. Supply NUL, never a host file.
            var sa=new SecurityAttributes {Length=Marshal.SizeOf(typeof(SecurityAttributes)),InheritHandle=true};
            duplicate=CreateFile("NUL",input ? 0x80000000u : 0x40000000u,3,ref sa,3,0,IntPtr.Zero);
            if(duplicate==new IntPtr(-1)) throw new Win32Exception();
            return duplicate;
        }
        static System.IO.FileStream Own(ref IntPtr value, System.IO.FileAccess access) {
            var handle = new Microsoft.Win32.SafeHandles.SafeFileHandle(value, true); value=IntPtr.Zero;
            try { return new System.IO.FileStream(handle, access, 4096, false); }
            catch { handle.Dispose(); throw; }
        }
        System.Diagnostics.Process process;
        public System.IO.StreamWriter StandardInput { get; private set; }
        public System.IO.StreamReader StandardOutput { get; private set; }
        public System.IO.StreamReader StandardError { get; private set; }
        public bool HasExited { get { return process.HasExited; } }
        public int ExitCode { get { return process.ExitCode; } }
        public SuspendedChildR20(System.Diagnostics.ProcessStartInfo info, ProcessJobR20 job) {
            bool capture=info.RedirectStandardInput || info.RedirectStandardOutput || info.RedirectStandardError;
            string step = "capture-contract";
            IntPtr childIn=IntPtr.Zero, parentIn=IntPtr.Zero, childOut=IntPtr.Zero, parentOut=IntPtr.Zero;
            IntPtr childErr=IntPtr.Zero, parentErr=IntPtr.Zero, env=IntPtr.Zero, handles=IntPtr.Zero;
            StartupInfoEx start=new StartupInfoEx(); ProcessInfo pi=new ProcessInfo(); bool attributeReady=false;
            try {
                if(capture && !(info.RedirectStandardInput && info.RedirectStandardOutput && info.RedirectStandardError))
                    throw new ArgumentException("All three streams must be redirected together.");
                uint flags=0x00000004 | 0x00000400; // CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT
                start.startup.cb=Marshal.SizeOf(typeof(StartupInfo));
                if(info.CreateNoWindow) flags |= 0x08000000;
                if(capture) {
                    step = "pipe-create";
                    var sa=new SecurityAttributes {Length=Marshal.SizeOf(typeof(SecurityAttributes)),InheritHandle=true};
                    if(!CreatePipe(out childIn,out parentIn,ref sa,0) ||
                       !CreatePipe(out parentOut,out childOut,ref sa,0) ||
                       !CreatePipe(out parentErr,out childErr,ref sa,0)) throw new Win32Exception();
                    step = "pipe-inheritance";
                    foreach(IntPtr h in new[]{parentIn,parentOut,parentErr})
                        if(!SetHandleInformation(h,1,0)) throw new Win32Exception();
                    step = "pipe-wrap";
                    StandardInput=new System.IO.StreamWriter(Own(ref parentIn,System.IO.FileAccess.Write),new System.Text.UTF8Encoding(false));
                    StandardOutput=new System.IO.StreamReader(Own(ref parentOut,System.IO.FileAccess.Read),info.StandardOutputEncoding ?? System.Text.Encoding.UTF8);
                    StandardError=new System.IO.StreamReader(Own(ref parentErr,System.IO.FileAccess.Read),info.StandardErrorEncoding ?? System.Text.Encoding.UTF8);
                } else {
                    // Forward existing console or pipe handles explicitly. CREATE_NO_WINDOW
                    // otherwise drops MCP stdio, and generic inheritance leaks other handles.
                    step = "inherit-stdio";
                    childIn=InheritStandardHandle(-10,true);
                    childOut=InheritStandardHandle(-11,false);
                    childErr=InheritStandardHandle(-12,false);
                }
                {
                    start.startup.flags=0x100; // STARTF_USESTDHANDLES
                    start.startup.input=childIn; start.startup.output=childOut; start.startup.error=childErr;
                    step = "attributes-size";
                    IntPtr size=IntPtr.Zero;
                    InitializeProcThreadAttributeList(IntPtr.Zero,1,0,ref size);
                    if(size==IntPtr.Zero) throw new Win32Exception();
                    step = "attributes-init";
                    start.attributes=Marshal.AllocHGlobal(size);
                    if(!InitializeProcThreadAttributeList(start.attributes,1,0,ref size)) throw new Win32Exception();
                    attributeReady=true;
                    step = "attributes-update";
                    handles=Marshal.AllocHGlobal(IntPtr.Size*3);
                    Marshal.WriteIntPtr(handles,0,childIn); Marshal.WriteIntPtr(handles,IntPtr.Size,childOut);
                    Marshal.WriteIntPtr(handles,IntPtr.Size*2,childErr);
                    if(!UpdateProcThreadAttribute(start.attributes,0,new IntPtr(0x20002),handles,
                        new IntPtr(IntPtr.Size*3),IntPtr.Zero,IntPtr.Zero)) throw new Win32Exception();
                    flags |= 0x00080000; // EXTENDED_STARTUPINFO_PRESENT, explicit std-handle allowlist
                    start.startup.cb=Marshal.SizeOf(typeof(StartupInfoEx));
                }
                step = "environment";
                var keys=new System.Collections.Generic.List<string>();
                foreach(string key in info.EnvironmentVariables.Keys) keys.Add(key);
                keys.Sort(StringComparer.OrdinalIgnoreCase);
                var block=new System.Text.StringBuilder();
                foreach(string key in keys) {
                    string value=info.EnvironmentVariables[key] ?? "";
                    if(key.IndexOf('\0')>=0 || value.IndexOf('\0')>=0) throw new ArgumentException("Invalid environment.");
                    block.Append(key).Append('=').Append(value).Append('\0');
                }
                block.Append('\0'); if(keys.Count==0) block.Append('\0');
                env=Marshal.StringToHGlobalUni(block.ToString());
                step = "create-process";
                if(info.FileName.IndexOf('"')>=0 || info.FileName.IndexOf('\0')>=0) throw new ArgumentException("Invalid executable.");
                var command=new System.Text.StringBuilder("\""+info.FileName+"\" "+info.Arguments);
                if(!CreateProcessW(info.FileName,command,IntPtr.Zero,IntPtr.Zero,true,flags,env,
                    info.WorkingDirectory,ref start,out pi)) throw new Win32Exception();
                // No child instructions execute before it belongs to the kill-on-close job.
                step = "job-attach";
                job.Attach(pi.process);
                step = "process-handle";
                process=System.Diagnostics.Process.GetProcessById((int)pi.pid);
                // Cache a handle while the child is still suspended: even instant exit is observable.
                IntPtr cached=process.Handle;
                Close(ref childIn); Close(ref childOut); Close(ref childErr);
                step = "resume-thread";
                if(ResumeThread(pi.thread)==0xffffffff) throw new Win32Exception();
            } catch (Exception failure) {
                failure.Data["PortableNativeStep"] = step;
                if(pi.process!=IntPtr.Zero) TerminateProcess(pi.process,1);
                Dispose(); throw;
            } finally {
                Close(ref pi.thread); Close(ref pi.process);
                Close(ref childIn); Close(ref childOut); Close(ref childErr);
                Close(ref parentIn); Close(ref parentOut); Close(ref parentErr);
                if(attributeReady) DeleteProcThreadAttributeList(start.attributes);
                if(start.attributes!=IntPtr.Zero) Marshal.FreeHGlobal(start.attributes);
                if(handles!=IntPtr.Zero) Marshal.FreeHGlobal(handles);
                if(env!=IntPtr.Zero) Marshal.FreeHGlobal(env);
            }
        }
        public void Kill() { process.Kill(); }
        public bool WaitForExit(int milliseconds) { return process.WaitForExit(milliseconds); }
        public void Dispose() {
            try { if(StandardInput!=null) StandardInput.BaseStream.Dispose(); } catch {}
            try { if(StandardOutput!=null) StandardOutput.Dispose(); } catch {}
            try { if(StandardError!=null) StandardError.Dispose(); } catch {}
            try { if(process!=null) process.Dispose(); } catch {}
        }
    }
}
'@
        if ($PSVersionTable.PSVersion.Major -le 5 -and [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
            # Framework CodeDOM uses ANSI temporary-directory/environment APIs.
            # Invoke the same system compiler with a Unicode ProcessStartInfo and
            # a UTF-8 response file instead; every generated byte stays in tmp.
            $FailureContext.Step = 'compiler-locate'
            $runtime = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
            $compiler = Join-Path $runtime 'csc.exe'
            if (-not [IO.File]::Exists($compiler)) { throw 'Required Windows framework compiler is unavailable.' }
            $FailureContext.Step = 'compiler-input'
            $sourcePath = Join-Path $build 'supervisor.cs'
            $assemblyPath = Join-Path $build 'supervisor.dll'
            $responsePath = Join-Path $build 'compiler.rsp'
            # CS1567 is automatic Win32 resource file generation failure.
            # An explicit .res bypasses that generation, per the C# compiler
            # contract. This temporary managed DLL is loaded from bytes, not
            # executed as an application. Its CLR identity and code are unchanged.
            # DWORD-aligned null header + RT_RCDATA(10)/ID 1/lang 0, "R20\0".
            # No manifest, executable code, path, or externally supplied data.
            $resourcePath = Join-Path $build 'supervisor.res'
            $resourceBytes = [Convert]::FromBase64String('AAAAACAAAAD//wAA//8AAAAAAAAAAAAAAAAAAAAAAAAEAAAAIAAAAP//CgD//wEAAAAAADAAAAAAAAAAAAAAAFIyMAA=')
            $resourceStream = [IO.File]::Open($resourcePath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try { $resourceStream.Write($resourceBytes, 0, $resourceBytes.Length) } finally { $resourceStream.Dispose() }
            $response = @('/nologo', '/target:library', '/optimize+', '/utf8output', '/nostdlib+',
                ('/win32res:"' + $resourcePath + '"'),
                ('/reference:"' + (Join-Path $runtime 'mscorlib.dll') + '"'),
                ('/reference:"' + (Join-Path $runtime 'System.dll') + '"'),
                ('/reference:"' + (Join-Path $runtime 'System.Core.dll') + '"'),
                ('/out:"' + $assemblyPath + '"'), ('"' + $sourcePath + '"')) -join "`r`n"
            foreach ($entry in @(@{ Path = $sourcePath; Text = $source }, @{ Path = $responsePath; Text = $response })) {
                $stream = [IO.File]::Open($entry.Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
                try {
                    $writer = New-Object IO.StreamWriter($stream, (New-Object Text.UTF8Encoding($true)))
                    try { $writer.Write($entry.Text) } finally { $writer.Dispose() }
                } finally { $stream.Dispose() }
            }
            $FailureContext.Step = 'compiler-start-info'
            $start = New-Object Diagnostics.ProcessStartInfo
            $start.FileName = $compiler
            $start.Arguments = '/noconfig @"' + $responsePath + '"'
            $start.WorkingDirectory = $build
            $start.UseShellExecute = $false; $start.CreateNoWindow = $true
            $start.RedirectStandardInput = $true; $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
            $start.StandardOutputEncoding = New-Object Text.UTF8Encoding($false)
            $start.StandardErrorEncoding = New-Object Text.UTF8Encoding($false)
            $start.EnvironmentVariables.Clear()
            $windows = [Environment]::GetFolderPath('Windows')
            $start.EnvironmentVariables['SystemRoot'] = $windows
            $start.EnvironmentVariables['WINDIR'] = $windows
            $start.EnvironmentVariables['PATH'] = $runtime + ';' + (Join-Path $windows 'System32')
            foreach ($name in @('TEMP','TMP','TMPDIR','HOME','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','ALLUSERSPROFILE')) {
                $start.EnvironmentVariables[$name] = $build
            }
            $compilerProcess = New-Object Diagnostics.Process
            $compilerProcess.StartInfo = $start
            try {
                $FailureContext.Step = 'compiler-start'
                if (-not $compilerProcess.Start()) { throw 'Process-helper compiler did not start.' }
                $FailureContext.Step = 'compiler-stdout-start'
                $compilerOut = $compilerProcess.StandardOutput.ReadToEndAsync()
                $FailureContext.Step = 'compiler-stderr-start'
                $compilerErr = $compilerProcess.StandardError.ReadToEndAsync()
                # The trusted compiler reads its response file, not stdin. Close
                # the empty raw pipe without a StreamWriter flush/preamble.
                $FailureContext.Step = 'compiler-stdin-eof'
                $compilerProcess.StandardInput.BaseStream.Dispose()
                $FailureContext.Step = 'compiler-wait'
                if (-not $compilerProcess.WaitForExit(30000)) {
                    $FailureContext.Reason = 'compiler-deadline'
                    throw 'Process-helper compilation exceeded its finite deadline.'
                }
                $FailureContext.Step = 'compiler-exit'
                $FailureContext.CompilerExit = [int]$compilerProcess.ExitCode
                $FailureContext.Step = 'compiler-read'
                $compilerText = $compilerOut.GetAwaiter().GetResult()
                $compilerError = $compilerErr.GetAwaiter().GetResult()
                $FailureContext.Step = 'compiler-exit'
                if ($FailureContext.CompilerExit -ne 0) {
                    $FailureContext.Reason = 'compiler-nonzero'
                    # Only fixed-format compiler diagnostic IDs; never source,
                    # filenames, command lines, compiler output or environment.
                    $ids = @([regex]::Matches(($compilerText + [char]10 + $compilerError),'(?i)\b(?:error|fatal error)\s+(CS[0-9]{4})\s*:') |
                        ForEach-Object { $_.Groups[1].Value.ToUpperInvariant() } |
                        Select-Object -Unique -First 4)
                    $FailureContext.CompilerCodes = $ids -join ','
                    throw ('Process-helper compilation failed; compiler exit code ' + $FailureContext.CompilerExit)
                }
            } finally {
                try { if (-not $compilerProcess.HasExited) { $compilerProcess.Kill(); [void]$compilerProcess.WaitForExit(5000) } } catch {}
                $compilerProcess.Dispose()
            }
            $FailureContext.Step = 'compiler-output'
            $assemblyItem = Get-Item -LiteralPath $assemblyPath -Force -ErrorAction Stop
            if ($assemblyItem.PSIsContainer -or ($assemblyItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
                ($assemblyItem.PSObject.Properties['LinkType'] -and $assemblyItem.LinkType) -or
                ([string]$assemblyItem.Mode).Contains('l') -or $assemblyItem.Length -le 0 -or $assemblyItem.Length -gt 4MB) {
                throw 'Unsafe process-helper compiler output.'
            }
            # Loading bytes avoids locking a DLL in the package temporary tree.
            $FailureContext.Step = 'compiler-load'
            [void][Reflection.Assembly]::Load([IO.File]::ReadAllBytes($assemblyPath))
            $FailureContext.Step = 'compiler-types'
            if (-not ('CodexPortable.ProcessJobR20' -as [type]) -or -not ('CodexPortable.SuspendedChildR20' -as [type])) {
                throw 'Process-helper compiler output lacks the required types.'
            }
        } else {
            $FailureContext.Step = 'compiler-addtype'
            Add-Type -TypeDefinition $source -ErrorAction Stop
        }
    } finally {
        $env:TEMP = $oldTemp; $env:TMP = $oldTmp
        # Only the compiler's own fresh, flat directory is eligible for deletion.
        try {
            # CodeDOM may remove its empty TempFiles directory itself.
            for ($cleanupAttempt = 0; $cleanupAttempt -lt 20 -and (Test-Path -LiteralPath $build); $cleanupAttempt++) {
                try {
                    $dir = Get-Item -LiteralPath $build -Force -ErrorAction Stop
                    if (-not $dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unsafe compiler output root.' }
                    $compilerSubdirectoryStillOwned = $false
                    foreach ($file in @(Get-ChildItem -LiteralPath $build -Force -ErrorAction Stop)) {
                        if (($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unsafe compiler output reparse point.' }
                        if ($file.PSIsContainer) { $compilerSubdirectoryStillOwned = $true; break }
                        [IO.File]::Delete($file.FullName)
                    }
                    if ($compilerSubdirectoryStillOwned) {
                        if ($cleanupAttempt -eq 19) { throw 'Compiler output subdirectory was not released in time.' }
                        Start-Sleep -Milliseconds 100
                        continue
                    }
                    [IO.Directory]::Delete($build, $false)
                } catch {
                    if ($_.Exception.Message -like 'Unsafe compiler output*' -or $cleanupAttempt -eq 19) { throw }
                    Start-Sleep -Milliseconds 100
                }
            }
        } catch { [Console]::Error.WriteLine('Process-helper compiler scratch was retained because safe cleanup failed: ' + $_.Exception.Message) }
    }
}

function Invoke-PortableProcess {
    param(
        [Parameter(Mandatory=$true)][Diagnostics.ProcessStartInfo]$StartInfo,
        [Parameter(Mandatory=$true)][string]$PackageRoot,
        [int]$TimeoutMs = 30000,
        [AllowEmptyString()][string]$InputText = '',
        [int]$MaxOutputChars = 4194304,
        [hashtable]$FailureContext = @{},
        [switch]$ObserveFixtureDeadline
    )
    # Invalid input must not leave a previous invocation's diagnostic behind.
    $FailureContext.Clear()
    if ($StartInfo.UseShellExecute) { throw 'Shell execution is not supported by the process supervisor.' }
    if ($TimeoutMs -lt 0 -or $MaxOutputChars -lt 1 -or $MaxOutputChars -gt 16777216 -or $InputText.Length -gt 8388608) { throw 'Invalid process resource limit.' }
    if ($TimeoutMs -eq 0 -and ($StartInfo.RedirectStandardOutput -or $StartInfo.RedirectStandardError -or $StartInfo.RedirectStandardInput)) { throw 'Captured processes require a finite deadline.' }
    $job = $null; $process = $null
    $fixtureMembers = @()
    $watch = [Diagnostics.Stopwatch]::new()
    $started = $false; $terminated = $false
    $setup = $true
    $stage = 'spawn'
    try {
        # Initialization and Job creation used to escape this error boundary.
        Initialize-PortableProcessJob -PackageRoot $PackageRoot -FailureContext $FailureContext
        # Successful initialization is not a compiler failure. Do not carry its
        # optional exit/code fields into a later Job or child failure.
        $FailureContext.Clear()
        $FailureContext.Step = 'job-create'
        $job = New-Object CodexPortable.ProcessJobR20 -ErrorAction Stop
        # Preserve the original child's finite IO deadline (not compiler time).
        $watch.Start()
        $FailureContext.Step = 'capture-setup'
        $stdout = New-Object Text.StringBuilder
        $stderr = New-Object Text.StringBuilder
        $outBuffer = New-Object char[] 4096; $errBuffer = New-Object char[] 4096
        $outTask = $null; $errTask = $null; $inTask = $null
        $outDone = -not $StartInfo.RedirectStandardOutput
        $errDone = -not $StartInfo.RedirectStandardError
        $inputStage = 2
        $setup = $false
        $process = New-Object CodexPortable.SuspendedChildR20 -ArgumentList $StartInfo,$job -ErrorAction Stop
        $started = $true
        if (-not $outDone) { $stage = 'stdout-start'; $outTask = $process.StandardOutput.ReadAsync($outBuffer, 0, $outBuffer.Length) }
        if (-not $errDone) { $stage = 'stderr-start'; $errTask = $process.StandardError.ReadAsync($errBuffer, 0, $errBuffer.Length) }
        if ($StartInfo.RedirectStandardInput) {
            if ($InputText.Length -eq 0) {
                # No payload and UTF-8 without BOM: deliver EOF without scheduling
                # an unnecessary write/flush against a child that can exit first.
                $stage = 'stdin-eof'
                $process.StandardInput.BaseStream.Dispose()
            } else {
                $stage = 'stdin-write'
                $inTask = $process.StandardInput.WriteAsync($InputText)
                $inputStage = 0
            }
        }
        while ($true) {
            if ($TimeoutMs -gt 0 -and $watch.ElapsedMilliseconds -ge $TimeoutMs) {
                $FailureContext.Reason = 'io-deadline'
                # Numeric snapshots only, before termination. Inherited stdio
                # is not observed by this supervisor: -1 means unobserved.
                $FailureContext.ElapsedMs = [long]$watch.ElapsedMilliseconds
                $FailureContext.DeadlineMs = $TimeoutMs
                $FailureContext.RootExited = -1
                $FailureContext.JobTotal = -1; $FailureContext.JobActive = -1
                $FailureContext.JobTerminateAccepted = -1; $FailureContext.RootWaitExited = -1
                $FailureContext.StdoutDone = -1; $FailureContext.StderrDone = -1
                $FailureContext.StdoutChars = -1; $FailureContext.StderrChars = -1
                $FailureContext.StdoutReadCompleted = -1; $FailureContext.StderrReadCompleted = -1
                $FailureContext.InputStage = -1
                if ($StartInfo.RedirectStandardOutput) {
                    $FailureContext.StdoutDone = [int]$outDone
                    $FailureContext.StdoutChars = $stdout.Length
                    if ($null -ne $outTask) { $FailureContext.StdoutReadCompleted = [int]$outTask.IsCompleted }
                }
                if ($StartInfo.RedirectStandardError) {
                    $FailureContext.StderrDone = [int]$errDone
                    $FailureContext.StderrChars = $stderr.Length
                    if ($null -ne $errTask) { $FailureContext.StderrReadCompleted = [int]$errTask.IsCompleted }
                }
                if ($StartInfo.RedirectStandardInput) { $FailureContext.InputStage = $inputStage }
                try { $FailureContext.RootExited = [int]$process.HasExited } catch {}
                try {
                    $counts = $job.GetProcessCounts()
                    $FailureContext.JobTotal = [long]$counts[0]
                    $FailureContext.JobActive = [long]$counts[1]
                } catch {}
                if ($ObserveFixtureDeadline) {
                    $FailureContext.FixtureMembers = @()
                    $FailureContext.FixtureJobActiveAfter = -1
                    $FailureContext.FixtureSnapshotComplete = $false
                    $FailureContext.FixtureSnapshotError = -1
                    try {
                        $fixtureMembers = @($job.CaptureFixtureMembers($StartInfo.FileName))
                        $FailureContext.FixtureSnapshotComplete = ($fixtureMembers.Count -eq $FailureContext.JobActive)
                        $FailureContext.FixtureSnapshotError = 0
                    } catch {
                        $snapshotCause = $_.Exception.GetBaseException()
                        if ($snapshotCause -is [ComponentModel.Win32Exception]) {
                            $FailureContext.FixtureSnapshotError = [int]$snapshotCause.NativeErrorCode
                        }
                    }
                }
                throw [TimeoutException]::new('Portable child exceeded its total IO deadline.')
            }
            if ($inputStage -lt 2 -and $inTask.IsCompleted) {
                $stage = if ($inputStage -eq 0) { 'stdin-write' } else { 'stdin-flush' }
                [void]$inTask.GetAwaiter().GetResult()
                if ($inputStage -eq 0) { $stage = 'stdin-flush'; $inTask = $process.StandardInput.FlushAsync(); $inputStage = 1 }
                else { $stage = 'stdin-close'; $process.StandardInput.Close(); $inputStage = 2 }
            }
            if (-not $outDone -and $outTask.IsCompleted) {
                $stage = 'stdout-read'
                $count = $outTask.GetAwaiter().GetResult()
                if ($count -eq 0) { $outDone = $true }
                else {
                    if ($stdout.Length + $count -gt $MaxOutputChars) { $FailureContext.Reason = 'stdout-limit'; throw 'Child stdout exceeded its limit.' }
                    [void]$stdout.Append($outBuffer, 0, $count)
                    $outTask = $process.StandardOutput.ReadAsync($outBuffer, 0, $outBuffer.Length)
                }
            }
            if (-not $errDone -and $errTask.IsCompleted) {
                $stage = 'stderr-read'
                $count = $errTask.GetAwaiter().GetResult()
                if ($count -eq 0) { $errDone = $true }
                else {
                    if ($stderr.Length + $count -gt $MaxOutputChars) { $FailureContext.Reason = 'stderr-limit'; throw 'Child stderr exceeded its limit.' }
                    [void]$stderr.Append($errBuffer, 0, $count)
                    $errTask = $process.StandardError.ReadAsync($errBuffer, 0, $errBuffer.Length)
                }
            }
            $stage = 'wait-exit'
            if ($process.HasExited) {
                if (-not $terminated) { $stage = 'job-terminate'; $job.Terminate(); $terminated = $true }
                if ($outDone -and $errDone) { break }
            }
            Start-Sleep -Milliseconds 10
        }
        $stage = 'exit-code'
        $result = [pscustomobject]@{ ExitCode = $process.ExitCode; StdOut = $stdout.ToString(); StdErr = $stderr.ToString() }
        $FailureContext.Clear()
        return $result
    } catch {
        # Keep structured, bounded facts separate from PowerShell's wrapper
        # exception text. Setup has the existing coarse spawn code; the detailed
        # step distinguishes compiler, Job Object, and actual native spawn.
        $cause = $_.Exception.GetBaseException()
        $step = if ($setup) { [string]$FailureContext.Step } else { $stage }
        $win32 = -1
        $ex = $_.Exception
        for ($depth = 0; $null -ne $ex -and $depth -lt 16; $depth++) {
            if ($ex -is [ComponentModel.Win32Exception]) { $win32 = [int]$ex.NativeErrorCode }
            if ($stage -eq 'spawn' -and $ex.Data.Contains('PortableNativeStep')) {
                $nativeStep = [string]$ex.Data['PortableNativeStep']
                if ($nativeStep -cin @('create-job','job-limits','capture-contract','pipe-create','pipe-inheritance','pipe-wrap','inherit-stdio',
                    'attributes-size','attributes-init','attributes-update','environment','create-process','job-attach','process-handle','resume-thread')) {
                    $step = $nativeStep
                }
            }
            $ex = $ex.InnerException
        }
        $kind = $cause.GetType().Name
        if ($kind -cnotmatch '\A[A-Za-z0-9]{1,64}\z') { $kind = 'Other' }
        $FailureContext.Failed = $true
        $FailureContext.Setup = $setup
        $FailureContext.Stage = $stage
        $FailureContext.Step = $step
        $FailureContext.Kind = $kind
        $FailureContext.HResult = [int]$cause.HResult
        $FailureContext.Win32 = $win32
        # Optional fields are absent before the compiler runs. Indexing is
        # StrictMode-safe, unlike property access on a missing hashtable key.
        if (-not $FailureContext.ContainsKey('Reason') -or [string]::IsNullOrEmpty([string]($FailureContext['Reason']))) { $FailureContext['Reason'] = 'exception' }
        if ($FailureContext.Reason -eq 'io-deadline' -and ($cause -is [TimeoutException] -or $_.Exception -is [TimeoutException])) {
            throw [TimeoutException]::new('Portable child exceeded its total IO deadline.')
        }
        throw ('Portable child failed stage={0} kind={1} hresult={2}; sensitive details suppressed.' -f $stage,$kind,$FailureContext.HResult)
    } finally {
        if ($null -ne $job) {
            try {
                $job.Terminate()
                if ($FailureContext.ContainsKey('JobTerminateAccepted')) { $FailureContext.JobTerminateAccepted = 1 }
            } catch {
                if ($FailureContext.ContainsKey('JobTerminateAccepted')) { $FailureContext.JobTerminateAccepted = 0 }
            }
            if ($ObserveFixtureDeadline -and $FailureContext.ContainsKey('FixtureMembers')) {
                # One bounded wait for the entire exact snapshot, while the
                # job is still open. An unverified identity or unsignaled
                # process must fail the fixture; never kill by recycled PID.
                $cleanupWatch = [Diagnostics.Stopwatch]::StartNew()
                try {
                    $observed = @()
                    foreach ($member in $fixtureMembers) {
                        $exited = $false
                        try { $exited = $member.WaitExited([int][Math]::Max(0L, 2000L - $cleanupWatch.ElapsedMilliseconds)) }
                        catch {}
                        $observed += [pscustomobject]@{Id=$member.Id;Kind=$member.Kind;Exited=$exited}
                    }
                    $FailureContext.FixtureMembers = $observed
                    # Accounting can lag a signaled process handle. Poll only
                    # within the same observation budget, with the job open.
                    do {
                        $after = $job.GetProcessCounts()
                        $FailureContext.FixtureJobActiveAfter = [long]$after[1]
                        $FailureContext.FixtureJobTotalAfter = [long]$after[0]
                        if ($after[1] -eq 0 -or $cleanupWatch.ElapsedMilliseconds -ge 2000) { break }
                        Start-Sleep -Milliseconds 10
                    } while ($true)
                } catch {}
                finally {
                    foreach ($member in $fixtureMembers) { try { $member.Dispose() } catch {} }
                    $cleanupWatch.Stop()
                }
            }
            try { $job.Dispose() } catch {}
        }
        if ($started) {
            try { if (-not $process.HasExited) { $process.Kill() } } catch {}
            try {
                $rootWaitExited = $process.WaitForExit(2000)
                if ($FailureContext.ContainsKey('RootWaitExited')) { $FailureContext.RootWaitExited = [int]$rootWaitExited }
            } catch {}
            # Close raw stdin without another blocking StreamWriter flush.
            try { if ($StartInfo.RedirectStandardInput) { $process.StandardInput.BaseStream.Dispose() } } catch {}
            try { if ($StartInfo.RedirectStandardOutput) { $process.StandardOutput.Dispose() } } catch {}
            try { if ($StartInfo.RedirectStandardError) { $process.StandardError.Dispose() } } catch {}
        }
        try { if ($null -ne $process) { $process.Dispose() } } catch {}
        $watch.Stop()
    }
}
