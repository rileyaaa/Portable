"""Bounded deterministic loopback-only Responses and page fixture for the Host role."""
from __future__ import annotations
from contextlib import contextmanager
import gzip
import http.server
import io
import json
import re
import secrets
import threading

MODEL="gpt-6-sol"
MAX_BODY=1024*1024
PAGE_WAIT=35
EXACT_TOOLS=("browser_navigate","browser_evaluate","browser_close")
HEX=re.compile(r"[a-f0-9]{32}\Z")


class Stop(ValueError):
    pass


def need(ok,tag):
    if not ok:raise Stop(tag)


def encode(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode("ascii")


def unique(items):
    out={}
    for k,v in items:
        need(k not in out,"DUPLICATE_RESPONSE_JSON_KEY")
        out[k]=v
    return out


def entries(tools,ns=None,depth=0):
    need(type(tools) is list and len(tools)<=192 and depth<=3,"HOST_TOOL_CATALOG_BOUND")
    for t in tools:
        need(type(t) is dict and type(t.get("type")) is str,"HOST_TOOL_SHAPE")
        if t["type"]=="namespace":
            name=t.get("name")
            need(type(name) is str and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}",name),"HOST_TOOL_NAMESPACE")
            yield from entries(t.get("tools"),name,depth+1)
        else:
            yield ns,t


def texts(output):
    if type(output) is str:
        return [output]
    need(type(output) is list and 0<len(output)<=32,"HOST_OUTPUT_SHAPE")
    found=[]
    for item in output:
        need(type(item) is dict and item.get("type")=="input_text" and type(item.get("text")) is str,
             "HOST_OUTPUT_SHAPE")
        found.append(item["text"])
    return found


class Flow:
    def __init__(self):
        self.call_id="portable_host_"+secrets.token_hex(16)
        self.page_path="/portable-proof/"+secrets.token_hex(16)
        self.dom="PORTABLE_DOM_"+secrets.token_hex(16)
        self.cookie="portable_host_qa_"+secrets.token_hex(16)
        self.final="PORTABLE_HOST_OK_"+secrets.token_hex(16)
        self.page_pending=threading.Event()
        self.page_release=threading.Event()
        self.lock=threading.RLock()
        self.phase="READY"
        self.image_roles=None
        self.failure=None
        self.gets=0
        self.posts=0
    def refuse(self,code):
        with self.lock:
            if self.failure is None:self.failure=code
            self.page_release.set()
    def owned_page(self,roles):
        with self.lock:
            need(self.phase=="CALL_ISSUED" and self.page_pending.is_set() and self.failure is None and
                 self.image_roles is None and set(roles)=={"cli","host","browser_node","chromium"},"HOST_LIVE_ROLE_SET")
            self.image_roles=frozenset(roles)
            self.page_release.set()
    def page(self,path,*,wait=PAGE_WAIT):
        with self.lock:
            need(path==self.page_path and self.phase=="CALL_ISSUED" and self.gets==0 and self.failure is None,
                 "HOST_PAGE_WRONG_OR_REPEATED")
            self.gets+=1
            self.page_pending.set()
        need(self.page_release.wait(wait),"HOST_LIVE_OBSERVATION_TIMEOUT")
        with self.lock:
            need(self.failure is None and self.image_roles is not None and self.phase=="CALL_ISSUED",
                 "HOST_PAGE_WITHOUT_IMAGE_PROOF")
            self.phase="PAGE_SERVED"
            payload=f"<!doctype html><title>{self.dom}</title><h1>{self.dom}</h1>".encode("ascii")
            cookie=f"{self.cookie}=1; Path=/; Max-Age=3600; HttpOnly; SameSite=Lax"
            return payload,cookie
    def request(self,body,url):
        with self.lock:
            need(type(body) is dict and body.get("model")==MODEL and self.failure is None,"HOST_LOCAL_MODEL_ONLY")
            self.posts+=1
            if self.phase=="READY":
                need(self.posts==1 and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}"+re.escape(self.page_path),url),
                     "HOST_LOOPBACK_PAGE_ONLY")
                possible=[(ns,t) for ns,t in entries(body.get("tools",[]))
                          if t.get("type")=="custom" and t.get("name")=="exec"]
                need(len(possible)==1,"HOST_ONLY_CUSTOM_EXEC_REQUIRED")
                ns,_=possible[0]
                # Nothing in this code reveals the DOM proof or cookie name; neither can be echoed from the tool call.
                code=(
                    'const find = suffix => { const found = ALL_TOOLS.filter(x => '
                    'x.name.includes("portable_browser") && x.name.endsWith(suffix)); '
                    'if (found.length !== 1) throw new Error("Scoped browser tool not unique"); '
                    'return tools[found[0].name]; };'
                    'const nav = await find("browser_navigate")({url:'+json.dumps(url)+'});'
                    'if (nav.isError) throw new Error("Local navigation failed");'
                    'const value = await find("browser_evaluate")({function:"() => document.title"});'
                    'if (value.isError) throw new Error("Local title read failed");'
                    'const closed = await find("browser_close")({});'
                    'if (closed.isError) throw new Error("Local profile close failed");'
                    'text(JSON.stringify(value));'
                )
                item={"type":"custom_tool_call","name":"exec","call_id":self.call_id,"input":code}
                if ns is not None:item["namespace"]=ns
                self.phase="CALL_ISSUED"
                return item
            need(self.phase=="PAGE_SERVED" and self.posts==2,"HOST_WRONG_PROTOCOL_ORDER")
            values=body.get("input")
            need(type(values) is list and len(values)<=512,"HOST_TOOL_REPLY_BOUND")
            output_items=[x for x in values if type(x) is dict and type(x.get("type")) is str and
                          x["type"].endswith("_call_output")]
            need(len(output_items)==1 and output_items[0].get("type")=="custom_tool_call_output" and
                 output_items[0].get("call_id")==self.call_id,"HOST_CUSTOM_REPLY_REQUIRED_NO_MCP_FALLBACK")
            valid=texts(output_items[0].get("output"))
            need(any(re.search(r"(?<![A-Za-z0-9_])"+re.escape(self.dom)+r"(?![A-Za-z0-9_])",v) for v in valid),
                 "HOST_DOM_NONCE_NOT_RETURNED")
            self.phase="COMPLETE"
            return {"id":"msg_portable_fixture","type":"message","role":"assistant","status":"completed",
                    "content":[{"type":"output_text","text":self.final,"annotations":[]}]}
    def require_complete(self):
        with self.lock:
            need(self.failure is None and self.phase=="COMPLETE" and self.posts==2 and self.gets==1 and
                 self.image_roles is not None,"HOST_PROTOCOL_NOT_PROVED")


def sse(item,index):
    base={"id":"resp_portable_fixture_"+str(index),"object":"response","status":"completed",
          "model":MODEL,"output":[item],"usage":{"input_tokens":1,"output_tokens":1,"total_tokens":2}}
    events=({"type":"response.created","response":{**base,"status":"in_progress","output":[]}},
            {"type":"response.output_item.done","output_index":0,"item":item},
            {"type":"response.completed","response":base})
    return b"".join(b"event: "+p["type"].encode("ascii")+b"\ndata: "+encode(p)+b"\n\n" for p in events)


def handlers(flow):
    def factory(url):
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version="HTTP/1.1"
            def setup(self):
                self.request.settimeout(8)
                super().setup()
            def log_message(self,*args):
                pass
            def reply(self,code,typ,body,headers=()):
                self.send_response(code)
                self.send_header("Content-Type",typ)
                self.send_header("Content-Length",str(len(body)))
                self.send_header("Connection","close")
                for k,v in headers:self.send_header(k,v)
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                self.close_connection=True
            def response_error(self,ex):
                reason=str(ex) if type(ex) is Stop else "HOST_HTTP_IO_OR_ENCODING"
                flow.refuse(reason)
                try:self.reply(400,"text/plain",b"fixture refused")
                except OSError:pass
            def do_GET(self):
                if self.path=="/favicon.ico":
                    self.reply(404,"text/plain",b"none")
                    return
                if self.path=="/v1/models":
                    self.reply(200,"application/json",encode({"data":[{"id":MODEL,"object":"model"}]}))
                    return
                try:
                    body,cookie=flow.page(self.path)
                    self.reply(200,"text/html; charset=utf-8",body,(("Set-Cookie",cookie),))
                except (OSError,Stop,ValueError) as exc:self.response_error(exc)
            def do_POST(self):
                try:
                    need(self.path=="/v1/responses" and not self.headers.get("Transfer-Encoding"),"HOST_REQUEST_PATH")
                    n=self.headers.get("Content-Length","")
                    need(n.isascii() and n.isdecimal() and 0<int(n)<=MAX_BODY,"HOST_HTTP_BOUND")
                    raw=self.rfile.read(int(n))
                    need(len(raw)==int(n),"HOST_HTTP_SHORT_READ")
                    enc=self.headers.get("Content-Encoding","")
                    if enc=="gzip":
                        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:raw=gz.read(MAX_BODY+1)
                    need(enc in ("","identity","gzip") and len(raw)<=MAX_BODY,"HOST_HTTP_ENCODING_OR_BOUND")
                    obj=json.loads(raw,object_pairs_hook=unique)
                    response=flow.request(obj,url)
                    self.reply(200,"text/event-stream",sse(response,flow.posts))
                except (OSError,Stop,ValueError,TypeError,EOFError,RecursionError) as exc:self.response_error(exc)
        return Handler
    return factory


@contextmanager
def loopback(flow):
    # Only the separately guarded native controller ever calls this runtime adapter.
    class OwnedHttp(http.server.ThreadingHTTPServer):
        daemon_threads=True
        def handle_error(self,request,client_address):
            flow.refuse("HOST_HTTP_THREAD_UNPROVED")
    server=OwnedHttp(("127.0.0.1",0),http.server.BaseHTTPRequestHandler)
    addr,port=server.server_address
    need(addr=="127.0.0.1" and type(port) is int and 0<port<=65535,"HOST_LOOPBACK_BIND")
    root=f"http://127.0.0.1:{port}"
    server.RequestHandlerClass=handlers(flow)(root+flow.page_path)
    thread=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.05},daemon=True)
    thread.start()
    try:
        yield root
    finally:
        flow.page_release.set()
        stop=threading.Thread(target=server.shutdown,daemon=True)
        stop.start()
        stop.join(3)
        server.server_close()
        thread.join(3)
        need(not stop.is_alive() and not thread.is_alive(),"HOST_FIXTURE_TEARDOWN")

