from dataclasses import dataclass
import json
import sys


if sys.flags.isolated:
    if __name__ == "__main__":
        from _portable_skill import bind
        bind(__file__)

from portable_safety import PortablePathError, resolve_inside




@dataclass
class RectAndField:
    rect: list[float]
    rect_type: str
    field: dict


def get_bounding_box_messages(fields_json_stream) -> list[str]:
    return _check_bounding_boxes(json.load(fields_json_stream))[0]


def _validate_box_input(fields):
    def number(value):
        return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max

    if not isinstance(fields, dict) or not isinstance(fields.get("form_fields"), list):
        raise ValueError("Expected a form_fields array")
    for i, field in enumerate(fields["form_fields"]):
        where = f"form_fields[{i}]"
        if not isinstance(field, dict):
            raise ValueError(f"{where} must be an object")
        if type(field.get("page_number")) is not int or field["page_number"] < 1:
            raise ValueError(f"{where}.page_number must be a positive integer")
        if not isinstance(field.get("description"), str):
            raise ValueError(f"{where}.description must be a string")
        for key in ("label_bounding_box", "entry_bounding_box"):
            box = field.get(key)
            if not isinstance(box, list) or len(box) != 4 or not all(map(number, box)):
                raise ValueError(f"{where}.{key} must contain four finite numbers")
        text = field.get("entry_text", {})
        if not isinstance(text, dict):
            raise ValueError(f"{where}.entry_text must be an object")
        size = text.get("font_size", 14)
        if not number(size) or size <= 0:
            raise ValueError(f"{where}.entry_text.font_size must be a positive number")


def _check_bounding_boxes(fields: dict) -> tuple[list[str], bool]:
    messages = []
    messages.append(f"Read {len(fields['form_fields'])} fields")

    def rects_intersect(r1, r2):
        disjoint_horizontal = r1[0] >= r2[2] or r1[2] <= r2[0]
        disjoint_vertical = r1[1] >= r2[3] or r1[3] <= r2[1]
        return not (disjoint_horizontal or disjoint_vertical)

    rects_and_fields = []
    has_error = False
    for index, field in enumerate(fields["form_fields"]):
        for kind in ("label", "entry"):
            box = field[f"{kind}_bounding_box"]
            if box[0] >= box[2] or box[1] >= box[3]:
                has_error = True
                messages.append(
                    f"FAILURE: {kind} bounding box for form_fields[{index}] must have "
                    f"positive width and height ({box})"
                )
                if len(messages) >= 20:
                    messages.append("Aborting further checks; fix bounding boxes and try again")
                    return messages, has_error
                continue
            rects_and_fields.append(RectAndField(box, kind, field))

    for i, ri in enumerate(rects_and_fields):
        for j in range(i + 1, len(rects_and_fields)):
            rj = rects_and_fields[j]
            if ri.field["page_number"] == rj.field["page_number"] and rects_intersect(ri.rect, rj.rect):
                has_error = True
                if ri.field is rj.field:
                    messages.append(f"FAILURE: intersection between label and entry bounding boxes for `{ri.field['description']}` ({ri.rect}, {rj.rect})")
                else:
                    messages.append(f"FAILURE: intersection between {ri.rect_type} bounding box for `{ri.field['description']}` ({ri.rect}) and {rj.rect_type} bounding box for `{rj.field['description']}` ({rj.rect})")
                if len(messages) >= 20:
                    messages.append("Aborting further checks; fix bounding boxes and try again")
                    return messages, has_error
        if ri.rect_type == "entry":
            if "entry_text" in ri.field:
                font_size = ri.field["entry_text"].get("font_size", 14)
                entry_height = ri.rect[3] - ri.rect[1]
                if entry_height < font_size:
                    has_error = True
                    messages.append(f"FAILURE: entry bounding box height ({entry_height}) for `{ri.field['description']}` is too short for the text content (font size: {font_size}). Increase the box height or decrease the font size.")
                    if len(messages) >= 20:
                        messages.append("Aborting further checks; fix bounding boxes and try again")
                        return messages, has_error

    if not has_error:
        messages.append("SUCCESS: All bounding boxes are valid")
    return messages, has_error

if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if len(sys.argv) != 2:
        print("Usage: check_bounding_boxes.py [fields.json]")
        sys.exit(1)
    try:
        fields_path = resolve_inside(sys.argv[1], must_exist=True, kind="file")
    except (OSError, PortablePathError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    try:
        with open(fields_path, "rb") as f:
            fields = json.load(f)
    except OSError as e:
        sys.exit(f"Error: {e}")
    except (ValueError, RecursionError) as e:
        sys.exit(f"Error: Invalid JSON: {e}")
    try:
        _validate_box_input(fields)
    except ValueError as e:
        sys.exit(f"Error: {e}")
    messages, has_error = _check_bounding_boxes(fields)
    for msg in messages:
        print(msg)
    if has_error:
        sys.exit(2)
