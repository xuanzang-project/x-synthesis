from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

TOKEN_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|[A-Za-z_][A-Za-z0-9_.$/+:-]*|'
    r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|[{}():;,]'
)


@dataclass
class Group:
    name: str
    args: list[str] = field(default_factory=list)
    attrs: dict[str, str] = field(default_factory=dict)
    children: list["Group"] = field(default_factory=list)


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return bytes(value[1:-1], "utf-8").decode("unicode_escape")
    return value


def _tokens(text: str) -> list[str]:
    text = re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.DOTALL)
    tokens = TOKEN_RE.findall(text)
    if not tokens:
        raise ValueError("Liberty file contains no tokens")
    return tokens


def _parse_scope(
    tokens: list[str], index: int, closing: bool = False
) -> tuple[list[Group], dict[str, str], int]:
    groups: list[Group] = []
    attrs: dict[str, str] = {}
    while index < len(tokens):
        token = tokens[index]
        if token == "}":
            if not closing:
                raise ValueError("Unexpected closing brace in Liberty file")
            return groups, attrs, index + 1
        if token in {";", ","}:
            index += 1
            continue
        if token in {"{", ")", ":"}:
            raise ValueError(f"Unexpected token {token!r} in Liberty file")

        name = _unquote(token)
        index += 1
        if index < len(tokens) and tokens[index] == ":":
            index += 1
            value: list[str] = []
            while index < len(tokens) and tokens[index] != ";":
                value.append(tokens[index])
                index += 1
            if index == len(tokens):
                raise ValueError(f"Unterminated Liberty attribute {name!r}")
            index += 1
            attrs[name] = _unquote(" ".join(value))
            continue
        if index >= len(tokens) or tokens[index] != "(":
            while index < len(tokens) and tokens[index] not in {";", "}"}:
                index += 1
            if index < len(tokens) and tokens[index] == ";":
                index += 1
            continue

        index += 1
        args: list[str] = []
        arg: list[str] = []
        depth = 1
        while index < len(tokens) and depth:
            current = tokens[index]
            if current == "(":
                depth += 1
            elif current == ")":
                depth -= 1
                if depth == 0:
                    if arg:
                        args.append(_unquote(" ".join(arg)))
                    index += 1
                    break
            if current == "," and depth == 1:
                args.append(_unquote(" ".join(arg)))
                arg = []
            else:
                arg.append(current)
            index += 1
        if depth:
            raise ValueError(f"Unterminated argument list for Liberty group {name!r}")
        group = Group(name=name, args=args)
        if index < len(tokens) and tokens[index] == "{":
            group.children, group.attrs, index = _parse_scope(
                tokens, index + 1, closing=True
            )
        groups.append(group)
    if closing:
        raise ValueError("Unterminated group in Liberty file")
    return groups, attrs, index


@dataclass(frozen=True)
class Cell:
    name: str
    area: str | None
    pins: dict[str, str]
    functions: dict[str, str]


@dataclass(frozen=True)
class LibertyView:
    path: Path
    name: str
    cells: dict[str, Cell]
    operating_conditions: dict[str, dict[str, str]]


def load_liberty(path: str | Path) -> LibertyView:
    source = Path(path)
    tokens = _tokens(source.read_text(encoding="utf-8"))
    groups, _, _ = _parse_scope(tokens, 0)
    libraries = [group for group in groups if group.name == "library"]
    if len(libraries) != 1:
        raise ValueError(f"{source}: expected exactly one library group, found {len(libraries)}")
    library = libraries[0]
    cells: dict[str, Cell] = {}
    for cell_group in (child for child in library.children if child.name == "cell"):
        if not cell_group.args:
            raise ValueError(f"{source}: cell group is missing its name")
        cell_name = cell_group.args[0]
        if cell_name in cells:
            raise ValueError(f"{source}: duplicate cell group {cell_name!r}")
        pins: dict[str, str] = {}
        functions: dict[str, str] = {}
        for pin in (child for child in cell_group.children if child.name == "pin"):
            if not pin.args:
                continue
            pin_name = pin.args[0]
            direction = pin.attrs.get("direction", "").lower()
            pins[pin_name] = direction
            if direction == "output" and "function" in pin.attrs:
                functions[pin_name] = pin.attrs["function"]
        cells[cell_name] = Cell(
            name=cell_name,
            area=cell_group.attrs.get("area"),
            pins=pins,
            functions=functions,
        )
    conditions = {
        group.args[0]: dict(group.attrs)
        for group in library.children
        if group.name == "operating_conditions" and group.args
    }
    return LibertyView(
        path=source,
        name=library.args[0] if library.args else source.stem,
        cells=cells,
        operating_conditions=conditions,
    )


def validate_cell_compatibility(
    reference: LibertyView, candidate: LibertyView, cell_names: set[str]
) -> None:
    errors: list[str] = []
    for name in sorted(cell_names):
        if name.startswith("$_"):
            continue
        left = reference.cells.get(name)
        right = candidate.cells.get(name)
        if left is None or right is None:
            errors.append(f"{name}: missing from {reference.path if left is None else candidate.path}")
            continue
        if left.pins != right.pins:
            errors.append(f"{name}: pin directions differ")
        if not left.functions or not right.functions:
            errors.append(f"{name}: missing combinational output function")
        normalize = lambda values: {
            pin: re.sub(r"\s+", "", function).lower()
            for pin, function in values.items()
        }
        if normalize(left.functions) != normalize(right.functions):
            errors.append(f"{name}: output functions differ")
        if left.area is not None and right.area is not None:
            try:
                if float(left.area) != float(right.area):
                    errors.append(f"{name}: cell areas differ ({left.area} vs {right.area})")
            except ValueError:
                if left.area != right.area:
                    errors.append(f"{name}: cell areas differ ({left.area} vs {right.area})")
    if errors:
        raise ValueError(
            f"Incompatible Liberty views {reference.path} and {candidate.path}: "
            + "; ".join(errors)
        )
