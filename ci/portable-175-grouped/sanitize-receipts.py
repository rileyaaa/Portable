"""Draft for future scoped scratch-log reporting, not wired to any workflow."""
import json

TOOL_IDS=frozenset({
    "tool/bin/jq.exe","tool/bin/fd.exe","tool/bin/rg.exe","codex-path/rg.exe",
    "tool/bin/7z.exe","tool/bin/vba_extract.cmd","tool/python/pythonw.exe",
    "tool/node/node.exe","tool/node/npm.cmd","tool/node/npx.cmd","tool/node/corepack.cmd",
    "tool/android/platform-tools/fastboot.exe","tool/android/platform-tools/sqlite3.exe",
    "tool/android/platform-tools/mke2fs.exe","tool/android/platform-tools/make_f2fs.exe",
    "tool/android/platform-tools/make_f2fs_casefold.exe","tool/android/platform-tools/etc1tool.exe",
    "tool/android/platform-tools/hprof-conv.exe",
} | {"tool/bin/"+name+".cmd" for name in ("pip","pip3","pip3.14","f2py","normalizer",
                                           "markdown-it","idna","pygmentize","numpy-config")})
CLI_STAGES=frozenset({"BUNDLED_PATH_REJECTED","FIXTURE_ARGUMENT_REJECTED","PROCESS_TIMEOUT",
                      "NATIVE_SPAWN_ERROR","NATIVE_NONZERO","EXPECTED_OUTPUT_NOT_WITNESSED",
                      "OWNED_OUTPUT_CHECK_FAILED","SKIPPED_PREREQUISITE","PASS"})
VERSION_STAGES=frozenset({"NOT_RUN_NON_DISPOSABLE_WINDOWS","INVALID_ARGUMENTS","INVALID_RUN_ID",
                          "WRONG_QA_PACKAGE","WRONG_PYTHON","FIXTURE_ALREADY_EXISTS",
                          "LAUNCHER_NONZERO","PINNED_VERSION_NOT_WITNESSED","PASS",
                          "PROCESS_TIMEOUT","PREPARE_OR_EXECUTION_ERROR"})
PREFIXES={"PORTABLE_CLI_PROBE":(TOOL_IDS,CLI_STAGES,"expected_marker"),
          "PORTABLE_VERSION_PROBE":(frozenset({"ordinary-codex-bat"}),VERSION_STAGES,"pinned_version_seen")}

def sanitize(line):
    if len(line)>384: return None
    prefix, sep, text=line.rstrip("\r\n").partition("=")
    if not sep or prefix not in PREFIXES: return None
    tools, stages, marker=PREFIXES[prefix]
    try: obj=json.loads(text)
    except (ValueError,TypeError): return None
    if not isinstance(obj,dict) or set(obj)!={"tool","stage","exit",marker}: return None
    if type(obj["tool"]) is not str or obj["tool"] not in tools: return None
    if type(obj["stage"]) is not str or obj["stage"] not in stages: return None
    rc=obj["exit"]
    if type(obj[marker]) is not bool or (rc is not None and
        (type(rc) is not int or not -(2**31)<=rc<2**32)): return None
    return prefix+"="+json.dumps(obj,separators=(",",":"),sort_keys=True,ensure_ascii=True)
