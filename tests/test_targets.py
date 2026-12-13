"""Every interactive control is at least 44x44 px, read straight from the stylesheet."""

import re
from pathlib import Path

STYLESHEET = Path(__file__).resolve().parent.parent / "records/static/records/app.css"
MINIMUM = 44
FULL = 10**3  # a percentage: as wide as its container, never a thumb-sized box
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
SIZE = re.compile(r"(min-width|min-height|width|height)\s*:\s*([\d.]+)(px|%)")
ELEMENT = re.compile(r"(a|button|label|span|input|select|textarea)[\w-]*$")

# Short or icon-only controls: nothing but their own box can make them big enough.
SQUARE = (
    r"\.take-btn",
    r"\.card-link",
    r"\.row-actions (a|\.inline)",
    r'div\[id\^="id_"\] label',
)
# Controls whose width comes from their text and padding; only the height is a number.
HEIGHT_ONLY = (
    r"\.btn",
    r"button\.tap",
    r"\.pager a",
    r"\.filters a",
    r"\.segmented (button|a)",
    r"\.skip-btn",
    r"\.menu-panel (a|button)",
)
# Form fields take the width of the form, so they must say so.
FIELD = (r'input\[type="text"\]', r'input\[type="number"\]', r"^select$", r"^textarea$")
# A box too small to be a target on its own; the row that wraps it carries the 44 px.
WRAPPED = {r"\.checkbox": r"\.check-label", r"\.choice-grid input": r"\.choice-grid label"}


def rules():
    text = re.sub(r"/\*.*?\*/", "", STYLESHEET.read_text(encoding="utf-8"), flags=re.S)
    return [
        (part.strip(), body)
        for selector, body in RULE.findall(text)
        for part in selector.split(",")
        if part.strip()
    ]


def matches(pattern, selector):
    """True when the control itself, not a descendant such as its icon, is what is styled."""
    head, _, last = selector.rpartition(" ")
    if " " not in pattern:
        return bool(re.search(pattern, last))
    return bool(re.search(pattern, selector)) and bool(ELEMENT.search(last))


def sizes(pattern):
    """Every size the matching rules declare, per axis; a percentage counts as full."""
    found = {"width": [], "height": []}
    for selector, body in rules():
        if not matches(pattern, selector):
            continue
        for prop, number, unit in SIZE.findall(body):
            axis = "height" if prop.endswith("height") else "width"
            # A full-width field is as wide as its row; any other share proves nothing.
            share = FULL if unit == "%" and float(number) == 100 else 0
            found[axis].append(int(float(number)) if unit == "px" else share)
    return found


def test_the_stylesheet_is_where_the_controls_are_styled():
    assert STYLESHEET.is_file()
    assert len(rules()) > 100


def test_short_and_icon_controls_are_44px_each_way():
    too_small = {}
    for pattern in SQUARE:
        found = sizes(pattern)
        short = [axis for axis in ("width", "height") if min(found[axis] or [0]) < MINIMUM]
        if short:
            too_small[pattern] = {"axis": short, "declared": found}
    assert too_small == {}


def test_every_control_with_a_text_width_is_44px_tall():
    too_small = {
        pattern: sizes(pattern)["height"]
        for pattern in HEIGHT_ONLY
        if min(sizes(pattern)["height"] or [0]) < MINIMUM
    }
    assert too_small == {}


def test_a_form_field_is_44px_tall_and_fills_its_row():
    unfair = {}
    for pattern in FIELD:
        found = sizes(pattern)
        if min(found["height"] or [0]) < MINIMUM or max(found["width"] or [0]) < FULL:
            unfair[pattern] = found
    assert unfair == {}


def test_the_checkbox_is_its_label_and_the_label_is_44px_tall():
    for box, wrapper in WRAPPED.items():
        inner = sizes(box)
        # A real box, but deliberately smaller than a thumb: the label is the target.
        assert min(inner["width"] or [0]) >= 20, inner
        assert min(inner["height"] or [0]) >= 20, inner
        assert min(sizes(wrapper)["height"] or [0]) >= MINIMUM, wrapper
