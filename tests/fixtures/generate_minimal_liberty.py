#!/usr/bin/env python3
"""Generate a synthetic, one-point Liberty timing view for smoke tests only."""

import argparse
from pathlib import Path

CELLS = (
    ("BUF", ("A",), "A", 1.0, 0.10),
    ("INV", ("A",), "!A", 1.0, 0.10),
    ("AND2", ("A", "B"), "A&B", 3.0, 0.14),
    ("NAND2", ("A", "B"), "!(A&B)", 2.0, 0.12),
    ("OR2", ("A", "B"), "A|B", 3.0, 0.14),
    ("NOR2", ("A", "B"), "!(A|B)", 2.0, 0.12),
    ("ANDNOT2", ("A", "B"), "A&!B", 3.0, 0.14),
    ("ORNOT2", ("A", "B"), "A|!B", 3.0, 0.14),
    ("XOR2", ("A", "B"), "(A&!B)|(!A&B)", 5.0, 0.20),
    ("XNOR2", ("A", "B"), "(A&B)|(!A&!B)", 5.0, 0.20),
    ("MUX2", ("A", "B", "S"), "(A&!S)|(B&S)", 7.0, 0.22),
    ("AOI21", ("A", "B", "C"), "!(A&(B|C))", 4.0, 0.20),
    ("OAI21", ("A", "B", "C"), "!(A|(B&C))", 4.0, 0.20),
    ("AO21", ("A", "B", "C"), "A&(B|C)", 5.0, 0.20),
    ("OA21", ("A", "B", "C"), "A|(B&C)", 5.0, 0.20),
)


def render(library_name: str, process: float, voltage: float, temperature: float) -> str:
    lines = [
        f"library ({library_name}) {{",
        "    delay_model : table_lookup;",
        '    time_unit : "1ns";',
        "    capacitive_load_unit (1, pf);",
        f"    operating_conditions (pvt) {{ process : {process}; voltage : {voltage}; temperature : {temperature}; }}",
        "    lu_table_template (one_point) {",
        "        variable_1 : input_net_transition;",
        "        variable_2 : total_output_net_capacitance;",
        '        index_1 ("0.01");',
        '        index_2 ("0.001");',
        "    }",
    ]
    for cell, inputs, function, area, delay in CELLS:
        lines.extend(
            [
                f"    cell ({cell}) {{",
                f"        area : {area};",
            ]
        )
        for pin in inputs:
            lines.append(f"        pin ({pin}) {{ direction : input; capacitance : 0.01; }}")
        lines.extend(
            [
                "        pin (Y) {",
                "            direction : output;",
                f'            function : "{function}";',
            ]
        )
        for pin in inputs:
            lines.extend(
                [
                    "            timing () {",
                    f'                related_pin : "{pin}";',
                    "                timing_sense : non_unate;",
                    "                timing_type : combinational;",
                    f'                cell_rise (one_point) {{ values ("{delay}"); }}',
                    f'                cell_fall (one_point) {{ values ("{delay}"); }}',
                    '                rise_transition (one_point) { values ("0.05"); }',
                    '                fall_transition (one_point) { values ("0.05"); }',
                    "            }",
                ]
            )
        lines.extend(["        }", "    }"])
    lines.append("}")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--library-name", default="xuanzang_smoke")
    parser.add_argument("--process", type=float, default=1.0)
    parser.add_argument("--voltage", type=float, default=1.0)
    parser.add_argument("--temperature", type=float, default=25.0)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        render(args.library_name, args.process, args.voltage, args.temperature),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
