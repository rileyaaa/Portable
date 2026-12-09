"""Read a disposable Windows capture; emit only approved scope metadata or counts."""
from pathlib import Path
import argparse
import csv
import importlib.util
import json
import ntpath
import re

PARENT=re.compile(r"(?:^|,\s*)Parent PID:\s*([0-9]+)(?:\D|$)",re.I)


def trace_reader(f):
    p=f.open("rb")
    probe=p.read(4)
    p.close()
    encoding="utf-16" if probe.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig"
    return f.open("r",encoding=encoding,newline="")


def observed_windows_candidates(rows, pid, root):
    root=ntpath.normcase(ntpath.normpath(root))
    live=set()
    selected=set()
    seeded=False
    subdirs=("system32","syswow64","winsxs","microsoft.net")
    # Existing fixture code explicitly invokes these two Windows tools for
    # synthetic extraction ACL observation or a timed-out test child only.
    known_tools={"cmd.exe","powershell.exe","conhost.exe","csc.exe","werfault.exe",
                 "icacls.exe","taskkill.exe"}
    for row in rows:
        p=int(row["PID"])
        op=row["Operation"]
        if op=="Process Start":
            m=PARENT.search(row["Detail"])
            live.discard(p)
            if p==pid and not seeded:
                seeded=True
                live.add(p)
            elif m and int(m[1]) in live:
                live.add(p)
        if p not in live:
            continue
        if op=="Process Exit":
            live.discard(p)
        if op not in ("Process Start","Load Image"):
            continue
        path=ntpath.normcase(ntpath.normpath(row["Path"]))
        if not path.startswith(root+"\\"):
            continue
        relative=path[len(root)+1:]
        if relative.split("\\",1)[0] not in subdirs:
            continue
        if (path.endswith(".dll") or ntpath.basename(path) in known_tools) and ":" not in relative:
            selected.add(path)
    return sorted(selected)


def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--phase",required=True,choices=("candidate-system-images","count"))
    a.add_argument("--trace",type=Path,required=True)
    a.add_argument("--root",required=True)
    a.add_argument("--seed",type=int,required=True)
    a.add_argument("--tool",type=Path)
    a.add_argument("--package")
    a.add_argument("--positive")
    a.add_argument("--attested-system-files",type=Path)
    v=a.parse_args()
    with trace_reader(v.trace) as t:
        rows=csv.DictReader(t)
        if not rows.fieldnames or not {"PID","Operation","Result","Path","Detail"}.issubset(rows.fieldnames):
            raise ValueError("Unrecognized trace schema")
        if v.phase=="candidate-system-images":
            print(json.dumps(observed_windows_candidates(rows,v.seed,v.root),ensure_ascii=True))
            return 0
        spec=importlib.util.spec_from_file_location("candidate_trace_exact_source",v.tool)
        m=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        trusted=json.loads(v.attested_system_files.read_text(encoding="utf-8-sig"))
        result=m.check(rows,v.package,v.seed,trusted,v.positive)
        result["capture_completeness_reviewed"]=False
        result["scope"]="draft: counts only; no acceptance"
        print(json.dumps(result,sort_keys=True))
        return 7  # No authenticated completeness review took place in draft.


if __name__=="__main__":
    raise SystemExit(main())

