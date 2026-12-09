"""Read the exact public Microsoft collector with bounded no-secret transport."""
from pathlib import Path
import hashlib,http.client,io,os,re,ssl,sys,time,urllib.parse,urllib.request,urllib.error,zipfile
ARCHIVE_SHA="97330813853e0e514a11ee16a47d4c6fe90148fae834649839afb30487cc8b0b"
BIN_SHA="aa0b10e936feea464348695f8a85a2dcafd2cb3dabd1d47d8a57e7594783b27b"
URL="https://download.sysinternals.com/files/ProcessMonitor.zip"
MAX=6_000_000
class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        a=urllib.parse.urlsplit(newurl)
        if (a.scheme,a.netloc)!=("https","download.sysinternals.com"):
            raise ValueError("collector_different_origin")
        return super().redirect_request(req,fp,code,msg,headers,newurl)
def acquire(directory):
    socket_budget=9; deadline=time.monotonic()+35
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),SameOriginRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(URL,timeout=socket_budget) as reply:
            content=bytearray()
            while True:
                if time.monotonic()>=deadline:return None,"COLLECTOR_DOWNLOAD_DEADLINE"
                data=reply.read1(128*1024)
                if not data:break
                if len(content)+len(data)>MAX:return None,"COLLECTOR_DOWNLOAD_SIZE"
                content.extend(data)
        if hashlib.sha256(content).hexdigest()!=ARCHIVE_SHA:return None,"COLLECTOR_ARCHIVE_PIN"
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            hits=[i for i in z.infolist() if i.filename=="Procmon64.exe"]
            if len(hits)!=1 or not 0<hits[0].file_size<=MAX:return None,"COLLECTOR_ARCHIVE_INVENTORY"
            b=z.read(hits[0])
        if hashlib.sha256(b).hexdigest()!=BIN_SHA:return None,"COLLECTOR_BINARY_PIN"
    except (OSError,ValueError,zipfile.BadZipFile,urllib.error.URLError,http.client.HTTPException):
        return None,"COLLECTOR_DOWNLOAD_OR_PARSE"
    target=directory/"tool"
    target.mkdir(exist_ok=False)
    exe=target/"Procmon64.exe"
    with exe.open("xb") as f:f.write(b)
    return exe,"COLLECTOR_BYTES_VERIFIED"

if __name__=="__main__":
    run=os.environ.get("GITHUB_RUN_ID","")
    if (os.name!="nt" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted"
            or os.environ.get("GITHUB_ACTIONS")!="true" or not re.fullmatch(r"[0-9]{1,20}",run)
            or len(sys.argv)!=2):
        raise SystemExit(79)
    target=Path(os.environ["RUNNER_TEMP"])/("portable-175-qa-"+run)/"monitor"
    if Path(sys.argv[1])!=target:
        raise SystemExit(79)
    exe,state=acquire(target)
    print(state)
    raise SystemExit(0 if exe else 7)
