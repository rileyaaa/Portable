"""One Linux generation attempt, no setup.py, package/import or writes outside scratch."""
import hashlib,json,os,re,resource,signal,ssl,subprocess,sys,tarfile,time
from pathlib import Path,PurePosixPath
from urllib.request import HTTPSHandler,HTTPRedirectHandler,ProxyHandler,Request,build_opener

IMAGE="docker.io/library/debian@sha256:ab3b3c8c5159eebfca4376430132d53c4d425f869c765ecbe47177a030da575d"
IMAGE_ID="sha256:cf7c9dcedc058a74762f2e1f01f6254e2376f3752452ddb347c1bb2a17618fd7"
SHA64=re.compile(r"[0-9a-f]{64}\Z")
GIT40=re.compile(r"[0-9a-f]{40}\Z")
ENV={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","HOME":"/work/home",
     "TMPDIR":"/tmp","M4":"/usr/bin/m4","SOURCE_DATE_EPOCH":"1764720000"}
FAIL={"NOT_ARMED","IMAGE_PIN","SIGNED_APT","APT_COHORT","SOURCE_FETCH","SOURCE_HASH",
      "SOURCE_TREE","ISOLATION","CLANG","SWIG","MUPDF","PYMUPDF","OCR","CLEANUP","HOST"}
class Refused(RuntimeError): pass
def req(ok,code):
    if not ok:
        raise Refused(code)

def hashlib_file(p,alg="sha256"):
    with p.open("rb") as inp:
        return hashlib.file_digest(inp,alg).hexdigest()

def gitblob(p):
    h=hashlib.sha1(("blob "+str(p.stat().st_size)+"\0").encode())
    with p.open("rb") as inp:
        for data in iter(lambda: inp.read(65536),b""): h.update(data)
    return h.hexdigest()

def isolate_process():
    os.setsid()
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_FSIZE,(64<<20,64<<20))

def run(argv,wd,tag,cap,code,env=None):
    logs=wd/"logs"
    logs.mkdir(exist_ok=True)
    log=logs/(tag+".txt")
    with log.open("xb") as f:
        p=subprocess.Popen(argv,cwd=wd,env=env or ENV,stdin=subprocess.DEVNULL,
                           stdout=f,stderr=subprocess.STDOUT,preexec_fn=isolate_process)
        try: status=p.wait(cap)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL);p.wait()
            raise Refused(code) from None
    req(log.stat().st_size<(8<<20),code)
    body=log.read_bytes()
    if status!=0 and tag=="generator":
        known=set(x.decode("ascii") for x in re.findall(rb"(?m)^PORTABLE_SWIG_GATE=([A-Z_]{3,30})$",body))
        if len(known)==1 and known<=FAIL: raise Refused(known.pop())
    req(status==0,code)
    return body

MUPDF_ASSET = "https://github.com/ArtifexSoftware/mupdf-downloads/releases/download/1.26.11/mupdf-1.26.11-source.tar.gz"
def allowed_artifex_cdn(url):
    from urllib.parse import urlsplit
    u=urlsplit(url)
    return (u.scheme=="https" and u.netloc=="release-assets.githubusercontent.com" and
            u.path.startswith("/github-production-release-asset-") and
            bool(u.query) and not u.fragment and len(url)<8192)
class SourceRedirect(HTTPRedirectHandler):
    def __init__(self):
        self.redirected=False
    def redirect_request(self,req_,fp,code,msg,headers,newurl):
        req(not self.redirected and req_.full_url==MUPDF_ASSET and code in (301,302,303,307,308) and
            allowed_artifex_cdn(newurl),"SOURCE_FETCH")
        self.redirected=True
        return super().redirect_request(req_,fp,code,msg,headers,newurl)

def obtain(a,dest):
    from urllib.parse import urlsplit
    url=a["url"]
    u=urlsplit(url)
    req(u.scheme=="https" and (url==MUPDF_ASSET or u.netloc in {"ftp2.osuosl.org","files.pythonhosted.org",
        "raw.githubusercontent.com"}) and not u.query and not u.fragment and
        0<a["bytes"]<=96<<20 and "sha256" in a["digests"],"SOURCE_FETCH")
    route=SourceRedirect()
    opener=build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), route)
    req_ = Request(url,headers={"User-Agent":"portable-source-gate-v1","Accept-Encoding":"identity"})
    deadline=time.monotonic()+135
    try:
        with opener.open(req_,timeout=16) as r,dest.open("xb") as f:
            req(r.status==200 and (r.geturl()==url or (url==MUPDF_ASSET and route.redirected and
                allowed_artifex_cdn(r.geturl()))) and r.getheader("Content-Encoding") in (None,"identity"),
                "SOURCE_FETCH")
            total=0
            while data:=r.read(65536):
                total+=len(data);req(time.monotonic()<deadline,"SOURCE_FETCH");req(total<=a["bytes"],"SOURCE_HASH");f.write(data)
    except (OSError,ValueError) as exc:
        raise Refused("SOURCE_FETCH") from None
    req(total==a["bytes"] and all(hashlib_file(dest,k)==v for k,v in a["digests"].items()),"SOURCE_HASH")

def safe(p):
    rel=PurePosixPath(p)
    req(not rel.is_absolute() and rel.as_posix()==p and 0<len(p)<600 and len(rel.parts)<30 and
        not {"",".",".."}.intersection(rel.parts) and "\\" not in p,"SOURCE_TREE")
    return rel.parts

def unpack(a,src,dst,keep=None):
    dst.mkdir()
    seen=set();links={};expanded=count=0
    with tarfile.open(src,"r:gz",errorlevel=2) as t:
        for m in t:
            count+=1
            parts=safe(m.name.rstrip("/"))
            req(count<=a["entry_cap"] and parts[0]==a["root"],"SOURCE_TREE")
            if m.isdir(): continue
            req(len(parts)>1 and (m.isfile() or (m.issym() and a.get("symbolic")==65)) and not m.sparse and 0<=m.size<=64<<20,"SOURCE_TREE")
            rel="/".join(parts[1:])
            req(rel not in seen,"SOURCE_TREE");seen.add(rel)
            if m.issym(): links[rel]=m.linkname; continue
            expanded+=m.size;req(expanded<=a["expanded_cap"],"SOURCE_TREE")
            if keep is not None and rel not in keep: continue
            out=dst.joinpath(*parts[1:]);out.parent.mkdir(exist_ok=True,parents=True)
            with t.extractfile(m) as f,out.open("xb") as g:
                for data in iter(lambda: f.read(65536),b""): g.write(data)
            req(out.stat().st_size==m.size,"SOURCE_TREE")
    req(len(links)==a.get("symbolic",0),"SOURCE_TREE")
    import posixpath
    for rel, link in sorted(links.items()):
        req(not link.startswith("/") and "\\" not in link and "\x00" not in link,"SOURCE_TREE")
        inside=posixpath.normpath(posixpath.join(posixpath.dirname(rel),link))
        # Vendor source release includes dangling ZXing→libzint links and
        # aliases to directories. This generation-only stage does not consume
        # them. Preserve their authenticated archive metadata, never create
        # them, dereference them, or invent replacements outside the tree.
        req(inside not in ("", ".", "..") and not inside.startswith("../") and
            not inside.startswith("/"), "SOURCE_TREE")
    req(a.get("regular_plus_symbolic",len(seen))==len(seen),"SOURCE_TREE")
    return seen

def check_swig(lock,r,src,dst):
    pins={}
    for line in (r/"swig-tree.tsv").read_text().splitlines():
        p,n,g=line.split("\t");safe(p)
        req(p not in pins and GIT40.fullmatch(g),"SOURCE_TREE")
        pins[p]=(int(n),g)
    req(len(pins)==933 and sum(x[0] for x in pins.values())==6877857 and
        pins["Source/CParse/parser.y"]==(264801,"eafad6e27652acaccb3994e276703548a1c46ebd"),"SOURCE_TREE")
    req(set(pins)<=unpack(lock,src,dst,pins),"SOURCE_TREE")
    req(all((p.stat().st_size,gitblob(p))==pair for rel,pair in pins.items() if (p:=dst/rel)),"SOURCE_TREE")

def dockerfile(a):
    req(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z",a["stamp"]) and SHA64.fullmatch(a["inrelease"]), "NOT_ARMED")
    p=a["packages"];req(set(p)=={"bison","m4","libllvm19","libclang1-19","python3-clang-19"},"SIGNED_APT")
    pins=[];checks=[]
    for name,(ver,size,digest) in sorted(p.items()):
        req(re.fullmatch(r"[0-9][0-9A-Za-z.:~+-]{1,36}",ver) and 0<size<32<<20 and SHA64.fullmatch(digest),
            "SIGNED_APT")
        pins.append(f"{name}={ver}")
        checks.append(f"set -- /var/cache/apt/archives/{name}_*_amd64.deb; test \"$#\" = 1; "
                      f"test \"$(wc -c < \"$1\")\" = {size}; "
                      f"printf '%s  %s\\n' {digest} \"$1\" | sha256sum -c -")
    # Apt signs the entire exact snapshot catalogue (including dependencies), not just these 5 independent pins.
    apt="apt-get -o Dir::Etc::sourcelist=/etc/apt/gate.list -o Dir::Etc::sourceparts=- -o Acquire::Retries=0"
    args="-y --no-install-recommends install gcc g++ cmake make pkg-config libpcre2-dev python3 python3-dev binutils libclang-common-19-dev "+" ".join(pins)
    url=f"http://snapshot.debian.org/archive/debian/{a['stamp']}/"
    source=f"deb [arch=amd64 signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no] {url} trixie main"
    return (f"FROM {IMAGE}\nRUN set -eu; export DEBIAN_FRONTEND=noninteractive; "
            "rm -f /etc/apt/apt.conf.d/docker-clean; "
            f"printf '%s\\n' '{source}' >/etc/apt/gate.list; {apt} update; "
            "set -- /var/lib/apt/lists/*_dists_trixie_InRelease; test \"$#\" = 1; "
            f"printf '%s  %s\\n' {a['inrelease']} \"$1\" | sha256sum -c -; "
            f"{apt} --download-only {args}; "+"; ".join(checks)+
            f"; {apt} --no-download {args}; rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb\n")

def no_network():
    req({line.partition(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]}=={"lo"} and
        all(not row.strip() or row.startswith("Iface") for row in Path("/proc/net/route").read_text().splitlines()),
        "ISOLATION")

def generation(lock,w):
    req(w==Path("/work") and os.getuid()!=0 and os.uname().machine=="x86_64","ISOLATION")
    no_network()
    # Write the dpkg macros without interpolating them into the Python or Docker entrypoint.
    fm="-f="+chr(36)+r"{binary:Package}\t"+chr(36)+r"{Version}\t"+chr(36)+r"{Architecture}\n"
    pv=run(["/usr/bin/dpkg-query","-W",fm],w,"apt",10,"APT_COHORT")
    rows=sorted(x.split("\t") for x in pv.decode("ascii").splitlines())
    req(20<len(rows)<250 and all(len(x)==3 for x in rows),"APT_COHORT")
    lookup={r[0].partition(":")[0]:r[1:] for r in rows}
    req(all(lookup.get(n)==[v[0],"amd64"] for n,v in lock["apt"]["packages"].items()),"APT_COHORT")
    lib=Path("/usr/lib/x86_64-linux-gnu/libclang-19.so.19")
    req(hashlib_file(lib)==lock["apt"]["libclang_elf"],"CLANG")
    check=f"from clang import cindex; cindex.Config.set_library_file({str(lib)!r}); assert cindex.Index.create(); "
    run(["/usr/bin/python3","-I","-B","-c",check],w,"clang",15,"CLANG")
    cmake="/usr/bin/cmake"; build="/work/swig-build"; swig="/work/swig-host/bin/swig"
    run([cmake,"-S","/work/src/swig","-B",build,"-DCMAKE_BUILD_TYPE=Release","-DWITH_PCRE=ON",
         "-DCMAKE_INSTALL_PREFIX=/work/swig-host","-DCMAKE_C_COMPILER=/usr/bin/gcc",
         "-DCMAKE_CXX_COMPILER=/usr/bin/g++","-DBISON_EXECUTABLE=/usr/bin/bison"],w,"cmake",90,"SWIG")
    run([cmake,"--build",build,"--parallel","2","--target","swig"],w,"swig-build",360,"SWIG")
    req(b'YYBISON_VERSION "3.8.2"' in Path(build,"Source/CParse/parser.c").read_bytes()[:16000],"SWIG")
    run([cmake,"--install",build],w,"swig-install",25,"SWIG")
    env={**ENV,"SWIG_LIB":"/work/swig-host/share/swig/4.4.0"}
    req(b"\nSWIG Version 4.4.0\n" in run([swig,"-version"],w,"version",10,"SWIG",env)
        and run([swig,"-swiglib"],w,"swiglib",10,"SWIG",env).strip()==env["SWIG_LIB"].encode(),"SWIG")
    mup=w/"src/mupdf"; py=w/"src/pymupdf"
    mk=w/"ocr-only.mk"
    mk.write_text(".PHONY: portable-ocr-gate\nportable-ocr-gate:\n"
                  "\t@printf '%s\\n' '$(THIRD_CFLAGS)'\n")
    flags=run(["/usr/bin/make","-s","-C",str(mup),"-f","Makefile","-f",str(mk),"tesseract=yes",
               "USE_SYSTEM_LIBS=no","barcode=yes","portable-ocr-gate"],w,"ocr",20,"OCR")
    req(b"-DHAVE_TESSERACT" in flags and b"-DHAVE_LEPTONICA" in flags,"OCR")
    config=mup/"include/mupdf/fitz/config.h";before=hashlib_file(config)
    mcpp=mup/"platform/python/mupdfcpp_swig.i.cpp";mpy=mup/"build/shared-release/mupdf.py"
    for p in (mcpp,mpy,mup/"platform/python/mupdf.py"):
        if p.exists(): req(p.is_file() and not p.is_symlink(),"MUPDF");p.unlink()
    wrapper=str(mup/"scripts/mupdfwrap.py")
    boot=("import runpy,sys; "+check+f"sys.path.insert(0,{str(mup/'scripts')!r}); "
          f"sys.argv[0]={wrapper!r}; runpy.run_path({wrapper!r},run_name='__main__')")
    run(["/usr/bin/python3","-I","-B","-c",boot,"--swig",swig,"-b","02"],mup,"mupdf",540,"MUPDF",env)
    extra=w/"extra";extra.mkdir();xcpp=extra/"extra.i.cpp";xpy=extra/"extra.py"
    run([swig,"-Wall","-c++","-python","-module","extra","-outdir",str(extra),"-o",str(xcpp),
         "-MD","-MF",str(extra/"extra.i.cpp.d"),"-I"+str(mup/"platform/c++/include"),
         "-I"+str(mup/"include"),str(py/"src/extra.i")],w,"extra",160,"PYMUPDF",env)
    no_network();req(hashlib_file(config)==before,"OCR")
    receipt={}
    for n,p in (("mupdf_cpp",mcpp),("mupdf_py",mpy),("extra_cpp",xcpp),("extra_py",xpy)):
        req(p.is_file() and not p.is_symlink() and 512<p.stat().st_size<=32<<20,"MUPDF" if n.startswith("mupdf") else "PYMUPDF")
        receipt[n]=[p.stat().st_size,hashlib_file(p)]
    record={"count":len(rows),"apt":hashlib.sha256(json.dumps(rows,separators=(",",":")).encode()).hexdigest(),
            "swig":hashlib_file(Path(swig)),"wrappers":receipt}
    (w/"evidence.json").write_text(json.dumps(record,sort_keys=True,separators=(",",":")),encoding="ascii")

def hosted(lock,w):
    # Refuse an incomplete local review seal before invoking any egress or Docker.
    req(lock["candidate_state"]=="sealed-review-pins-not-public" and w.name.startswith("pswig440-") and os.environ.get("GATE_DIR")==str(w),"NOT_ARMED")
    docker="/usr/bin/docker"; env={**ENV,"HOME":str(w/"home"),"TMPDIR":str(w),"DOCKER_CONFIG":str(w/"dockerconfig")}
    (w/"dockerconfig").mkdir()
    ctx=w/"context";ctx.mkdir();(ctx/"Dockerfile").write_text(dockerfile(lock["apt"]))
    src=w/"public";src.mkdir(); work=w/"isolated";work.mkdir();(work/"home").mkdir();(work/"src").mkdir()
    assets=lock["assets"]
    req(set(assets)=={"swig","mupdf","pymupdf","version_h","stext_device"},"NOT_ARMED")
    for k,a in assets.items(): obtain(a,src/k)
    check_swig(assets["swig"],w,src/"swig",work/"src/swig")
    for k in ("mupdf","pymupdf"): unpack(assets[k],src/k,work/"src"/k)
    for k,p in [("version_h","include/mupdf/fitz/version.h"),("stext_device","source/fitz/stext-device.c")]:
        dest=work/"src/mupdf"/p
        req(gitblob(src/k)==lock["overlays"][k] and dest.is_file(),"SOURCE_TREE")
        dest.write_bytes((src/k).read_bytes())
    pp=work/"src/pymupdf"
    req(all(gitblob(pp/p)==b for p,b in lock["pymupdf_git"].items()),"SOURCE_TREE")
    for f in ("source-lock.json","gate.py"): (work/f).write_bytes((w/f).read_bytes())
    name=w.name.replace("_","-");req(re.fullmatch(r"pswig440-[a-z0-9-]{8}",name),"ISOLATION")
    target="portable-"+name+":gate"; container="portable-"+name
    run([docker,"pull","--platform","linux/amd64",IMAGE],w,"oci-pull",90,"IMAGE_PIN",env)
    req(run([docker,"image","inspect","--format","{{.Id}}",IMAGE],w,"oci-id",15,"IMAGE_PIN",env).strip()==IMAGE_ID.encode(),"IMAGE_PIN")
    try:
        run([docker,"build","--no-cache","--pull=false","--platform","linux/amd64","--tag",target,str(ctx)],
            w,"apt-build",420,"SIGNED_APT",env)
        run([docker,"run","--rm","--name",container,"--network=none","--read-only","--pull=never",
             "--cap-drop=ALL","--security-opt=no-new-privileges","--pids-limit=160","--cpus=2","--memory=5g",
             "--user",f"{os.getuid()}:{os.getgid()}","--tmpfs","/tmp:rw,nosuid,nodev,size=512m","--workdir","/work",
             "--mount",f"type=bind,src={work},dst=/work",target,"/usr/bin/env","-i",
             *(f"{k}={v}" for k,v in ENV.items()),"/usr/bin/python3","-I","-B","/work/gate.py","generate"],
            w,"generator",1190,"HOST",env)
    finally:
        for args in [["container","rm","--force",container],["image","rm",target]]:
            clear=subprocess.run([docker,*args],cwd=w,env=env,stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
    req(clear.returncode==0,"CLEANUP")
    raw=(work/"evidence.json").read_bytes()
    req(0<len(raw)<800,"HOST")
    val=json.loads(raw)
    req(set(val)=={"count","apt","swig","wrappers"} and 20<val["count"]<250 and
        all(SHA64.fullmatch(val[k]) for k in ("apt","swig")) and
        set(val["wrappers"])=={"mupdf_cpp","mupdf_py","extra_cpp","extra_py"} and
        all(isinstance(v,list) and len(v)==2 and 512<v[0]<=32<<20 and SHA64.fullmatch(v[1])
            for v in val["wrappers"].values()),"HOST")
    print("PORTABLE_SWIG_GATE="+json.dumps({"stage":"LINUX_HOST_GENERATION_ONLY",**val},
                                           sort_keys=True,separators=(",",":")),flush=True)

if __name__=="__main__":
    try:
        p=Path(__file__).resolve().parent
        lock=json.loads((p/"source-lock.json").read_bytes())
        if sys.argv[1:]==["generate"]: generation(lock,p)
        else: req(sys.argv[1:]==[],"NOT_ARMED"); hosted(lock,p)
    except Refused as e:
        print("PORTABLE_SWIG_GATE="+(str(e) if str(e) in FAIL else "HOST"),flush=True)
        raise SystemExit(1) from None
    except Exception:
        print("PORTABLE_SWIG_GATE=HOST",flush=True)
        raise SystemExit(1) from None
