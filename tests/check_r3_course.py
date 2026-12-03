"""Scoped native r3 course fixture: reuse reviewed synthetic raster and owner/client protocol.
No user site, real account, model, host scanning, or device.
Historical fixture source: 1fb25369e55a524b31a189516498a51725ee8299.
"""
import base64
import contextlib
import io
import zlib
import hashlib
import importlib.util
import http.server
import json
import os
from pathlib import Path
import queue
import random
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback
import uuid
import zipfile

if sys.flags.optimize:
    raise SystemExit("Course fixture requires assertions; python -O is refused.")

ROOT=Path(__file__).absolute().parents[1]
WIN=Path(os.environ["SystemRoot"])
PS=WIN/"System32/WindowsPowerShell/v1.0/powershell.exe"
PROCS=[]

def row(item,status,detail=""):
    print(status,item,json.dumps(detail,ensure_ascii=True),flush=True)

def chinese_png():
    # Fixed synthetic raster; no Windows font/language installation.
    from PIL import Image
    atlas=json.loads((ROOT/"tests/ocr_synthetic_glyphs.json").read_bytes())
    raw=zlib.decompress(base64.b64decode(atlas["zlib_base64"],validate=True))
    assert hashlib.sha256(raw).hexdigest()==atlas["raw_sha256"] and len(raw)==4566
    images={};offset=0
    for char,l,t,w,h,advance,size in atlas["glyphs"]:
        assert char not in images and size==((w+7)//8)*h
        images[char]=(Image.frombytes("1",(w,h),raw[offset:offset+size]),l,t,advance)
        offset+=size
    assert offset==len(raw)
    im=Image.new("1",(1200,850),1)
    for text,x,y in (("\u4e2d\u6587\u8bfe\u4ef6",80,50),("\u6570\u91cf",80,200),
        ("\u91d1\u989d",650,200),("1208",80,340),("0.05",650,340),
        ("70301",80,480),("9007",650,480),("\u6c34\u5370",80,690),("\u7f16\u53f7314159",650,690)):
        pos=float(x)
        for c in text:
            img,l,t,advance=images[c]
            im.paste(img,(round(pos)+l,y+t));pos+=advance
    out=io.BytesIO();im.save(out,format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


class Page(http.server.BaseHTTPRequestHandler):
    glyph_png=None
    variants={}
    submitted=[]
    hits=[]
    lock=threading.Lock()
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path!="/course/lesson":self.send_error(404);return
        cookie=self.headers.get("Cookie","")
        with self.lock:
            match=re.search(r"(?:^|;\s*)fixture=([0-9a-f]{32})(?:;|$)",cookie)
            token=match.group(1) if match else uuid.uuid4().hex
            if token not in self.variants:
                v=len(self.variants)+1
                rng=random.Random(int(token,16))
                keys=rng.sample(range(1000,9999),50)
                questions=[]
                for i,key in enumerate(keys):
                    stem=f"Fixture account {v}, code {key}: select matching labels"
                    typ="checkbox" if i%3==0 else "radio"
                    choices=[f"Code {key} option {ch}" for ch in "ABCD"]
                    correct=[choices[0],choices[2]] if typ=="checkbox" else [choices[1]]
                    rng.shuffle(choices)
                    questions.append(dict(stem=stem,type=typ,choices=choices,correct=correct))
                self.variants[token]=dict(account=v,questions=questions)
            data=self.variants[token]
            page_id=uuid.uuid4().hex
            self.hits.append((data["account"],page_id))
        v=data["account"]
        # Only synthetic data; the site fixture owns its clock and auto-submit.
        # The oracle (correct choices) is deliberately NOT sent to the browser.
        questions=[{k:x[k] for k in ("stem","type","choices")} for x in data["questions"]]
        html="""<!doctype html><meta charset="utf-8"><title>Synthetic course</title>
<style>body{font:18px Arial}.question{padding:10px;border-bottom:1px solid #aaa}.question label{display:block}canvas{display:block;margin:8px}#question-scroll{height:380px;overflow:auto}</style>
<article id="lesson"><h1>Synthetic course fixture</h1><p id="page-label">Page 2 of 2</p></article>
<div id="account">Synthetic account ACCOUNT</div><div id="page-instance">PAGE_INSTANCE</div>
<div id="exam">fixture-42</div><span id="total">50</span> questions
<div id="remaining"></div><div id="submitted">Not submitted</div><button id="submit">Submit fixture</button>
<div id="question-scroll"><div id="questions"></div></div>
<canvas id="ocrTable" width="1000" height="360"></canvas><img id="ocrZh" width="1200" height="850" src="data:image/png;base64,GLYPH_PNG">
<script>
const fixtureQuestions=QUESTION_DATA;
const list=document.querySelector("#questions"),view=document.querySelector("#question-scroll");
let next=0;
function add(n){
 for(const q of fixtureQuestions.slice(next,next+n)){
   const section=document.createElement("section");section.className="question";
   const h=document.createElement("h2");h.className="stem";h.textContent=q.stem;section.append(h);
   for(const choice of q.choices){
     const label=document.createElement("label"),input=document.createElement("input");
     input.type=q.type;input.name="q-"+next;label.append(input,document.createTextNode(choice));section.append(label);
   }
   list.append(section);next++;
 }
}
add(20);
view.addEventListener("scroll",()=>{if(next<50&&view.scrollTop+view.clientHeight>=view.scrollHeight-45)add(15)});
let submitted=false;
function submit(){if(submitted)return;submitted=true;document.querySelector("#submitted").innerText="Submitted";fetch("/submit",{method:"POST"})}
document.querySelector("#submit").onclick=submit;
const deadline=Date.now()+3600000;
function tick(){const seconds=Math.max(0,Math.ceil((deadline-Date.now())/1000));document.querySelector("#remaining").innerText=String(seconds);if(!seconds)submit()}
tick();setInterval(tick,250);
const canvas=document.querySelector("#ocrTable"),x=canvas.getContext("2d");
x.fillStyle="white";x.fillRect(0,0,1000,360);x.fillStyle="black";x.font="bold 48px Arial";
for(const [t,a,b] of [["ROW",35,60],["COUNT",300,60],["RATE",650,60],["A",35,130],["1208",300,130],["0.05",650,130],["B",35,200],["70301",300,200],["9007",650,200]])x.fillText(t,a,b);
x.font="36px Arial";x.fillText("SYNTHETIC WATERMARK",35,275);x.fillText("PERSON ID SYNTH-314159",35,335);
</script>""".replace("ACCOUNT",str(v)).replace("PAGE_INSTANCE",page_id).replace("QUESTION_DATA",json.dumps(questions,ensure_ascii=True)).replace("GLYPH_PNG",self.glyph_png)
        payload=html.encode("utf-8")
        self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Set-Cookie","fixture="+token+"; Path=/; HttpOnly; SameSite=Strict")
        self.send_header("Content-Length",str(len(payload)));self.end_headers();self.wfile.write(payload)
    def do_POST(self):self.submitted.append(self.path);self.send_error(405)


@contextlib.contextmanager
def serve():
    Page.glyph_png=chinese_png()
    with http.server.ThreadingHTTPServer(("127.0.0.1",0),Page) as s:
        t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
        try:yield "http://127.0.0.1:"+str(s.server_port)
        finally:s.shutdown();t.join(10)


def env(fixture,account):
    out={k:os.environ[k] for k in ("SystemRoot","WINDIR","SystemDrive","ComSpec","PATHEXT","OS","PROCESSOR_ARCHITECTURE","USERNAME","COMPUTERNAME") if k in os.environ}
    runtime=fixture/"work/course-fixture"/account/"runtime";runtime.mkdir(parents=True,exist_ok=True)
    for k in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","TEMP","TMP","PROGRAMDATA"):out[k]=str(runtime)
    out["PATH"]=str(WIN/"System32");out["PSModuleAnalysisCachePath"]=str(runtime/"ps-module-cache")
    return out


def command(fixture,action,account,*args):
    return [str(PS),"-NoLogo","-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",
        str(fixture/"tool/automation/course/course.ps1"),"-Action",action,"-Task","fixture","-Account",account,"-TaskAuthorized",*args]


class Process:
    def __init__(self,fixture,action,account,*args):
        self.p=subprocess.Popen(command(fixture,action,account,*args),cwd=fixture,env=env(fixture,account),
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        PROCS.append(self.p);self.q=queue.Queue();self.errors=[]
        def reader():
            try:
                for line in self.p.stdout:self.q.put(line.decode("utf-8","strict").strip())
            except UnicodeDecodeError:
                self.errors.append("invalid UTF-8 on course stdout")
            finally:self.q.put(None)
        def err():
            for line in self.p.stderr:self.errors.append(line.decode("utf-8","replace")[:300])
        threading.Thread(target=reader,daemon=True).start();threading.Thread(target=err,daemon=True).start()
    def read(self,timeout=180):
        try:v=self.q.get(timeout=timeout)
        except queue.Empty:raise AssertionError("course process deadline")
        assert v is not None,("course process exited",self.p.poll(),self.errors[-5:])
        return v
    def end(self):
        if not self.p.stdin.closed:self.p.stdin.close()
        return self.p.wait(timeout=45)


class Owner(Process):
    def __init__(self,fixture,account,origin,select=False,blank=False):
        args=["-Origin",origin,"-PagePath","/course/lesson"]
        if not blank:args.append("-OpenNonTimedLandingPage")
        if select:args.append("-AllowPracticeSelection")
        super().__init__(fixture,"Owner",account,*args)
        deadline=time.monotonic()+240
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError("course owner readiness deadline")
            v=self.read(remaining)
            if time.monotonic()>=deadline:raise TimeoutError("course owner readiness deadline")
            if v.startswith("COURSE_SESSION_READY="):self.session=v.split("=",1)[1];break
        assert re.fullmatch("[0-9a-f]{32}",self.session)


class Client(Process):
    def __init__(self,fixture,account,session):
        super().__init__(fixture,"Client",account,"-Session",session)
        self.id=0;self.req("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}})
    def req(self,method,params=None):
        self.id+=1;value={"jsonrpc":"2.0","id":self.id,"method":method}
        if params is not None:value["params"]=params
        self.p.stdin.write((json.dumps(value,ensure_ascii=True)+"\n").encode("ascii"));self.p.stdin.flush()
        r=json.loads(self.read());assert r.get("id")==self.id and "error" not in r,r
        return r["result"]
    def call(self,name,error=False,**args):
        r=self.req("tools/call",{"name":name,"arguments":args})
        assert bool(r.get("isError"))==error,(name,r)
        return r["content"][0]["text"] if error else json.loads(r["content"][0]["text"])


def verify_ocr(a):
    # OCR provenance and numerical output must come from the image, not an
    # embedded text answer. The test oracle only verifies the actual output.
    zh=a.call("course_ocr_check",language="zh-Hans-CN")
    assert zh["supported"] and isinstance(zh["windowsSupported"],bool)
    engine="windows" if zh["windowsSupported"] else "native"
    assert zh["engine"]==engine
    if engine=="native":assert zh["actualLanguage"]=="chi_sim"
    r=a.call("course_ocr",selector="#ocrZh",pageSelector="#page-label",language="zh-Hans-CN")
    assert r["engine"]==engine and r["status"]=="ok"
    assert r["source"]=={"pageLabel":"Page 2 of 2","imageSelector":"#ocrZh",
                         "bindingId":a.call("course_status")["bindingId"]}
    words=[w for line in r["lines"] for w in line["words"]]
    expected=[("\u4e2d\u6587\u8bfe\u4ef6",80,50,650,150),("\u6570\u91cf",80,200,550,300),
        ("\u91d1\u989d",650,200,1100,300),("1208",80,340,550,440),
        ("0.05",650,340,1100,440),("70301",80,480,550,580),("9007",650,480,1100,580),
        ("\u6c34\u5370",80,690,550,810),("\u7f16\u53f7314159",650,690,1150,810)]
    for want,x,y,x2,y2 in expected:
        found=sorted((w for w in words if w["x"]>=x-20 and w["x"]+w["width"]<=x2+20
                      and w["y"]>=y-20 and w["y"]+w["height"]<=y2+20),key=lambda w:w["x"])
        assert re.sub(r"\s+","","".join(w["text"] for w in found))==want,(want,[w["text"] for w in found])
    row("actual Chinese course OCR, nine raster cells and original page binding","PASS_ACTUAL",
        {"engine":engine,"windowsSupported":zh["windowsSupported"],"cells":9})

def main():
    if sys.flags.optimize:
        raise SystemExit("Course fixture requires assertions; python -O is refused.")
    if os.name!="nt" or Path(sys.executable).resolve()!=(ROOT/"tool/python/python.exe").resolve():
        raise SystemExit("Course fixture requires the package Windows interpreter.")
    if os.path.lexists(ROOT/"work/course-fixture"):
        raise SystemExit("Course fixture workspace already exists.")
    try:
        with serve() as origin:
            oa=Owner(ROOT,"a",origin);a=Client(ROOT,"a",oa.session)
            ob=Owner(ROOT,"b",origin);b=Client(ROOT,"b",ob.session)
            assert a.call("course_status")["account"]=="a" and b.call("course_status")["account"]=="b"
            bind_a=a.call("course_bind",confirmed=True)["bindingId"]
            bind_b=b.call("course_bind",confirmed=True)["bindingId"]
            assert bind_a!=bind_b and oa.session!=ob.session
            names={x["name"] for x in a.req("tools/list")["tools"]}
            assert not any("submit" in n or "navigate" in n or "evaluate" in n for n in names)
            assert a.call("course_read",selector="#page-label")["text"]=="Page 2 of 2"
            assert a.call("course_read",selector="#account")!=b.call("course_read",selector="#account")
            assert len(Page.variants)==2 and not Page.submitted
            verify_ocr(a)
            assert not list((ROOT/"work/course-fixture/a/tmp").glob("ocr-*.png"))
            b.call("course_close",confirmed=True)
            client_code=b.end();owner_code=ob.p.wait(timeout=60)
            if client_code!=0 or owner_code!=0:
                raise SystemExit(f"Course B exit failed: client={client_code} owner={owner_code}")
            assert a.call("course_status")["bindingId"]==bind_a
            a.call("course_close",confirmed=True)
            client_code=a.end();owner_code=oa.p.wait(timeout=60)
            if client_code!=0 or owner_code!=0:
                raise SystemExit(f"Course A exit failed: client={client_code} owner={owner_code}")
            assert not Page.submitted
            print("R3_COURSE_TWO_OWNERS_OCR=PASS_ACTUAL",flush=True)
    finally:
        for p in reversed(PROCS):
            if p.poll() is None:
                subprocess.run([str(WIN/"System32/taskkill.exe"),"/PID",str(p.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20,check=False)
                p.wait(timeout=30)

if __name__=="__main__":
    for stream in (sys.stdout,sys.stderr):stream.reconfigure(encoding="utf-8",errors="backslashreplace")
    main()
