"""Run the real Windows BAT and CLI through two synthetic loopback turns."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess

helper=Path(__file__).absolute().with_name("check_codex_browser_mcp.py")
spec=importlib.util.spec_from_file_location("qa_resume_loopback",helper)
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
marker="PORTABLE_QA_FIRST_TURN_f18f95f6"


def reply(body,url):
    data=json.dumps(body.get("input",[]))
    if len(m.MODEL_REQUESTS)==2 and marker not in data:
        raise AssertionError("Real resume did not carry the first synthetic turn")
    return {"id":"msg_synthetic","type":"message","role":"assistant","status":"completed",
            "content":[{"type":"output_text","text":"portable-resume-fixture-ok","annotations":[]}]}


def cli(root, args):
    cmd=Path(os.environ["SystemRoot"])/"System32/cmd.exe"
    bat=root/"\u542f\u52a8Codex.bat"
    command=f'"{cmd}" /d /s /c ""{bat}" --portable-auth=api {args}"'
    env={k:os.environ[k] for k in ("SystemRoot","WINDIR","SystemDrive","ComSpec","PATHEXT",
                                   "OS","PROCESSOR_ARCHITECTURE") if k in os.environ}
    env["PATH"]=str(cmd.parent)
    p=subprocess.run(command, executable=cmd,cwd=root,env=env,stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=100,check=False)
    if p.returncode or m.MODEL_ERRORS:
        raise RuntimeError("Native synthetic resume command failed; did not emit raw provider/input contents")
    events=[]
    for line in p.stdout.decode("utf-8","replace").splitlines():
        try: e=json.loads(line)
        except json.JSONDecodeError: continue
        if isinstance(e,dict): events.append(e)
    ids=[e.get("thread_id") for e in events if e.get("type")=="thread.started"]
    if len(ids)!=1 or not ids[0] or not any(e.get("type")=="turn.completed" for e in events):
        raise AssertionError("Missing native thread or completed turn events")
    return ids[0]


def main():
    if os.name!="nt" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted":
        raise SystemExit("No user machine or non-Windows fallback")
    root=m.ROOT
    local=root/"env.local.ps1"
    if local.exists():
        raise ValueError("Synthetic candidate unexpectedly includes real settings")
    model="portable-synthetic-model"
    with m.serving(m.provider(None,model=model,handler=reply,max_requests=2)) as port:
        local.write_text('$env:CODEX_AUTH_MODE = "api"\n'
                         '$env:CODEX_PROVIDER_MODE = "custom_provider"\n'
                         '$env:CODEX_DISABLE_WEBSOCKET = "true"\n'
                         f'$env:CODEX_MODEL = "{model}"\n'
                         f'$env:CODEX_BASE_URL = "http://127.0.0.1:{port}/v1"\n'
                         '$env:OPENAI_API_KEY = "synthetic-not-a-real-key"\n',
                         encoding="utf-8")
        try:
            before=cli(root,f'exec --skip-git-repo-check --json "{marker}"')
            after=cli(root,'exec --skip-git-repo-check --json resume --last "Continue synthetic session."')
            if before!=after or len(m.MODEL_REQUESTS)!=2:
                raise ValueError("The native CLI did not resume the same local thread")
        finally:
            local.unlink()
    print("WINDOWS_ACTUAL_BAT_CLI_LOCAL_RESUME=PASS; provider=synthetic_loopback; TUI/real_auth=NOT_RUN")


if __name__=="__main__":
    main()

