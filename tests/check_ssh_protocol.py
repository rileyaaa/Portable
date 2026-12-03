"""Real package-local SSH/SFTP against an owned loopback-only server."""
import base64
import contextlib
import csv
import hashlib
import importlib
import importlib.metadata
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

if sys.flags.optimize:
    raise SystemExit("SSH fixture requires assertions; python -O is refused.")

import paramiko as pm

ROOT=Path(__file__).absolute().parents[1]
SITE=ROOT/"tool/python/Lib/site-packages"
VERSIONS={"paramiko":("paramiko","5.1.0"),"bcrypt":("bcrypt","5.0.0"),
          "cffi":("cffi","2.1.1"),"cryptography":("cryptography","50.0.2"),
          "invoke":("invoke","3.0.3"),"pycparser":("pycparser","3.12"),
          "pynacl":("nacl","1.6.2")}

def dependencies():
    assert Path(sys.executable).resolve()==(ROOT/"tool/python/python.exe").resolve()
    lock=(ROOT/"tool/python-packages.lock.txt").read_text(encoding="utf-8").lower()
    count=0
    for name,(module,version) in VERSIONS.items():
        dist=importlib.metadata.distribution(name)
        assert dist.version==version and name+"=="+version+" --hash=sha256:" in lock
        loaded=Path(importlib.import_module(module).__file__).resolve()
        assert loaded.is_relative_to(SITE.resolve()),name
        record=dist.read_text("RECORD");assert record
        entries={}
        for rel,digest,size in csv.reader(record.splitlines()):
            path=(SITE/rel).resolve()
            assert path.is_relative_to(SITE.resolve()) and path.is_file(),rel
            entries[rel]=path
            if not digest:
                assert rel.endswith(".dist-info/RECORD") and not size,rel
                continue
            algorithm,wanted=digest.split("=",1);assert algorithm=="sha256"
            with path.open("rb") as f:actual=base64.urlsafe_b64encode(hashlib.file_digest(f,"sha256").digest()).decode().rstrip("=")
            assert actual==wanted and path.stat().st_size==int(size),rel
            count+=1
        licenses=dist.metadata.get_all("License-File") or []
        assert licenses,name
        for declared in licenses:
            assert any(".dist-info/" in p and p.endswith("/"+declared) for p in entries),declared
    print("SSH_PINNED_IMPORT_RECORD_LICENSE=PASS hashed_files="+str(count),flush=True)

class Peer(pm.ServerInterface):
    def __init__(self,key,behavior,entered,release):
        self.key=key;self.handlers=[]
        self.behavior=behavior;self.entered=entered;self.release=release
    def get_allowed_auths(self,username):return "publickey"
    def check_auth_publickey(self,username,key):
        return pm.AUTH_SUCCESSFUL if username=="fixture" and key.asbytes()==self.key.asbytes() else pm.AUTH_FAILED
    def check_channel_request(self,kind,chanid):
        if self.behavior=="channel-open":
            self.entered.set();self.release.wait(15)
        return pm.OPEN_SUCCEEDED if kind=="session" else pm.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
    def check_channel_subsystem_request(self,channel,name):
        if name=="sftp" and self.behavior in ("subsystem-ack","sftp-version"):
            self.entered.set()
            if self.behavior=="subsystem-ack":
                self.release.wait(15)
                return False
            # Acknowledge the request but deliberately never send SFTP VERSION.
            return True
        return super().check_channel_subsystem_request(channel,name)
    def check_channel_exec_request(self,channel,command):
        if command not in (b"fixture-result",b"fixture-timeout"):return False
        if self.behavior=="exec-ack":
            self.entered.set();self.release.wait(15)
            return False
        def reply():
            try:
                # Allow the transport to acknowledge the exec request first.
                time.sleep(.1)
                if command==b"fixture-timeout":
                    time.sleep(4)
                else:
                    channel.sendall(b"synthetic stdout \xe4\xb8\xad\n")
                    channel.sendall_stderr(b"synthetic stderr\n")
                    channel.send_exit_status(7)
            except (EOFError,OSError):pass
            finally:channel.close()
        t=threading.Thread(target=reply,daemon=True);self.handlers.append(t);t.start()
        return True

class DelayedHandle(pm.SFTPHandle):
    def __init__(self,flags,server):
        super().__init__(flags);self.server=server
    def read(self,offset,length):
        if self.server.behavior=="read-stall":
            self.server.entered.set();self.server.release.wait(15)
        return super().read(offset,length)
    def write(self,offset,data):
        if self.server.behavior=="write-stall":
            self.server.entered.set();self.server.release.wait(15)
        return super().write(offset,data)

class Files(pm.SFTPServerInterface):
    def __init__(self,server,*args,root,**kwargs):
        super().__init__(server,*args,**kwargs);self.root=root;self.server=server
    def path(self,name):
        if name not in ("/fixture.bin","/upload.bin","/stalled-upload.bin"):raise PermissionError("fixture paths only")
        return self.root/name[1:]
    def stat(self,path):
        try:return pm.SFTPAttributes.from_stat(self.path(path).stat())
        except OSError as e:return pm.SFTPServer.convert_errno(e.errno or 13)
    lstat=stat
    def open(self,path,flags,attr):
        try:
            flags|=getattr(os,"O_BINARY",0)
            fd=os.open(self.path(path),flags,0o600)
            mode="r+b" if flags&os.O_RDWR else "wb" if flags&os.O_WRONLY else "rb"
            stream=os.fdopen(fd,mode)
            handle=DelayedHandle(flags,self.server)
            if not flags&os.O_WRONLY:handle.readfile=stream
            if flags&(os.O_RDWR|os.O_WRONLY):handle.writefile=stream
            return handle
        except OSError as e:return pm.SFTPServer.convert_errno(e.errno or 13)
    def remove(self,path):
        try:self.path(path).unlink();return pm.SFTP_OK
        except OSError as e:return pm.SFTPServer.convert_errno(e.errno or 13)

@contextlib.contextmanager
def peer(root,key,*,behavior="",entered=None):
    host=pm.RSAKey.generate(2048)
    entered=entered if entered is not None else threading.Event()
    release=threading.Event()
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1",0));listener.listen(8);listener.settimeout(.2)
        stop=threading.Event();workers=[];transports=[];errors=[]
        def handle(sock):
            transport=pm.Transport(sock);transports.append(transport)
            server=Peer(key,behavior,entered,release)
            try:
                transport.add_server_key(host)
                transport.set_subsystem_handler("sftp",pm.SFTPServer,Files,root=root)
                transport.start_server(server=server)
                while transport.is_active() and not stop.wait(.05):pass
            except (EOFError,pm.SSHException,OSError):
                # Probe and rejected host pin deliberately disconnect before auth.
                pass
            except BaseException as exc:errors.append(repr(exc))
            finally:
                transport.close()
                for t in server.handlers:t.join(5)
        def accept():
            while not stop.is_set():
                try:sock,_=listener.accept()
                except socket.timeout:continue
                except OSError:break
                t=threading.Thread(target=handle,args=(sock,),daemon=True);workers.append(t);t.start()
        t=threading.Thread(target=accept,daemon=True);t.start()
        try:yield listener.getsockname()[1],host
        finally:
            release.set();stop.set();t.join(3)
            for tr in transports:tr.close()
            for w in workers:w.join(8)
            assert not any(w.is_alive() for w in workers) and not errors,errors

def main():
    if sys.flags.optimize:
        raise SystemExit("SSH fixture requires assertions; python -O is refused.")
    if os.name!="nt":raise SystemExit("SSH fixture requires Windows.")
    state=ROOT/"work/ssh"
    if os.path.lexists(state):raise SystemExit("SSH fixture workspace already exists.")
    dependencies()
    scratch=ROOT/"tmp";scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ssh-native-",dir=scratch) as tmp:
        remote=Path(tmp);payload=bytes(range(256))*257
        (remote/"fixture.bin").write_bytes(payload)
        tool=ROOT/"tool/portable-ssh.py"
        def call(*args,expected=0,limit=30):
            p=subprocess.run([sys.executable,"-I","-B",str(tool),*args],cwd=ROOT,
                stdin=subprocess.DEVNULL,capture_output=True,timeout=limit)
            if expected is None:
                if p.returncode==0:raise SystemExit("SSH negative fixture unexpectedly succeeded.")
            elif p.returncode!=expected:
                raise SystemExit(f"SSH fixture exit={p.returncode}; expected={expected}")
            return p
        call("keygen","--name","fixture","--unencrypted")
        key=pm.Ed25519Key.from_private_key_file(str(state/"keys/fixture"))
        with peer(remote,key) as (port,host):
            target=["--host","127.0.0.1","--port",str(port),"--timeout","8"]
            net=["--task-authorized",*target]
            auth=[*net,"--user","fixture","--key","fixture"]
            fingerprint="SHA256:"+base64.b64encode(hashlib.sha256(host.asbytes()).digest()).decode().rstrip("=")
            call("probe",*target,expected=2)
            assert fingerprint.encode() in call("probe",*net).stdout
            assert not (state/"known_hosts").exists()
            wrong="SHA256:"+base64.b64encode(bytes(32)).decode().rstrip("=")
            call("trust",*net,"--fingerprint",wrong,expected=2)
            assert not (state/"known_hosts").exists()
            call("trust",*net,"--fingerprint",fingerprint)
            pinned=(state/"known_hosts").read_bytes()
            call("trust",*net,"--fingerprint",fingerprint,expected=2)
            assert (state/"known_hosts").read_bytes()==pinned
            result=call("exec",*auth,"--command","fixture-result",expected=7)
            assert result.stdout==b"synthetic stdout \xe4\xb8\xad\n" and result.stderr==b"synthetic stderr\n"
            result=call("exec",*auth,"--timeout","1","--command","fixture-timeout",expected=2)
            assert b"Remote command timed out." in result.stderr
            name="\u4e2d\u6587 space.bin"
            call("get",*auth,"--remote","/fixture.bin","--local",name)
            downloaded=state/"downloads"/name;assert downloaded.read_bytes()==payload
            call("get",*auth,"--remote","/fixture.bin","--local",name,expected=2)
            assert downloaded.read_bytes()==payload
            (state/"uploads").mkdir();(state/"uploads"/name).write_bytes(payload[::-1])
            call("put",*auth,"--remote","/upload.bin","--local",name)
            assert (remote/"upload.bin").read_bytes()==payload[::-1]
            (state/"uploads"/name).write_bytes(payload)
            call("put",*auth,"--remote","/upload.bin","--local",name,expected=None)
            assert (remote/"upload.bin").read_bytes()==payload[::-1]
            call("put",*auth,"--remote","/upload.bin","--local",name,"--overwrite")
            assert (remote/"upload.bin").read_bytes()==payload
            assert not list((state/"downloads").glob(".ssh-download-*"))
        print("SSH_REAL_LOOPBACK_HOST_PIN_ED25519_EXEC_SFTP_NO_CLOBBER=PASS",flush=True)
        # A real peer withholds each named protocol phase until the client
        # has exited. The outer 8s test cap is NOT the product timeout (1s).
        # Verify stage arrival as well as CLI result, so a pre-auth failure
        # or a harness kill cannot masquerade as the expected deadline.
        for behavior,action in (("channel-open","get"),("exec-ack","exec"),
                ("subsystem-ack","get"),("sftp-version","get"),
                ("read-stall","get"),("write-stall","put")):
            entered=threading.Event()
            with peer(remote,key,behavior=behavior,entered=entered) as (port,host):
                net=["--task-authorized","--host","127.0.0.1","--port",str(port),"--timeout","8"]
                fingerprint="SHA256:"+base64.b64encode(hashlib.sha256(host.asbytes()).digest()).decode().rstrip("=")
                call("trust",*net,"--fingerprint",fingerprint)
                auth=[*net,"--user","fixture","--key","fixture","--timeout","1"]
                if action=="exec":
                    args=["--command","fixture-result"]
                    message=b"Remote command timed out."
                elif action=="get":
                    args=["--remote","/fixture.bin","--local",name,"--overwrite"]
                    message=b"SFTP download timed out."
                else:
                    args=["--remote","/stalled-upload.bin","--local",name]
                    message=b"SFTP upload timed out."
                result=call(action,*auth,*args,expected=2,limit=8)
                assert entered.is_set(),behavior
                assert message in result.stderr,(behavior,result.stderr)
                if action=="exec":assert result.stdout==b""
                if action=="get":
                    assert downloaded.read_bytes()==payload
                    assert not list((state/"downloads").glob(".ssh-download-*"))
                if action=="put":
                    assert b"inspect" in result.stderr
                    assert (remote/"upload.bin").read_bytes()==payload
                print("SSH_REAL_OPERATION_DEADLINE=PASS phase="+behavior,flush=True)
        assert downloaded.read_bytes()==payload
        assert not list((state/"downloads").glob(".ssh-download-*"))
    # The caller owns this extracted test tree and removes it after verifying
    # every original ZIP member; never clean a user SSH workspace here.

if __name__=="__main__":
    main()
