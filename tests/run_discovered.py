"""Run exactly one discovered regression group; empty groups are failures."""
import sys
import unittest


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Expected exactly one discovery pattern")
    suite = unittest.defaultTestLoader.discover("tests", pattern=sys.argv[1])
    count = suite.countTestCases()
    print(f"UNITTEST_DISCOVERY pattern={sys.argv[1]} cases={count}", flush=True)
    if count <= 0:
        raise SystemExit("Empty unittest discovery group")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() and result.testsRun == count else 1


if __name__ == "__main__":
    raise SystemExit(main())
