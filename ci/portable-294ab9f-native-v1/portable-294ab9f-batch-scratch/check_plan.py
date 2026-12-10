"""Pinned plan readback only. This module does not start native programs."""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from zipfile import ZipFile

HERE=Path(__file__).absolute().parent
ARCHIVE="294ab9f84205d0b11f7848a444d2c904998a7b7861a60d52501efa071c19551b"
MAP="a9c1c3616d00aa2f37f8ede588b6bda006b27995682ff71578018940e285450c"
PLAN_PIN="a8614ee84c14c68e63968b2fad245ea44424b96e41e5add8bb99184eff5ef326"
PREV="652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb"
PROBES={
    "OWNED_PREFLIGHT": {
        "role": "native_before_materialization",
        "requires": ["exact_stock_python_3_12_10_amd64", "actual_windows_reparse_and_file_id",
                     "readonly_real_git_pack", "sharing_denial_and_voluntary_release", "hardlink_preserved",
                     "same_name_replacement_preserved", "actual_child_mkdir", "outer_root_absent"],
        "failure": "NO_CANDIDATE_MATERIALIZATION_OR_EXECUTION",
    },
    "F2FS_NORMAL": {
        "role": "tool/android/platform-tools/make_f2fs.exe",
        "argv": ["-V"], "machine": "i386_on_verified_x64_WOW64",
        "stdout": "mkfs.f2fs 1.16.0 (2023-04-11)", "stderr_bytes": 0, "exit": 0,
        "seconds": 12, "capture_bytes_max": 16384, "device_io_requested": False,
    },
    "F2FS_CASEFOLD": {
        "role": "tool/android/platform-tools/make_f2fs_casefold.exe",
        "argv": ["-V"], "machine": "i386_on_verified_x64_WOW64",
        "stdout": "mkfs.f2fs 1.16.0 (2023-04-11)", "stderr_bytes": 0, "exit": 0,
        "seconds": 12, "capture_bytes_max": 16384, "device_io_requested": False,
    },
    "PIP": {
        "role": "tool/bin/pip.cmd",
        "requires": ["actual_cmd_and_packaged_python_per_lifetime", "package_offline_wheel_target_and_report",
                     "ambient_external_options_and_fake_host_state_inert", "explicit_outside_target_and_report_refused",
                     "outside_link_and_decoys_unchanged", "package_processes_exited"],
        "direct_python_is_not_proof": True, "network": "no index offline",
    },
    "HOST_BROWSER": {
        "role": "启动Codex.bat",
        "requires": ["actual_bat", "strict_synthetic_code_mode_exec", "actual_nonce_page_hit", "actual_nonce_tool_return",
                     "package_image_digest_and_process_creation_time_cli_host_node_chromium",
                     "package_browser_profile", "mcp_config_preserved", "owned_processes_exited"],
        "direct_mcp_is_not_proof": True, "network": "fixture loopback only",
    },
    "OWNED_CLEANUP": {
        "role": "owned_stage_only",
        "requires": ["all_children_quiesced", "same_nonce_root_identity_and_handle_census",
                     "independent_app_work_root_absence", "independent_assembler_root_absence",
                     "independent_materializer_root_absence", "no_external_delete"],
        "failure": "CLEANUP_UNPROVED_NEVER_PASS",
    },
}
ROLE_MEMBERS=("启动Codex.bat","run-codex.ps1","env.ps1","codex.exe","codex-code-mode-host.exe",
              "tool/node/node.exe","b01/chrome.exe","tool/python/python.exe","tool/bin/pip.cmd",
              "tool/bin/portable-python-cli.py","tool/android/platform-tools/make_f2fs.exe",
              "tool/android/platform-tools/make_f2fs_casefold.exe","tool/automation/start-browser.ps1")
CHECKS={
    "portable-owned-cleanup-calibration/calibration.py":"a02ea1f556aed756a110577173a10e71755e68f97e023355075efe7e0c16745a",
    "portable-owned-cleanup-calibration/batch_gate.py":"c92fca0ccb0827153ec995be19ab170d6318b974a81339e4de229da92695c602",
    "portable-owned-cleanup-qa/owned_tree.py":"f58615d3344652e0aa0f275b219be5c9fb156e04af60c0b10f8f3afe4e913493",
    "portable-owned-cleanup-qa/windows_handle_tree.py":"28f3f3c41e24c8b10c087aa38885dc1b795d8912c6bab167aa15444f0fcf6788",
    "portable-owned-cleanup-source-transport/rebuild_toy_pack.py":"73526486cd77abc50fef1ad8dd2586e2c3203bd7149c9a22ba2842d058e81ff2",
    "portable-f2fs-exact-local/scoped_f2fs_probe.py":"4c915c4b07d92d125f30658fec031866219160478beab1cf34ccdce5e517f3b1",
    "portable-unified-gate-scratch/browser_host_contract.py":"bd1ac5dda0762b5f46b6d19a0fec143be98f6f86cd2b520a5ecc4f4694e452e3",
    "portable-successor-native-runner/focused_revalidation.py":"2edae95226b8a8897ce7de804c9a405a0282074ef5f21908d3dc42d1f64d92f9",
    "portable-recovery-fd88/source/tests/check_codex_browser_mcp.py":"d16c470517a3778b2d9f77638d5283de0a7f9b9b3abbdf5f6eab61cf3499ff7b",
    "portable-recovery-fd88/source/tests/check_browser_mcp_stdio.py":"27014f63f574bc2fd2108862970e724cb838a6d95215119ee2bbef80f0f7e2dc",
}
MACHINE={
    "codex.exe":0x8664, "codex-code-mode-host.exe":0x8664, "tool/node/node.exe":0x8664,
    "b01/chrome.exe":0x8664, "tool/python/python.exe":0x8664,
    "tool/android/platform-tools/make_f2fs.exe":0x14c, "tool/android/platform-tools/make_f2fs_casefold.exe":0x14c,
}
NATIVE_MISSING=["runner fused through historical baseline reproduction and native cleanup",
                "actual Windows pip.cmd execution fixture integration",
                "live per-process identity sampling in strict Host fixture",
                "complete app-owned file registry trace plus loss attribution",
                "eligible PDF app-local CRT and real rendering"]


def h(b): return hashlib.sha256(b).hexdigest()


def sha_file(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def need(ok, tag):
    if not ok: raise ValueError(tag)


def pe_header(z, name):
    with z.open("Codex/"+name) as f:
        dos=f.read(64)
        off=int.from_bytes(dos[60:64], "little")
        need(dos[:2]==b"MZ" and 64<=off<=4096,"BAD_MZ_HEADER")
        f.read(off-64)
        row=f.read(6)
        need(row[:4]==b"PE\0\0","BAD_PE_HEADER")
        return int.from_bytes(row[4:6],"little")


def generate(archive):
    need(sha_file(archive)==ARCHIVE,"EXACT_CANDIDATE_ARCHIVE")
    a = importlib.util.spec_from_file_location("assemble_exact", HERE/"assemble_exact.py")
    module = importlib.util.module_from_spec(a)
    a.loader.exec_module(module)
    with archive.open("rb") as f:
        proof=module.verify_complete(f)
    need(proof["member_map_sha256"]==MAP and proof["members"]==9138,"MEMBER_MAP")
    for name, pin in CHECKS.items():
        need(sha_file(HERE.parent/name)==pin,"QA_INPUT_PIN")
    pointers = {}
    with ZipFile(archive) as z:
        for n in ROLE_MEMBERS:
            entry=z.getinfo("Codex/"+n)
            with z.open(entry) as f:
                file_hash=hashlib.file_digest(f,"sha256").hexdigest()
            pin={"sha256":file_hash,"bytes":entry.file_size}
            if n in MACHINE:
                value=pe_header(z,n)
                need(value==MACHINE[n],"PE_MACHINE")
                pin["pe_machine"]=f"{value:04x}"
            pointers[n]=pin
    return {"purpose":"functional_only_unarmed", "archive_sha256":ARCHIVE, "members":9138, "map_sha256":MAP,
            "base_zip_sha256":PREV, "baseline_existing_control_repo":"rileyaaa/Portable",
            "baseline_existing_control_head":"1385b4c474339210a62b5e3936625dcda72705f6",
            "historical_members_head":"3cbd15bec558a8434243d4c96e4a469d75d181e9",
            "historical_controller_sha256":"3beb5ef6ce052a0eb4ffa601254314fb0209016cd6267ee916b6e73aaab55d0e",
            "stdlib_host_require":["stock Windows x64 CPython 3.12.10","zlib 1.3.1 compile/runtime","no installs"],
            "scratch_children":["runner_stage_materializer","runner_regenerated_652a_zip","runner_assembly_294ab_zip",
                                "runner_verified_extracted_candidate","runner_owned_probe_state"],
            "scoped_environment":{"github_job_permissions":"empty", "secrets":False, "upload":False,"release":False},
            "native_probe_plan":PROBES,"archive_role_pins":pointers,"qa_source_pins":CHECKS,
            "not_native_completed":NATIVE_MISSING,"native_probes":"NOT_RUN","adb":"OWNER_LATER_NOT_RUN",
            "write_isolation":"UNVERIFIED","pdf_app_local_crt":"UNVERIFIED","release_eligible":False}


def render(doc):
    return (json.dumps(doc,sort_keys=True,ensure_ascii=True,indent=2)+"\n").encode("ascii")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--archive",type=Path,required=True)
    p.add_argument("--readback-plan",type=Path)
    a=p.parse_args()
    try:
        emitted=render(generate(a.archive))
        if a.readback_plan is None:
            sys.stdout.buffer.write(emitted)
        else:
            locked=a.readback_plan.read_bytes()
            need(h(locked)==PLAN_PIN and locked==emitted,"PLAN_MISMATCH")
            print("EXACT_UNARMED_PLAN_MATCH archive_members=9138 roles=13 qa_controls=10 native=NOT_RUN")
    except (OSError,ValueError,KeyError):
        print("STATIC_PLAN_REFUSED_NOT_NATIVE",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())

