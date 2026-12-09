import ctypes as C
from pathlib import Path
import runpy,struct,unittest
M=runpy.run_path(str(Path(__file__).with_name("held-fixture-rename.py")))
class Tests(unittest.TestCase):
    def test_x64_file_rename_info_offsets_and_unicode_length(self):
        source=r"C:\Temp\新目錄\file.fixture"
        b=M["rename_record"](source)
        self.assertEqual(struct.unpack_from("<I4xQI",b),(0,0,len(source.encode("utf-16-le"))))
        self.assertEqual(b[-2:],b"\x00\x00")
        self.assertEqual(b[20:-2].decode("utf-16-le"),source)
    def test_refuses_relative_unc_device_and_escaping_paths(self):
        for p in ("relative.txt",r"C:relative.txt",r"\\hostname\share\x",r"C:\safe\..\escape",r"\\?\C:\path"):
            with self.subTest(p=p),self.assertRaisesRegex(ValueError,"unsafe"):
                M["rename_record"](p)
    def test_linux_does_not_execute_windows_probe(self):
        if not hasattr(C,"WinDLL"):
            with self.assertRaises(ValueError):M["Windows"]()
if __name__=="__main__":unittest.main()
