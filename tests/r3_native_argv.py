"""Fixed Python entry for actual restricted Windows shell argument probes."""
import os
import sys


def main():
    if len(sys.argv) != 3:
        return 2
    mode, value = sys.argv[1:]
    if mode == "module-path":
        assert os.environ["PSModulePath"] == value
        print("PSMODULEPATH_TASK_LOCAL_RESET=PASS", flush=True)
        return 0
    if mode == "file-exists":
        exists = os.path.isfile(value)
        print("NATIVE_FILE_EXISTS=" + str(exists), flush=True)
        print("NATIVE_CWD=" + ascii(os.getcwd()), flush=True)
        return 0 if exists else 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
