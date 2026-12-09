"""Unarmed, build-only Windows preparer. Consumes public, pre-staged exact inputs."""
from __future__ import annotations
import base64, hashlib, json, os, re, shutil, stat, subprocess, sys, zipfile
from pathlib import Path, PurePosixPath

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import typed_controller as t

SDK_FILENAME="dotnet-sdk-10.0.405-win-x64.zip"
SDK_SIZE=303609984
SDK_SHA512="0f6f74b00a3a610520f722ae54ef00fdd5039df797eae23f42ed705a0d7d156759ca4aedbf888f5039d60d75e9a547e330e03e3f73a567a06c519fb09237c282"
SDK_MEMBERS=5578
SDK_COMPONENT_PINS={
    "dotnet.exe":t.NATIVE_DOTNET_SHA,
    "host/fxr/10.0.16/hostfxr.dll":"a9079f418d751ceb5242da26c18eebc902cf7d6a5f736cccaad0da050fd9ab12",
    "sdk/10.0.405/MSBuild.dll":"509fad58509c15f04db84c75d5e88f8e40766819b9cb051dfba8e8aef8e7bfca",
    "sdk/10.0.405/Roslyn/bincore/csc.dll":"74086c14eeabdd5d9ab7e071c39b2a83ce05e8d232a1aab95009ab56f50412cf",
    "shared/Microsoft.NETCore.App/10.0.16/coreclr.dll":"14e0754bf3a6ac6643d16b1813ac716eb20193ec741e2614c73f1b6e3b4495b2",
}
PACKAGE_LOCK="sealed-nupkg-input-lock.json"
TOOLKIT_LOCK="sealed-toolkit-x64-full-copy-map.json"
PROJECT_FILES=("global.json","FixtureApiPreflight.csproj","NuGet.Config","Program.cs","TraceFixtureReader.cs")
BUILD_STAGE="INPUT"
BUILD_TAGS=("SDK_EXPANSION","SDK_VERSION","SIGNATURES","FIRST_RESTORE","EXACT_GRAPH","LOCKED_RESTORE","COMPILE","OUTPUT_MAP","DONE")

def report(stage,ok):
    global BUILD_STAGE
    if stage not in BUILD_TAGS or type(ok) is not bool:t.stop("BUILD_STAGE_LABEL")
    BUILD_STAGE=stage
    print("PORTABLE_TYPED_BUILD_STAGE="+json.dumps({"state":stage,"ok":ok},sort_keys=True,separators=(",",":")),flush=True)

def later(stage,op):
    global BUILD_STAGE
    BUILD_STAGE=stage
    v=op()
    report(stage,True)
    return v

def hash_as(path, algorithm, cap):
    s=t.normal_path(path)
    if not 0<s.st_size<=cap:t.stop("SIGNED_INPUT_BYTE_LIMIT")
    with path.open("rb") as f:return hashlib.file_digest(f,algorithm).hexdigest(),s.st_size

def archive_plan(entries):
    """Validate full DOS path namespace before consuming any member."""
    entries=list(entries)
    if not 0<len(entries)<=SDK_MEMBERS:t.stop("SDK_MEMBER_COUNT")
    seen={}
    actual={}
    total=0
    for e in entries:
        name=e.filename
        if (len(name)>235 or "\\" in name or e.flag_bits&1 or
            stat.S_ISLNK((e.external_attr>>16)&0xffff) or e.external_attr&0x400):
            t.stop("SDK_MEMBER_ATTRIBUTES")
        segments=name.rstrip("/").split("/")
        if any(not s or s in {".",".."} or s[-1] in ". " or any(
            ord(c)<32 or c in '<>:"|?*' for c in s) or re.fullmatch(
            r"(?:con|prn|aux|nul|clock\$|com[0-9¹²³]|lpt[0-9¹²³])(?:\..*)?",s,re.I) for s in segments):
            t.stop("SDK_MEMBER_PATH")
        for i in range(1,len(segments)+1):
            parts=segments[:i]
            raw="/".join(parts)
            key=raw.casefold()
            dir=i<len(segments) or e.is_dir()
            if key in seen and seen[key]!=(raw,dir):t.stop("SDK_NAME_COLLISION")
            seen[key]=(raw,dir)
            if i==len(segments):
                if key in actual:t.stop("SDK_DUPLICATE_MEMBER")
                actual[key]=e
        total+=e.file_size
        if not 0<=e.file_size<=96*1024**2 or total>1024**3:
            t.stop("SDK_EXPANDED_BYTE_LIMIT")
    return list(actual.values())

def expand_sdk(src, target):
    actual,length=hash_as(src,"sha512",SDK_SIZE)
    if length!=SDK_SIZE or actual!=SDK_SHA512:t.stop("OFFICIAL_SDK_ARCHIVE_DIGEST")
    with zipfile.ZipFile(src) as z:
        plan=archive_plan(z.infolist())
        if len(plan)!=SDK_MEMBERS:t.stop("SDK_EXACT_MEMBER_COUNT")
        target.mkdir(exist_ok=False)
        for entry in plan:
            p=target.joinpath(*PurePosixPath(entry.filename).parts)
            if len(str(p))>=243:t.stop("SDK_HOST_PATH_LIMIT")
            if entry.is_dir():
                p.mkdir(parents=True,exist_ok=True);t.normal_path(p,directory=True)
            else:
                p.parent.mkdir(parents=True,exist_ok=True)
                t.normal_path(p.parent,directory=True)
                with z.open(entry) as source,p.open("xb") as f:
                    shutil.copyfileobj(source,f,length=256*1024)
                if t.normal_path(p).st_size!=entry.file_size:t.stop("SDK_EXTRACTED_SIZE")
    for path,pin in SDK_COMPONENT_PINS.items():
        if t.sha(target/path,cap=96*1024**2)!=pin:t.stop("OFFICIAL_SDK_COMPONENT_DIGEST")

def package_inputs(src, feed, spec):
    if len(spec)!=26:t.stop("PACKAGE_CLOSURE_COUNT")
    t.normal_path(src,directory=True)
    expected={}
    for package,v in spec.items():
        if (not re.fullmatch(r"(?:microsoft\.windows\.eventtracing\.[a-z.]+|system\.memory|system\.security\.principal\.windows)",package)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",v["version"])):
            t.stop("SEALED_PACKAGE_NAME")
        expected[f"{package}.{v['version']}.nupkg"]=v
    if set(expected)!={x.name for x in src.iterdir()}:t.stop("EXACT_PACKAGE_INPUT_SET")
    feed.mkdir(exist_ok=False)
    dlls={}
    for name,v in expected.items():
        source=src/name
        hh,size=hash_as(source,"sha512",32*1024**2)
        if (size!=v["size"] or hh!=v["sha512"] or t.sha(source,cap=32*1024**2)!=v["sha256"]):
            t.stop("SEALED_NUPKG_DIGEST")
        target=feed/name
        with source.open("rb") as fi,target.open("xb") as fo:shutil.copyfileobj(fi,fo,256*1024)
        if t.sha(target,cap=32*1024**2)!=v["sha256"]:t.stop("MATERIALIZED_PACKAGE_DIGEST")
        # These are Windows EventTracing library inputs already verified by
        # signature. No handling of, or claiming coverage for, arbitrary libs.
        with zipfile.ZipFile(target) as zz:
            for member in zz.namelist():
                m=re.fullmatch(r"lib/netstandard2\.0/(Microsoft\.Windows\.EventTracing\.[A-Za-z.0-9]+\.dll)",member)
                if m:
                    k=m[1].casefold()
                    if k in dlls:t.stop("SIGNED_DLL_DUPLICATE")
                    dlls[k]=hashlib.sha256(zz.read(member)).hexdigest()
    if len(dlls)<15:t.stop("SIGNED_DLL_MAP_MISSING")
    return [feed/x for x in sorted(expected)],dlls

def compare_lock(lock,spec):
    if set(lock)!={"version","dependencies"} or type(lock["version"]) is not int or lock["version"] not in (1,2):
        t.stop("NUGET_LOCK_FORMAT")
    tables=lock["dependencies"]
    if set(tables)!={"net10.0"} or not isinstance(tables["net10.0"],dict):
        t.stop("NUGET_SUPPLIED_FRAMEWORK_GRAPH")
    rows=tables["net10.0"]
    actual={}
    for key,entry in rows.items():
        k=key.casefold()
        if k in actual:t.stop("NUGET_LOCK_DUPLICATE_PACKAGE")
        actual[k]=entry
    if set(actual)!=set(spec):t.stop("NUGET_LOCK_CLOSURE_MISMATCH")
    for k,v in spec.items():
        a=actual[k]
        b=base64.b64encode(bytes.fromhex(v["sha512"])).decode("ascii")
        want="Direct" if k=="microsoft.windows.eventtracing.processing.all" else "Transitive"
        if a["resolved"]!=v["version"] or a["contentHash"]!=b or a["type"]!=want:
            t.stop("NUGET_LOCK_BYTES_OR_VERSION_MISMATCH")

def output_check(out,dlls,toolkit):
    t.normal_path(out,directory=True)
    actual={x.name.casefold():x for x in out.iterdir() if x.suffix.lower()==".dll"
            and x.name.casefold().startswith("microsoft.windows.eventtracing.")}
    if set(actual)!=set(dlls):t.stop("PUBLISHED_MANAGED_DLL_SET")
    for k,h in dlls.items():
        if t.sha(actual[k],cap=32*1024**2)!=h:t.stop("PUBLISHED_MANAGED_DLL_DIGEST")
    seen={}
    t.normal_path(out/"wpt",directory=True)
    for folder,dirs,files in os.walk(out/"wpt",followlinks=False):
        parent=Path(folder)
        for name in dirs:t.normal_path(parent/name,directory=True)
        for name in files:
            p=parent/name
            seen[p.relative_to(out/"wpt").as_posix()]=t.sha(p,cap=96*1024**2)
    if seen!={k:v["sha256"] for k,v in toolkit.items()}:t.stop("PUBLISHED_TOOLKIT_MAP")

def commands(host,environment,project,logs):
    def invoke(key,argv,timeout,*,must_stdout=None):
        path=logs/(key+".txt")
        with path.open("xb") as f:
            cp=subprocess.run([str(host),*argv],cwd=project,env=environment,
                stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,timeout=timeout,
                creationflags=t.maybe_no_console(),check=False)
        if cp.returncode!=0 or t.normal_path(path).st_size>2_000_000:t.stop("NATIVE_BUILD_STEP_"+key)
        buf=path.read_bytes()
        if (must_stdout is not None and buf.strip()!=must_stdout
            or re.search(rb"(?i)(?:warning|error)\s+(?:NU[A-Z0-9]+|MSB[0-9]+|CS[0-9]+)\s*:",buf)):
            t.stop("NATIVE_BUILD_WARN_OR_VERSION_"+key)
    return invoke

def prepare(env):
    t.checked_sources(os.environ.get("TP_OWNER_SOURCE_SHA256",""))
    tmp=Path(env["RUNNER_TEMP"])
    run=env["GITHUB_RUN_ID"]
    if HERE!=tmp/("portable-typed-source-"+run):t.stop("BUILD_SOURCE_ROOT")
    inputs=tmp/("portable-typed-input-"+run)
    work=tmp/("portable-typed-build-"+run)
    t.normal_path(inputs,directory=True)
    if {f.name for f in inputs.iterdir()}!={SDK_FILENAME,"packages"}:t.stop("BUILD_FOREIGN_INPUT")
    t.normal_path(work.parent,directory=True)
    work.mkdir(exist_ok=False)
    t.normal_path(work,directory=True)
    later("SDK_EXPANSION",lambda:expand_sdk(inputs/SDK_FILENAME,work/"sdk"))
    host=work/"sdk"/"dotnet.exe"
    packages=t.read_json(HERE/PACKAGE_LOCK,64*1024)["packages"]
    toolkit=t.read_json(HERE/TOOLKIT_LOCK,64*1024)
    for name in ("project","logs","home","temp","packages","out"):(work/name).mkdir()
    project=work/"project"
    for f in PROJECT_FILES:
        with (HERE/f).open("rb") as fi,(project/f).open("xb") as fo:shutil.copyfileobj(fi,fo,128*1024)
    pp,dlls=package_inputs(inputs/"packages",project/"signed-feed",packages)
    cfg=str(project/"NuGet.Config")
    e={**env,"TEMP":str(work/"temp"),"TMP":str(work/"temp"),"DOTNET_CLI_HOME":str(work/"home"),
       "DOTNET_ROOT":str(work/"sdk"),"DOTNET_MULTILEVEL_LOOKUP":"0",
       "DOTNET_CLI_TELEMETRY_OPTOUT":"1","DOTNET_NOLOGO":"1",
       "NUGET_PACKAGES":str(work/"packages"),"DOTNET_SKIP_FIRST_TIME_EXPERIENCE":"1",
       "NUGET_CERT_REVOCATION_MODE":"online","DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE":"true",
       "MSBUILDDISABLENODEREUSE":"1","DOTNET_ADD_GLOBAL_TOOLS_TO_PATH":"0"}
    invoke=commands(host,e,project,work/"logs")
    later("SDK_VERSION",lambda:invoke("SDK",["--version"],25,must_stdout=b"10.0.405"))
    later("SIGNATURES",lambda:invoke("SIGNATURES",["nuget","verify","--all","--configfile",cfg,*[str(p) for p in pp]],140))
    restore=["restore","FixtureApiPreflight.csproj","--disable-build-servers","--configfile",cfg,
             "--packages",str(work/"packages"),"--no-http-cache","-p:NuGetAudit=false"]
    # Offline source has no advisory feed. This is a locked bytes and
    # authenticated package check, not a CVE audit; signature/revocation stay on.
    later("FIRST_RESTORE",lambda:invoke("FIRST_RESTORE",[*restore,"--use-lock-file"],115))
    lock=project/"packages.lock.json"
    later("EXACT_GRAPH",lambda:compare_lock(t.read_json(lock,32*1024),packages))
    before=t.sha(lock,cap=32*1024)
    later("LOCKED_RESTORE",lambda:invoke("LOCKED_RESTORE",[*restore,"--locked-mode"],95))
    if t.sha(lock,cap=32*1024)!=before:t.stop("NUGET_LOCK_CHANGED")
    later("COMPILE",lambda:invoke("COMPILE",["build","FixtureApiPreflight.csproj","--no-restore","--disable-build-servers",
          "--configuration","Release","--output",str(work/"out"),"-p:UseSharedCompilation=false"],115))
    later("OUTPUT_MAP",lambda:output_check(work/"out",dlls,toolkit))
    global BUILD_STAGE
    BUILD_STAGE="DONE"
    members={}
    for directory in ("sdk","out"):
        for folder,dirs,files in os.walk(work/directory,followlinks=False):
            local=Path(folder)
            for name in dirs:t.normal_path(local/name,directory=True)
            for name in files:
                f=local/name
                members[f.relative_to(work).as_posix()]=t.sha(f,cap=96*1024**2)
    if not all("out/"+f in members for f in t.FEATURE_FILES):t.stop("MANAGED_APP_OUTPUT_REQUIRED")
    # Input controller receives just this manifest SHA from the pinned parent.
    # Full ledger and logs stay in disposable scratch, not runner job output.
    receipt={"sdk":"10.0.405","runtime":"10.0.16","package_count":26,
             "verified_signed_locked_outputs":True,"members":members}
    b=json.dumps(receipt,sort_keys=True,separators=(",",":")).encode("ascii")
    if len(b)>2_000_000:t.stop("BUILD_MEMBER_LEDGER_CAP")
    path=work/"verified-build.json"
    with path.open("xb") as f:f.write(b)
    report("DONE",True)
    print("PORTABLE_TYPED_BUILD_SHA256="+t.sha(path,cap=2_000_000),flush=True)

if __name__=="__main__":
    try:
        if sys.argv[1:]!=["--prepare"]:t.stop("BUILD_ENTRY_UNARMED")
        prepare(t.own_env())
    except (OSError,ValueError,subprocess.SubprocessError,KeyError,TypeError,zipfile.BadZipFile):
        # Fixed phase only; shell/environment/credential-bearing tool
        # diagnostics stay private in disposable scratch, never job logs.
        if BUILD_STAGE in BUILD_TAGS:report(BUILD_STAGE,False)
        raise SystemExit(7) from None
