import base64, json, os, stat, tempfile, unittest, zipfile
from pathlib import Path
import prepare_typed_build as b

def i(name,mode=0):
    x=zipfile.ZipInfo(name)
    x.external_attr=mode<<16
    return x

class Build(unittest.TestCase):
    def test_namespace_accepts_only_ordinary_exact(self):
        self.assertEqual(len(b.archive_plan([i("sdk/"),i("sdk/hello.dll"),i("root.dll")])),3)
        for bad in ("../x",r"..\x","x:stream","/root","C:/root","sdk/LPT1.dll","sdk/Dot.", "sdk/./x","A//x"):
            with self.subTest(bad=bad),self.assertRaises(ValueError):b.archive_plan([i(bad)])
        for group in ([i("A/x"),i("a/y")],[i("a"),i("a/b")],[i("a"),i("a")],
                      [i("a",stat.S_IFLNK)],[i("a"),i("A")]):
            with self.assertRaises(ValueError):b.archive_plan(group)
        attr=i("win.reparse");attr.external_attr=0x400
        with self.assertRaises(ValueError):b.archive_plan([attr])

    def test_exact_sdk_archive_header_plan_without_expanding(self):
        src=b.HERE.parent/"traceprocessing-provenance"/"sdk-offline-inspection"/b.SDK_FILENAME
        if not src.is_file():self.skipTest("local official inspection store not mounted")
        with zipfile.ZipFile(src) as z:
            plan=b.archive_plan(z.infolist())
        self.assertEqual(len(plan),b.SDK_MEMBERS)
        self.assertLess(sum(x.file_size for x in plan),1024**3)

    def test_exact_restore_hash_and_graph_oracles(self):
        spec={"microsoft.windows.eventtracing.processing.all":{"sha512":"42"*64,"version":"1.12.10"},
              "test":{"sha512":"43"*64,"version":"1.0.0"}}
        tables={"version":1,"dependencies":{"net10.0":{
            "Microsoft.Windows.EventTracing.Processing.All":{"type":"Direct","resolved":"1.12.10","contentHash":base64.b64encode(b"B"*64).decode()},
            "Test":{"type":"Transitive","resolved":"1.0.0","contentHash":base64.b64encode(b"C"*64).decode()}}}}
        b.compare_lock(tables,spec)
        for name,value in (("resolved","1.0.1"),("contentHash","bad"),("type","Direct")):
            clone=json.loads(json.dumps(tables))
            clone["dependencies"]["net10.0"]["Test"][name]=value
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,"MISMATCH"):
                b.compare_lock(clone,spec)

    def test_actual_signed_feed_is_staged_and_verifiable_without_install(self):
        src=b.HERE.parent/"traceprocessing-provenance"/"packages"
        if not src.is_dir():self.skipTest("local signed input store not mounted")
        spec=b.t.read_json(b.HERE/b.PACKAGE_LOCK,65536)["packages"]
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/"feed"
            files,map=b.package_inputs(src,dest,spec)
            self.assertEqual(len(files),26)
            self.assertEqual(len(map),22)
            self.assertEqual(sum(p.stat().st_size for p in files),20328521)
            with self.assertRaises(ValueError):
                b.package_inputs(src,Path(tmp)/"other",{**spec,"invalid":spec[next(iter(spec))]})

if __name__=="__main__":unittest.main()
