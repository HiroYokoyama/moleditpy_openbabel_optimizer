"""Standalone native worker; deliberately imports neither Qt nor RDKit.

Copyright (C) 2026 Hiromichi Yokoyama / HiroYokoyama.
SPDX-License-Identifier: GPL-2.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 2 of the License, or (at your option) any later version.
This program is distributed WITHOUT ANY WARRANTY; without even the implied
warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See LICENSE.
"""

import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any


def _load_pybel() -> Any:
    import openbabel
    from openbabel import pybel

    datadir = os.environ.get("BABEL_DATADIR")
    if not datadir or not (Path(datadir) / "UFF.prm").is_file():
        base = Path(openbabel.__file__).parent
        candidates = [base / "bin" / "data"]
        candidates.extend((base / "share" / "openbabel").glob("*"))
        for candidate in candidates:
            if (candidate / "UFF.prm").is_file():
                os.environ["BABEL_DATADIR"] = str(candidate)
                break
    return pybel


def _setup_with_log(ob: Any, forcefield: Any, molecule: Any) -> tuple[bool, str]:
    """Run Setup() and return its result with the force field log.

    The log is written by C++ to file descriptor 2, so Python's sys.stderr
    cannot catch it.
    """
    sys.stderr.flush()
    original = os.dup(2)
    with tempfile.TemporaryFile() as log:
        os.dup2(log.fileno(), 2)
        try:
            forcefield.SetLogToStdErr()
            forcefield.SetLogLevel(ob.OBFF_LOGLVL_LOW)
            ready = bool(forcefield.Setup(molecule))
        finally:
            forcefield.SetLogLevel(ob.OBFF_LOGLVL_NONE)
            os.dup2(original, 2)
            os.close(original)
        log.seek(0)
        return ready, log.read().decode("utf-8", "replace")


def _missing_parameters(ob: Any, forcefield: Any, molecule: Any, log: str) -> list[str]:
    """Name the bonds and atoms which only got Open Babel's stand-in values."""
    bond_types = {
        frozenset(pair)
        for pair in re.findall(r"PARAMETERS FOR BOND (\S+)-(\S+), USING DEFAULT", log)
    }
    atom_types = set(re.findall(r"VDW PARAMETERS FOR ATOM (\S+), USING HYDROGEN", log))
    if not bond_types and not atom_types:
        return []
    forcefield.GetAtomTypes(molecule)

    def atom_type(atom: Any) -> str:
        return ob.toPairData(atom.GetData("FFAtomType")).GetValue()

    missing = set()
    for bond in ob.OBMolBondIter(molecule):
        ends = (bond.GetBeginAtom(), bond.GetEndAtom())
        if frozenset(atom_type(atom) for atom in ends) not in bond_types:
            continue
        numbers = sorted((atom.GetAtomicNum() for atom in ends), reverse=True)
        # The stand-in rest length is 1.10 A, the normal length of a C-H bond.
        # GAFF needs it for aldehydes and oximes, and their result is right.
        if numbers != [6, 1]:
            missing.add("-".join(ob.GetSymbol(number) for number in numbers))
    for atom in ob.OBMolAtomIter(molecule):
        # A free ion has no bond that could collapse. The editor tells the user
        # that its position is rough.
        if atom.GetExplicitDegree() and atom_type(atom) in atom_types:
            missing.add(ob.GetSymbol(atom.GetAtomicNum()))
    return sorted(missing)


def main() -> None:
    """Read one request and return coordinates, preserving all input atoms."""
    request = json.load(sys.stdin)
    method = request["method"].lower()
    if method not in {"mmff94s", "mmff94", "uff", "gaff", "ghemical"}:
        raise ValueError("Unsupported Open Babel force field.")
    iterations = request["max_iterations"]
    if type(iterations) is not int or not 1 <= iterations <= 100000:
        raise ValueError("max_iterations must be an integer between 1 and 100000.")
    pybel = _load_pybel()
    molecule = pybel.readstring("mol", request["mol_block"])
    forcefield = pybel.ob.OBForceField.FindForceField(method)
    ready, log = False, ""
    if forcefield and method in {"gaff", "ghemical"}:
        ready, log = _setup_with_log(pybel.ob, forcefield, molecule.OBMol)
    elif forcefield:
        ready = forcefield.Setup(molecule.OBMol)
    if not ready:
        sys.stderr.write(log)
        raise RuntimeError(
            f"Open Babel could not parameterize this molecule with {method}."
        )
    # Unlike MMFF94 and UFF, these two report success for a bond they do not
    # know and pull it to 1.10 A. Only the log tells.
    missing = _missing_parameters(pybel.ob, forcefield, molecule.OBMol, log)
    if missing:
        raise SystemExit(
            f"{request['method']} has no parameters for some bonds or atoms of this "
            f"molecule ({', '.join(missing)}). "
            "The molecule was not changed. Use UFF or MMFF94 instead."
        )
    steepest = min(100, iterations)
    forcefield.SteepestDescent(steepest)
    if iterations > steepest:
        forcefield.ConjugateGradients(iterations - steepest)
    forcefield.GetCoordinates(molecule.OBMol)
    coordinates = []
    for index in range(1, molecule.OBMol.NumAtoms() + 1):
        atom = molecule.OBMol.GetAtom(index)
        coordinates.append([atom.GetX(), atom.GetY(), atom.GetZ()])
    json.dump(coordinates, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
