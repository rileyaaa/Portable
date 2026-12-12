"""Remove unreferenced files from an unpacked PPTX directory.

Usage: python clean.py <unpacked_dir>

Example:
    python clean.py unpacked/

This script removes:
- Orphaned slides (not in sldIdLst) and their relationships
- [trash] directory (unreferenced files)
- Orphaned .rels files for deleted resources
- Unreferenced media, embeddings, charts, diagrams, drawings, ink files
- Unreferenced theme files
- Unreferenced notes slides
- Content-Type overrides for deleted files
"""

import os
import sys
import stat
import tempfile
from pathlib import Path

import defusedxml.minidom
from defusedxml.common import DefusedXmlException
from xml.parsers.expat import ExpatError


if sys.flags.isolated:
    if __name__ == "__main__":
        from _portable_skill import bind
        bind(__file__)

from office.helpers import SLIDE_REL_TYPE, ensure_portable_tree_no_reparse, opc_target, rels_source_part


PRESENTATION_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPE_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


class RefusedToClean(Exception):
    """A relationship graph needs to be understood before any part is removed."""


class CleanupWriteRefused(OSError):
    """A prospective in-place metadata write became unsafe."""


MAX_EDIT_XML = 16 * 1024 * 1024


def _identity(st):
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
            or getattr(st, "st_file_attributes", 0) & 0x400):
        raise CleanupWriteRefused("Cleanup metadata is not an ordinary single-link file.")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode


def _read_edit_xml(path: Path):
    expected = _identity(path.lstat())
    with path.open("rb") as source:
        if _identity(os.fstat(source.fileno())) != expected:
            raise CleanupWriteRefused("Cleanup metadata was replaced while opening it.")
        body = source.read(MAX_EDIT_XML + 1)
        if (len(body) > MAX_EDIT_XML or len(body) != expected[2]
                or _identity(os.fstat(source.fileno())) != expected
                or _identity(path.lstat()) != expected):
            raise CleanupWriteRefused("Cleanup metadata was too large or changed while it was read.")
    return expected, body


def _read_package_xml(path: Path, namespace: str, name: str):
    try:
        prior = _read_edit_xml(path)
        dom = defusedxml.minidom.parseString(prior[1])
    except (OSError, ExpatError, DefusedXmlException) as error:
        raise RefusedToClean(f"Package metadata {name} could not be read safely.") from error
    if (dom.documentElement.namespaceURI, dom.documentElement.localName) != (namespace, name):
        raise RefusedToClean(f"Package metadata {name} has an unsupported document element.")
    return dom, prior


def _publish_metadata(path: Path, original, dom) -> None:
    # The original remains in place until a complete replacement within the
    # same directory is written and re-parsed. A detected new file/edit isn't clobbered.
    body = dom.toxml(encoding="utf-8")
    if len(body) > MAX_EDIT_XML:
        raise CleanupWriteRefused("Prospective cleanup metadata is too large.")
    fd, name = tempfile.mkstemp(prefix=".pptx-clean-", suffix=".tmp", dir=path.parent)
    draft = Path(name)
    try:
        staged_identity = _identity(os.fstat(fd))
    except BaseException:
        os.close(fd)
        raise
    try:
        with os.fdopen(fd, "wb") as dest:
            dest.write(body)
            dest.flush()
            os.fsync(dest.fileno())
        prospective = defusedxml.minidom.parseString(draft.read_bytes())
        if (prospective.documentElement.namespaceURI, prospective.documentElement.localName) != (
            dom.documentElement.namespaceURI, dom.documentElement.localName
        ):
            raise CleanupWriteRefused("Prospective cleanup metadata did not validate.")
        os.chmod(draft, stat.S_IMODE(original[0][-1]))
        staged_check, staged_bytes = _read_edit_xml(draft)
        if staged_check[:2] != staged_identity[:2] or staged_bytes != body:
            raise CleanupWriteRefused("Prospective cleanup metadata was replaced.")
        if _read_edit_xml(path) != original:
            raise CleanupWriteRefused("Cleanup metadata changed; its latest contents were left as-is.")
        os.replace(draft, path)
    finally:
        try:
            if _identity(draft.lstat())[:2] == staged_identity[:2]:
                draft.unlink()
        except (FileNotFoundError, CleanupWriteRefused):
            pass


def _direct_children(element, namespace, local_name):
    return [
        child for child in element.childNodes
        if child.nodeType == child.ELEMENT_NODE
        and child.namespaceURI == namespace and child.localName == local_name
    ]


def _read_slide_manifest(unpacked_dir: Path, on_disk: set[str]):
    presentation = unpacked_dir / "ppt" / "presentation.xml"
    relationships = unpacked_dir / "ppt" / "_rels" / "presentation.xml.rels"
    pres_dom, _pres_original = _read_package_xml(presentation, PRESENTATION_NS, "presentation")
    rels_dom, rels_original = _read_package_xml(relationships, PACKAGE_REL_NS, "Relationships")
    pres = pres_dom.documentElement
    root_rels = rels_dom.documentElement

    lists = _direct_children(pres, PRESENTATION_NS, "sldIdLst")
    if len(lists) > 1 or (not lists and on_disk):
        raise RefusedToClean("The presentation does not supply one readable active slide list.")
    slide_list = lists[0] if lists else None
    items = _direct_children(slide_list, PRESENTATION_NS, "sldId") if slide_list is not None else []
    # Do not interpret unknown elements inside the list as proof that a slide
    # is unused. In particular, an unsupported wrapped reference may be live.
    if slide_list is not None and len(items) != sum(child.nodeType == child.ELEMENT_NODE for child in slide_list.childNodes):
        raise RefusedToClean("The active slide list contains unsupported entries.")

    active_ids = [item.getAttributeNS(OFFICE_REL_NS, "id") for item in items]
    if any(not rid for rid in active_ids) or len(set(active_ids)) != len(active_ids):
        raise RefusedToClean("The active slide list contains a missing or duplicate relationship ID.")

    source = rels_source_part(relationships, unpacked_dir)
    slide_rels = {}
    seen_ids = set()
    rel_items = _direct_children(root_rels, PACKAGE_REL_NS, "Relationship")
    if len(rel_items) != sum(child.nodeType == child.ELEMENT_NODE for child in root_rels.childNodes):
        raise RefusedToClean("The presentation relationships contain unsupported entries.")
    for rel in rel_items:
        rid = rel.getAttribute("Id")
        if not rid or rid in seen_ids:
            raise RefusedToClean("The presentation relationships contain a missing or duplicate ID.")
        seen_ids.add(rid)
        if rel.getAttribute("Type") == SLIDE_REL_TYPE:
            slide_rels[rid] = (
                rel, opc_target(rel.getAttribute("Target"), source, rel.getAttribute("TargetMode"))
            )
    # A slide relationship may also be used by a custom show or another
    # presentation element. If it still has such a reference, it is not an orphan.
    if not lists and slide_rels:
        raise RefusedToClean("The presentation has slide relationships but no active slide list.")
    related = set(active_ids)
    for element in pres.getElementsByTagName("*"):
        for i in range(element.attributes.length):
            attr = element.attributes.item(i)
            if attr.namespaceURI == OFFICE_REL_NS and attr.value in slide_rels:
                related.add(attr.value)
    active = set()
    for rid in sorted(related):
        if rid not in slide_rels or slide_rels[rid][1] not in on_disk:
            raise RefusedToClean("An active slide does not resolve to a supported slide file.")
        part = slide_rels[rid][1]
        if part in active:
            raise RefusedToClean("Multiple active slide IDs reference the same slide file.")
        active.add(part)
    return active, relationships, rels_dom, rels_original, slide_rels


def remove_orphaned_slides(unpacked_dir: Path) -> list[str]:
    slides_dir = unpacked_dir / "ppt" / "slides"
    slides_rels_dir = slides_dir / "_rels"
    slides = sorted(slides_dir.glob("slide*.xml"))
    parts = {slide.relative_to(unpacked_dir).as_posix() for slide in slides}
    referenced, pres_rels_path, rels_dom, rels_original, slide_rels = _read_slide_manifest(unpacked_dir, parts)
    other_relationships = (p for p in sorted(unpacked_dir.rglob("*.rels")) if p != pres_rels_path)
    inbound = {p.as_posix() for p in _referenced_by(other_relationships, unpacked_dir)}
    orphans = parts - referenced - inbound

    dangling = [node for node, part in slide_rels.values() if part in orphans]
    if dangling:
        for node in dangling:
            node.parentNode.removeChild(node)
        # Finish the complete verified relationship update before any files
        # it refers to are deleted. A refusal leaves both slides in place.
        _publish_metadata(pres_rels_path, rels_original, rels_dom)

    removed = []

    for slide_file in slides:
        if slide_file.relative_to(unpacked_dir).as_posix() in orphans:
            rel_path = slide_file.relative_to(unpacked_dir)
            slide_file.unlink()
            removed.append(rel_path.as_posix())

            rels_file = slides_rels_dir / f"{slide_file.name}.rels"
            if rels_file.exists():
                rels_file.unlink()
                removed.append(rels_file.relative_to(unpacked_dir).as_posix())

    return removed


def remove_trash_directory(unpacked_dir: Path) -> list[str]:
    trash_dir = unpacked_dir / "[trash]"
    removed = []

    if trash_dir.exists() and trash_dir.is_dir():
        for file_path in trash_dir.iterdir():
            if file_path.is_file():
                rel_path = file_path.relative_to(unpacked_dir)
                removed.append(rel_path.as_posix())
                file_path.unlink()
        trash_dir.rmdir()

    return removed


def _referenced_by(rels_files, unpacked_dir: Path) -> set:
    referenced = set()

    for rels_file in rels_files:
        source_part = rels_source_part(rels_file, unpacked_dir)
        dom = defusedxml.minidom.parse(str(rels_file))
        for rel in dom.getElementsByTagNameNS(PACKAGE_REL_NS, "Relationship"):
            part = opc_target(
                rel.getAttribute("Target"), source_part, rel.getAttribute("TargetMode")
            )
            if part is not None:
                referenced.add(Path(part))

    return referenced


def remove_orphaned_rels_files(unpacked_dir: Path) -> list[str]:
    resource_dirs = ["charts", "diagrams", "drawings"]
    removed = []

    for dir_name in resource_dirs:
        rels_dir = unpacked_dir / "ppt" / dir_name / "_rels"
        if not rels_dir.exists():
            continue

        for rels_file in rels_dir.glob("*.rels"):
            resource_file = rels_dir.parent / rels_file.name.replace(".rels", "")
            if not resource_file.exists():
                rels_file.unlink()
                removed.append(rels_file.relative_to(unpacked_dir).as_posix())

    return removed


def get_referenced_files(unpacked_dir: Path) -> set:
    return _referenced_by(sorted(unpacked_dir.rglob("*.rels")), unpacked_dir)


def remove_orphaned_files(unpacked_dir: Path, referenced: set) -> list[str]:
    resource_dirs = ["media", "embeddings", "charts", "diagrams", "tags", "drawings", "ink"]
    removed = []

    for dir_name in resource_dirs:
        dir_path = unpacked_dir / "ppt" / dir_name
        if not dir_path.exists():
            continue

        for file_path in dir_path.glob("*"):
            if not file_path.is_file():
                continue
            rel_path = file_path.relative_to(unpacked_dir)
            if rel_path not in referenced:
                file_path.unlink()
                removed.append(rel_path.as_posix())

    theme_dir = unpacked_dir / "ppt" / "theme"
    if theme_dir.exists():
        for file_path in theme_dir.glob("theme*.xml"):
            rel_path = file_path.relative_to(unpacked_dir)
            if rel_path not in referenced:
                file_path.unlink()
                removed.append(rel_path.as_posix())
                theme_rels = theme_dir / "_rels" / f"{file_path.name}.rels"
                if theme_rels.exists():
                    theme_rels.unlink()
                    removed.append(theme_rels.relative_to(unpacked_dir).as_posix())

    notes_dir = unpacked_dir / "ppt" / "notesSlides"
    if notes_dir.exists():
        for file_path in notes_dir.glob("*.xml"):
            if not file_path.is_file():
                continue
            rel_path = file_path.relative_to(unpacked_dir)
            if rel_path not in referenced:
                file_path.unlink()
                removed.append(rel_path.as_posix())

        notes_rels_dir = notes_dir / "_rels"
        if notes_rels_dir.exists():
            for file_path in notes_rels_dir.glob("*.rels"):
                notes_file = notes_dir / file_path.name.replace(".rels", "")
                if not notes_file.exists():
                    file_path.unlink()
                    removed.append(file_path.relative_to(unpacked_dir).as_posix())

    return removed


def update_content_types(unpacked_dir: Path, removed_files: list[str], manifest) -> None:
    ct_path = unpacked_dir / "[Content_Types].xml"
    dom, original = manifest
    changed = False

    for override in list(dom.getElementsByTagNameNS(CONTENT_TYPE_NS, "Override")):
        part_name = override.getAttribute("PartName").lstrip("/")
        if part_name in removed_files:
            if override.parentNode:
                override.parentNode.removeChild(override)
                changed = True

    if changed:
        _publish_metadata(ct_path, original, dom)


def clean_unused_files(unpacked_dir: Path) -> list[str]:
    all_removed = []
    ct_path = unpacked_dir / "[Content_Types].xml"
    # Catch invalid content types before the first in-place edit or deletion.
    manifest = _read_package_xml(ct_path, CONTENT_TYPE_NS, "Types")

    if list(unpacked_dir.rglob("*.rels")) and not get_referenced_files(unpacked_dir):
        raise RefusedToClean(
            "no relationship in this package names a part we can resolve. "
            "Refusing to treat every file as unreferenced."
        )

    slides_removed = remove_orphaned_slides(unpacked_dir)
    all_removed.extend(slides_removed)

    trash_removed = remove_trash_directory(unpacked_dir)
    all_removed.extend(trash_removed)

    while True:
        removed_rels = remove_orphaned_rels_files(unpacked_dir)
        referenced = get_referenced_files(unpacked_dir)
        removed_files = remove_orphaned_files(unpacked_dir, referenced)

        total_removed = removed_rels + removed_files
        if not total_removed:
            break

        all_removed.extend(total_removed)

    if all_removed:
        update_content_types(unpacked_dir, all_removed, manifest)

    return all_removed


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if len(sys.argv) != 2:
        print("Usage: python clean.py <unpacked_dir>", file=sys.stderr)
        print("Example: python clean.py unpacked/", file=sys.stderr)
        sys.exit(1)

    try:
        unpacked_dir = ensure_portable_tree_no_reparse(sys.argv[1])
    except (FileNotFoundError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if not unpacked_dir.exists():
        print(f"Error: {unpacked_dir} not found", file=sys.stderr)
        sys.exit(1)

    try:
        removed = clean_unused_files(unpacked_dir)
    except (RefusedToClean, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        print("Nothing was deleted.", file=sys.stderr)
        sys.exit(1)
    except (OSError, ExpatError, DefusedXmlException) as e:
        print(f"Cleanup stopped safely where possible: {e}", file=sys.stderr)
        print("Earlier successful edits to this unpacked directory may remain.", file=sys.stderr)
        sys.exit(1)

    if removed:
        print(f"Removed {len(removed)} unreferenced files:")
        for f in removed:
            print(f"  {f}")
    else:
        print("No unreferenced files found")
