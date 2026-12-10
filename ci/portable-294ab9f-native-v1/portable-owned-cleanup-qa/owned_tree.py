"""Detached QA-owned scratch removal, not a product/host clean-up command."""
from __future__ import annotations
import contextlib as C
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

MAX_ENTRIES=32768
MAX_DEPTH=64
ROLE=re.compile(r"qa-owned-[a-f0-9]{24}\Z",re.ASCII)
PACK=re.compile(r"pack-[a-f0-9]{40}\.(?:idx|pack|rev)\Z",re.ASCII)
PACK_PARENT=("source",".git","objects","pack")
PRODUCER_STAGE=re.compile(r"portable-175-qa-[0-9]{1,22}\Z",re.ASCII)
INVALID_CHARS=set('/\\:*?"<>|\x00')

class Denied(RuntimeError):
    pass

def need(value, tag):
    if not value:
        raise Denied(tag)

def component(name):
    need(isinstance(name,str) and 0<len(name)<=240 and name not in {'.','..'}
         and not any(c in INVALID_CHARS or ord(c)<32 for c in name)
         and not name.endswith(('.', ' ')), 'AMBIGUOUS_COMPONENT')
    return name

@dataclass(frozen=True)
class Entry:
    name:str
    key:tuple
    is_dir:bool
    reparse:bool=False

@dataclass(frozen=True)
class Meta:
    key:tuple
    is_dir:bool
    regular:bool
    reparse:bool
    read_only:bool
    owner_ok:bool
    links:int
    born:int
    delete_pending:bool=False

def inspect(backend, h, expected, anchor_key):
    m=backend.meta(h)
    need(not m.reparse and not m.delete_pending and m.owner_ok, 'UNOWNED_OR_REDIRECTED')
    need(m.key==expected.key and m.key[0]==anchor_key[0] and m.is_dir==expected.is_dir, 'ENTRY_IDENTITY_CHANGED')
    need(m.is_dir or (m.regular and m.links==1), 'NONREGULAR_OR_HARDLINK')
    return m

def readonly_permitted(path):
    if len(path)==len(PACK_PARENT)+2 and PRODUCER_STAGE.fullmatch(path[0]):
        path=path[1:]
    return bool(path) and path[:-1]==PACK_PARENT and PACK.fullmatch(path[-1]) is not None

class Scratch:
    """Only a fresh exact-name directory created with our approved parent handle."""
    def __init__(self, backend, approved_parent, token):
        need(isinstance(token,str) and ROLE.fullmatch(token), 'INVALID_OWNED_ROLE')
        self.b=backend
        self.token=token
        self.stack=C.ExitStack()
        self.root_stack=C.ExitStack()
        try:
            self.anchor=self.stack.enter_context(backend.anchor(approved_parent))
            self.parent_key=backend.meta(self.anchor).key
            self.handle=self.root_stack.enter_context(backend.create(self.anchor, token))
            m=backend.meta(self.handle)
            self.entry=Entry(token,m.key,True)
            self.identity=inspect(backend,self.handle,self.entry,self.parent_key)
        except BaseException:
            self.root_stack.close()
            self.stack.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.root_stack.close()
        self.stack.close()

    def remove(self):
        # Holds root authority from exclusive create; decline a displaced name.
        b=self.b
        need(b.lookup(self.anchor,self.token)==self.entry,'ROOT_NAME_REBOUND')
        total=0
        readonly=0
        tree={}
        def listing(h):
            entries=b.entries(h)
            keys=set()
            for n in entries:
                component(n.name)
                need(not n.reparse,'REPARSE_IN_TREE')
                k=n.name.casefold()
                need(k not in keys,'CASE_ALIAS_IN_TREE')
                keys.add(k)
            return sorted(entries,key=lambda x:x.name)
        def scan(h,path):
            nonlocal total
            need(len(path)<MAX_DEPTH,'DEPTH_CAP')
            for e in listing(h):
                total+=1
                need(total<=MAX_ENTRIES,'ENTRY_CAP')
                p=path+(e.name,)
                with b.open(h,e) as child:
                    m=inspect(b,child,e,self.parent_key)
                    need(not m.read_only or m.is_dir or readonly_permitted(p),'READONLY_NOT_OWNED_GIT_PACK_CLASS')
                    tree[p]=m
                    if e.is_dir: scan(child,p)
        def remove_contents(h,path):
            nonlocal readonly
            for e in listing(h):
                p=path+(e.name,)
                orig=tree.get(p)
                need(orig is not None,'NEW_ENTRY_AFTER_PREFLIGHT')
                with b.open(h,e) as child:
                    m=inspect(b,child,e,self.parent_key)
                    need(m==orig,'ENTRY_METADATA_CHANGED_AFTER_PREFLIGHT')
                    if e.is_dir: remove_contents(child,p)
                    # No attribute change, ACL/write fallback, delayed deletion or broad exception.
                    exception=m.read_only and not m.is_dir
                    need(not exception or readonly_permitted(p),'READONLY_EXCEPTION_REFUSED')
                    b.delete(h,child,e,exception)
                    readonly+=int(exception)
                need(b.lookup(h,e.name) is None,'ENTRY_STILL_PRESENT')
                del tree[p]
        # A complete validation pass avoids touching any tree with detected redirects/unknown RO/owner.
        scan(self.handle,())
        remove_contents(self.handle,())
        need(not tree and b.lookup(self.anchor,self.token)==self.entry,'ROOT_IDENTITY_OR_INCOMPLETE_TREE')
        inspect(b,self.handle,self.entry,self.parent_key)
        b.delete(self.anchor,self.handle,self.entry,False)
        self.root_stack.close()
        # Open/query the already-held approved parent again for the exact name, with no status alias.
        with b.anchor_again(self.anchor) as anchor:
            need(b.lookup(anchor,self.token) is None,'ROOT_STILL_PRESENT')
        return {'removed_entries':total,'read_only_pack_entries':readonly,'root_absent':True}

class PosixFixture:
    """Real POSIX test backend. Directory FD-relative, no claim of Windows sharing semantics."""
    windows=False
    @C.contextmanager
    def anchor(self,parent):
        p=Path(parent)
        need(p.is_absolute() and p.resolve(strict=True)==p,'ANCHOR_REDIRECT')
        fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try: yield fd
        finally: os.close(fd)

    def anchor_again(self,h):
        return C.nullcontext(h)

    def _entry(self, name, s):
        return Entry(name,(s.st_dev,s.st_ino),stat.S_ISDIR(s.st_mode),stat.S_ISLNK(s.st_mode))

    def lookup(self,h,name):
        try: return self._entry(name,os.stat(name,dir_fd=h,follow_symlinks=False))
        except FileNotFoundError: return None

    def entries(self,h):
        fd=os.open(".",os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=h)
        try:
            with os.scandir(fd) as items:
                return [self._entry(e.name,e.stat(follow_symlinks=False)) for e in items]
        finally: os.close(fd)

    @C.contextmanager
    def open(self,parent,entry):
        fd=os.open(component(entry.name),(os.O_RDONLY|os.O_DIRECTORY if entry.is_dir
                                         else os.O_PATH)|os.O_NOFOLLOW,dir_fd=parent)
        try: yield fd
        finally: os.close(fd)

    @C.contextmanager
    def create(self,parent,name):
        os.mkdir(component(name),0o700,dir_fd=parent)
        e=self.lookup(parent,name)
        with self.open(parent,e) as h: yield h

    def meta(self,h):
        s=os.fstat(h)
        return Meta((s.st_dev,s.st_ino),stat.S_ISDIR(s.st_mode),stat.S_ISREG(s.st_mode),
                    stat.S_ISLNK(s.st_mode),not bool(s.st_mode&stat.S_IWUSR),s.st_uid==os.geteuid(),
                    s.st_nlink if not stat.S_ISDIR(s.st_mode) else 0,0)

    def delete(self,parent,h,e,exception):
        need(self.lookup(parent,e.name)==e,'LEAF_NAME_REBOUND')
        (os.rmdir if e.is_dir else os.unlink)(e.name,dir_fd=parent)
