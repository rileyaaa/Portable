"""Accept all tracked changes in a DOCX file using LibreOffice.

Requires LibreOffice (soffice) to be installed.
"""

import argparse
import logging
import os
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from office.helpers import portable_temporary_directory, resolve_portable_path
from office.soffice import get_soffice_env, get_soffice_executable

logger = logging.getLogger(__name__)


ACCEPT_CHANGES_MACRO = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE script:module PUBLIC "-//OpenOffice.org//DTD OfficeDocument 1.0//EN" "module.dtd">
<script:module xmlns:script="http://openoffice.org/2000/script" script:name="Module1" script:language="StarBasic">
    Sub AcceptAllTrackedChanges()
        Dim document As Object
        Dim dispatcher As Object

        document = ThisComponent.CurrentController.Frame
        dispatcher = createUnoService("com.sun.star.frame.DispatchHelper")

        dispatcher.executeDispatch(document, ".uno:AcceptAllTrackedChanges", "", 0, Array())
        ThisComponent.store()
        ThisComponent.close(True)
    End Sub
</script:module>"""


def accept_changes(
    input_file: str,
    output_file: str,
) -> tuple[None, str]:
    try:
        input_path = resolve_portable_path(input_file, must_exist=True, kind="file")
        output_path = resolve_portable_path(output_file, must_exist=False)
    except (FileNotFoundError, RuntimeError) as e:
        return None, f"Error: {e}"

    if not input_path.exists():
        return None, f"Error: Input file not found: {input_file}"

    if input_path.suffix.lower() != ".docx":
        return None, f"Error: Input file is not a DOCX file: {input_file}"
    if output_path.suffix.lower() != ".docx":
        return None, f"Error: Output file must have a .docx extension: {output_file}"

    # Work only on a staged copy. On timeout, invalid XML or residual tracked
    # changes, keep the prior destination (including an in-place input) intact.
    try:
        with portable_temporary_directory(prefix="libreoffice_docx_") as temporary:
            scratch = Path(temporary)
            profile_path = scratch / "profile"
            staged = scratch / "working.docx"
            shutil.copyfile(input_path, staged)
            if not _setup_libreoffice_macro(profile_path):
                return None, "Error: Failed to setup LibreOffice macro"
            cmd = [
                get_soffice_executable(),
                "--headless",
                f"-env:UserInstallation={profile_path.as_uri()}",
                "--norestore",
                "vnd.sun.star.script:Standard.Module1.AcceptAllTrackedChanges?language=Basic&location=application",
                str(staged),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30,
                                    check=False, env=get_soffice_env())
            if result.returncode != 0:
                return None, f"Error: LibreOffice failed: {result.stderr}"
            _assert_no_tracked_changes(staged)
            output_path = resolve_portable_path(output_file, must_exist=False)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path = resolve_portable_path(output_file, must_exist=False)
            os.replace(staged, output_path)
    except subprocess.TimeoutExpired:
        return None, "Error: LibreOffice timed out while accepting tracked changes"
    except (OSError, RuntimeError, BadZipFile, ElementTree.ParseError, ValueError) as error:
        return None, f"Error: Cannot confirm clean DOCX output: {error}"

    return (
        None,
        f"Successfully accepted all tracked changes: {input_file} -> {output_file}",
    )


def _assert_no_tracked_changes(path: Path) -> None:
    namespaces = (
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
        "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
    )
    revision_tags = {"ins", "del", "delText", "delInstrText", "moveFrom", "moveTo",
                     "moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart",
                     "moveToRangeEnd", "cellIns", "cellDel", "cellMerge", "numberingChange"}
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or "word/document.xml" not in names:
            raise ValueError("Invalid DOCX document part inventory")
        for name in names:
            if not name.startswith("word/") or not name.endswith(".xml"):
                continue
            with archive.open(name) as part:
                events = iter(ElementTree.iterparse(part, events=("start", "end")))
                _, root = next(events)
                if name == "word/document.xml" and root.tag not in {
                    namespace + "document" for namespace in namespaces
                }:
                    raise ValueError("Invalid DOCX main document root")
                for event, node in events:
                    if event != "end":
                        continue
                    for namespace in namespaces:
                        if node.tag.startswith(namespace):
                            local = node.tag[len(namespace):]
                            if local in revision_tags or local.endswith("PrChange"):
                                raise ValueError(f"Tracked changes remain in {name}")
                    node.clear()


def _setup_libreoffice_macro(profile_path: Path) -> bool:
    macro_dir = profile_path / "user" / "basic" / "Standard"
    macro_file = macro_dir / "Module1.xba"

    if macro_file.exists() and "AcceptAllTrackedChanges" in macro_file.read_text():
        return True

    if not macro_dir.exists():
        subprocess.run(
            [
                get_soffice_executable(),
                "--headless",
                f"-env:UserInstallation={profile_path.as_uri()}",
                "--terminate_after_init",
            ],
            capture_output=True,
            timeout=10,
            check=False,
            env=get_soffice_env(),
        )
        macro_dir.mkdir(parents=True, exist_ok=True)

    try:
        macro_file.write_text(ACCEPT_CHANGES_MACRO)
        return True
    except Exception as e:
        logger.warning(f"Failed to setup LibreOffice macro: {e}")
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Accept all tracked changes in a DOCX file"
    )
    parser.add_argument("input_file", help="Input DOCX file with tracked changes")
    parser.add_argument(
        "output_file", help="Output DOCX file (clean, no tracked changes)"
    )
    args = parser.parse_args()

    _, message = accept_changes(args.input_file, args.output_file)
    print(message)

    if "Error" in message:
        raise SystemExit(1)
