"""Resolve sibling imports for bundled skill CLIs without changing sys.path."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import stat
import sys
from types import ModuleType


_PDF = {
    "check_bounding_boxes.py", "check_fillable_fields.py", "convert_pdf_to_images.py",
    "create_validation_image.py", "extract_form_field_info.py", "extract_form_structure.py",
    "fill_fillable_fields.py", "fill_pdf_form_with_annotations.py",
}
_OFFICE = {
    "docx": {"accept_changes.py", "comment.py", "merge_runs.py"},
    "pptx": {"add_slide.py", "clean.py", "thumbnail.py"},
    "xlsx": {"recalc.py"},
}


def _checked(path):
    for directory in reversed(path.parents):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise RuntimeError("Skill helper must use ordinary package directories")
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & 0x400):
        raise RuntimeError("Skill helper must be an ordinary single-link package file")


def _dependencies(root, script):
    relative = script.relative_to(root / "home" / "skills").parts
    if len(relative) < 3 or relative[1] != "scripts":
        raise RuntimeError("Unexpected skill entry point")
    skill = relative[0]
    if skill == "pdf" and len(relative) == 3 and script.name in _PDF:
        files = {"portable_safety": script.parent / "portable_safety.py"}
        if script.name == "fill_fillable_fields.py":
            files["extract_form_field_info"] = script.parent / "extract_form_field_info.py"
        return files
    if skill in _OFFICE:
        if relative[2:] == ("office", "safe_ooxml.py"):
            return {"helpers": script.parent / "helpers" / "__init__.py"}
        if len(relative) == 3 and script.name in _OFFICE[skill]:
            directory = script.parent / "office"
            files = {"office.helpers": directory / "helpers" / "__init__.py"}
            if script.name in {"accept_changes.py", "thumbnail.py", "recalc.py"}:
                files["office.soffice"] = directory / "soffice.py"
            return files
    raise RuntimeError("Unexpected skill entry point")


def bind(entry):
    """For one isolated CLI process. Never discover modules from a work directory."""
    loader = Path(__file__).absolute()
    root = loader.parents[2]
    if (not sys.flags.isolated or loader != root / "tool/python/_portable_skill.py"
            or Path(sys.executable) != loader.with_name("python.exe")):
        raise RuntimeError("Use this package's isolated Python")
    script = Path(entry).absolute()
    files = _dependencies(root, script)
    for path in (loader, Path(sys.executable), root / "env.ps1", root / "codex.exe",
                 script, *files.values()):
        _checked(path)
    office = "office.helpers" in files
    if any(name in sys.modules for name in files) or (office and "office" in sys.modules):
        raise RuntimeError("Unexpected preloaded skill modules")
    if office:
        namespace = ModuleType("office")
        namespace.__path__ = ()
        sys.modules["office"] = namespace
    for name, path in files.items():
        spec = spec_from_file_location(name, path)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module
        if office:
            setattr(namespace, name.split(".")[1], module)
