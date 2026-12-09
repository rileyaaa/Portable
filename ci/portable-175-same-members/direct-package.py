"""Build the exact already witnessed customer member tree, never a new archive."""
from pathlib import Path
import hashlib,json,os,runpy,stat

SOURCE="fd88d36fa57496f8e53b509f11051bd3bb186507"
TREE="6803d76f73dbc140fba0a016f2242559f3c632c4"
MEMBER_SHA="ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51"
MEMBERS=9138
REPARSE=0x400
def canonical(d):return json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def digest(data):return hashlib.sha256(data).hexdigest()
def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def ordinary(p,directory=False):
    for q in (*reversed(p.parents),p):
        a=q.lstat()
        if stat.S_ISLNK(a.st_mode) or getattr(a,"st_file_attributes",0)&REPARSE:
            raise ValueError("staged_member_is_link")
        if q!=p or directory:
            if not stat.S_ISDIR(a.st_mode):raise ValueError("staged_ancestor_is_not_directory")
        elif not stat.S_ISREG(a.st_mode) or a.st_nlink!=1:
            raise ValueError("staged_member_not_unique_plain_file")
    return p

def relative(path):
    parts=path.split("/")
    if not path or any(z in {"",".",".."} or z.endswith((" ",".")) for z in parts) or any(z in path for z in ("\\",":","\x00","\r","\n")):
        raise ValueError("invalid_member_name")
    return parts

def complete_members(root, fixture_pins):
    pending=[root]; files={}
    while pending:
        base=pending.pop()
        with os.scandir(base) as stream:
            for e in stream:
                p=Path(e.path); rel=p.relative_to(root).as_posix()
                # DirEntry.stat() reports zero inode/device/link-count on
                # Windows. Read the authoritative metadata without following
                # the entry, keeping the exact link/reparse guards below.
                a=os.stat(p,follow_symlinks=False)
                if stat.S_ISLNK(a.st_mode) or getattr(a,"st_file_attributes",0)&REPARSE:
                    raise ValueError("unsafe_candidate_link")
                if stat.S_ISDIR(a.st_mode):
                    pending.append(p)
                elif stat.S_ISREG(a.st_mode) and a.st_nlink==1:
                    files[rel]=(p,a)
                else:
                    raise ValueError("unsafe_candidate_member")
    allowed={f"tests/{n}" for n in fixture_pins}
    if {n for n in files if n.startswith("tests/")}!=allowed:
        raise ValueError("candidate_fixture_inventory")
    data={}
    for rel,(path,before) in sorted(files.items()):
        relative(rel)
        track=ordinary(path)
        h=sha(track)
        after=os.stat(track,follow_symlinks=False)
        if (not stat.S_ISREG(after.st_mode) or getattr(after,"st_file_attributes",0)&REPARSE):
            raise ValueError("candidate_changed_while_verifying")
        if any(getattr(before,k)!=getattr(after,k) for k in ("st_dev","st_ino","st_size","st_mtime_ns","st_nlink")):
            raise ValueError("candidate_changed_while_verifying")
        if rel.startswith("tests/"):
            if h!=fixture_pins[rel.split("/",1)[1]]["sha256"]:
                raise ValueError("candidate_fixture_digest")
        else:
            data[rel]={"size":before.st_size,"sha256":h}
    if len({r.casefold() for r in files})!=len(files):
        raise ValueError("candidate_case_colliding_paths")
    return data

def verify_member_boundary(root, fixture_pins, expected_map, expected_count):
    ordinary(root,True)
    entries=complete_members(root,fixture_pins)
    if len(entries)!=expected_count or digest(canonical(entries))!=expected_map:
        raise ValueError("exact_candidate_member_map_mismatch")
    return entries

def materialize(repo, scratch, package, wheels):
    p=runpy.run_path(str(ordinary(repo/"tool/package-release.py")))
    commit,_,source_names=p["clean_checkout"](repo)
    if commit!=SOURCE or len(source_names)!=9243:raise ValueError("exact_staged_source_required")
    tree=p["git"](repo,"rev-parse","HEAD^{tree}").decode("ascii").strip()
    if tree!=TREE:raise ValueError("exact_staged_tree_required")
    names,_=p["customer_files"](source_names)
    runtime=p["runtime_identity"](repo,names)
    if runtime["version"]!="0.175.0":raise ValueError("runtime_version")
    p["browser_identity"](repo,names)
    p["ocr_distribution_identity"](repo,names)
    httpx=p["httpx_build_helper"](repo,source_names,commit)
    if not httpx:raise ValueError("wheel_helper_missing")
    names,overlay,inputs,_,_=p["prepare_fixed_wheel_stage"](
        repo,source_names,commit,names,httpx,scratch/"wheel-overlay",wheels)
    if len(names)!=MEMBERS:raise ValueError("expected_exact_member_count")
    package.parent.mkdir(exist_ok=False)
    package.mkdir(exist_ok=False)
    ordinary(package,True)
    member_hashes={}
    for name in names:
        relative(name)
        item=p["package_file"](overlay if name in inputs else repo,name)
        before=item.stat()
        dest=package/name
        dest.parent.mkdir(parents=True,exist_ok=True)
        ordinary(dest.parent,True)
        h=hashlib.sha256()
        n=0
        with item.open("rb") as f,dest.open("xb") as g:
            for chunk in iter(lambda:f.read(1024*1024),b""):
                if not n and chunk.startswith(b"version https://git-lfs.github.com/spec/v1\n"):
                    raise ValueError("unmaterialized_member_source")
                n+=len(chunk);h.update(chunk);g.write(chunk)
        after=item.stat()
        if n!=before.st_size or any(getattr(before,k)!=getattr(after,k) for k in ("st_dev","st_ino","st_size","st_mtime_ns")):
            raise ValueError("source_member_changed")
        member_hashes[name]={"size":n,"sha256":h.hexdigest()}
    if digest(canonical(member_hashes))!=MEMBER_SHA:
        raise ValueError("source_member_digest_mismatch")
    # Read back the actual destination bytes, not just the producer inputs.
    if verify_member_boundary(package,{},MEMBER_SHA,MEMBERS)!=member_hashes:
        raise ValueError("destination_readback_mismatch")
    if p["clean_checkout"](repo)[0]!=commit:
        raise ValueError("source_changed_after_materialization")
    return member_hashes
