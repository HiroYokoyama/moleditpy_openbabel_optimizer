import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest
from rdkit import Chem
from rdkit.Chem import AllChem

import openbabel_optimizer
from openbabel_optimizer import runtime


def ethanol():
    mol = Chem.AddHs(Chem.MolFromSmiles("CCO"))
    assert AllChem.EmbedMolecule(mol, randomSeed=42) == 0
    return mol


def test_registration_loads_neither_qt_nor_babel():
    command = (
        "import sys, openbabel_optimizer as p; "
        "from unittest.mock import Mock; c=Mock(); p.initialize(c); "
        "assert c.register_optimization_method.call_count == 5; "
        "assert c.add_menu_action.call_count == 1; "
        "assert not any(n.startswith(('openbabel.', 'PySide6')) for n in sys.modules)"
    )
    subprocess.run([sys.executable, "-c", command], check=True)


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        [[1, 2]],
        [[1, 2, float("nan")]],
        [[1, 2, float("inf")]],
        [[True, 2, 3]],
        [["1", 2, 3]],
    ],
)
def test_invalid_coordinates_rejected(value):
    with pytest.raises(ValueError):
        runtime.validate_coordinates(value, 1)


def test_valid_coordinates():
    assert runtime.validate_coordinates([[1, 2.5, -3]], 1) == [[1.0, 2.5, -3.0]]


def test_frozen_build_requires_external_python(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("MOLEDITPY_OPENBABEL_PYTHON", raising=False)
    with pytest.raises(RuntimeError, match="standalone Python"):
        runtime.python_executable()
    with pytest.raises(ValueError, match="standalone Python"):
        runtime.python_executable(sys.executable)


def test_configured_python_path(monkeypatch):
    monkeypatch.setenv("MOLEDITPY_OPENBABEL_PYTHON", sys.executable)
    assert runtime.python_executable() == str(Path(sys.executable).absolute())


@pytest.mark.parametrize("source", ["running", "configured", "environment"])
def test_virtual_environment_link_is_not_followed(monkeypatch, tmp_path, source):
    # A venv on Linux and macOS holds a link to the system Python. Its packages
    # are found only when the link itself is started.
    system = tmp_path / "system-python"
    system.write_text("")
    link = tmp_path / "venv-python"
    try:
        link.symlink_to(system)
    except OSError:
        pytest.skip("Symbolic links are not permitted here")
    monkeypatch.delenv("MOLEDITPY_OPENBABEL_PYTHON", raising=False)
    configured = ""
    if source == "running":
        monkeypatch.setattr(sys, "executable", str(link))
    elif source == "configured":
        configured = str(link)
    else:
        monkeypatch.setenv("MOLEDITPY_OPENBABEL_PYTHON", str(link))
    assert runtime.python_executable(configured) == str(link)


def test_frozen_editor_is_rejected_through_a_link(monkeypatch, tmp_path):
    editor = tmp_path / "MoleditPy"
    editor.write_text("")
    link = tmp_path / "python"
    try:
        link.symlink_to(editor)
    except OSError:
        pytest.skip("Symbolic links are not permitted here")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(editor))
    with pytest.raises(ValueError, match="standalone Python"):
        runtime.python_executable(str(link))


def test_frozen_child_environment_is_sanitized(monkeypatch, tmp_path):
    bundle = tmp_path / "bundle"
    user = tmp_path / "user"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", str(bundle))
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", str(user))
    monkeypatch.setenv("PATH", os.pathsep.join([str(bundle / "Qt"), str(user)]))
    monkeypatch.setenv("PYTHONHOME", str(bundle))
    monkeypatch.setenv("PYTHONPATH", str(bundle))
    env = runtime._child_environment()
    assert env["LD_LIBRARY_PATH"] == str(user)
    assert env["PATH"] == str(user)
    assert "PYTHONHOME" not in env and "PYTHONPATH" not in env
    assert os.environ["LD_LIBRARY_PATH"] == str(bundle)


@pytest.mark.parametrize("cancel", [True, False])
def test_cancel_or_timeout_kills_real_child(monkeypatch, cancel):
    children = []

    def spawn(_command, env):
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        children.append(child)
        return child

    monkeypatch.setattr(runtime, "_spawn", spawn)
    event = threading.Event()
    timer = threading.Timer(0.15, event.set)
    if cancel:
        timer.start()
    try:
        with pytest.raises(runtime.OptimizationCancelled if cancel else TimeoutError):
            runtime.optimize(
                "", 1, "UFF", cancelled=event, timeout=5 if cancel else 0.05
            )
    finally:
        if cancel:
            timer.cancel()
            timer.join()
    assert len(children) == 1
    assert children[0].poll() is not None


def test_already_cancelled_never_starts_child(monkeypatch):
    event = threading.Event()
    event.set()
    monkeypatch.setattr(runtime, "_spawn", lambda *_: pytest.fail("child was spawned"))
    with pytest.raises(runtime.OptimizationCancelled):
        runtime.optimize("", 1, "UFF", cancelled=event)


@pytest.fixture(scope="module")
def engine_python():
    executable = os.environ.get("OPENBABEL_TEST_PYTHON", sys.executable)
    check = subprocess.run(
        [
            executable,
            "-c",
            "from importlib.metadata import version; assert version('openbabel').startswith('3.2.')",
        ],
        capture_output=True,
        text=True,
    )
    if check.returncode:
        pytest.skip("Official Open Babel 3.2.x is not installed in engine Python")
    return executable


@pytest.mark.parametrize("method", openbabel_optimizer.FORCE_FIELDS)
def test_real_force_field_preserves_atoms_and_parent_isolation(engine_python, method):
    molecule = ethanol()
    original = molecule.GetConformer().GetPositions().copy()
    coordinates = runtime.optimize(
        Chem.MolToMolBlock(molecule),
        molecule.GetNumAtoms(),
        method,
        max_iterations=25,
        executable=engine_python,
    )
    assert len(coordinates) == 9
    assert (molecule.GetConformer().GetPositions() == original).all()
    assert "openbabel._openbabel" not in sys.modules


def test_real_failed_child(engine_python):
    molecule = ethanol()
    with pytest.raises(RuntimeError, match="Unsupported Open Babel force field"):
        runtime.optimize(
            Chem.MolToMolBlock(molecule), 9, "unknown", executable=engine_python
        )


def test_external_engine_from_frozen_editor(engine_python, monkeypatch, tmp_path):
    # The frozen executable is not Python. Only the selected external engine
    # may be spawned; this also exercises Windows' DLL-directory restoration.
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "MoleditPy"))
    molecule = ethanol()
    coordinates = runtime.optimize(
        Chem.MolToMolBlock(molecule),
        9,
        "UFF",
        max_iterations=5,
        executable=engine_python,
    )
    assert len(coordinates) == 9
    assert "openbabel._openbabel" not in sys.modules


def test_worker_rejects_invalid_iteration_budget(engine_python):
    worker = Path(runtime.__file__).with_name("_worker.py")
    result = subprocess.run(
        [engine_python, str(worker)],
        input=json.dumps({"method": "UFF", "max_iterations": True}),
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "max_iterations" in result.stderr


@pytest.fixture(scope="module")
def any_engine_python():
    """Open Babel 3.1 has the same GAFF and Ghemical gaps as 3.2."""
    executable = os.environ.get("OPENBABEL_TEST_PYTHON", sys.executable)
    check = subprocess.run(
        [executable, "-c", "from openbabel import pybel; assert pybel.ob"],
        capture_output=True,
        text=True,
    )
    if check.returncode:
        pytest.skip("Open Babel is not installed in engine Python")
    return executable


def run_engine(executable, smiles, method):
    molecule = Chem.AddHs(Chem.MolFromSmiles(smiles))
    assert AllChem.EmbedMolecule(molecule, randomSeed=4) == 0
    points = runtime.optimize(
        Chem.MolToMolBlock(molecule),
        molecule.GetNumAtoms(),
        method,
        max_iterations=200,
        executable=executable,
    )
    return molecule, points


@pytest.mark.parametrize(
    "smiles, method, named",
    [
        ("C[Si](C)(C)C", "GAFF", "Si-C"),
        ("C[Si](C)(C)C", "Ghemical", "Si-C"),
        ("C[N+](=O)[O-]", "Ghemical", "O-N"),
        ("CS(=O)(=O)Nc1ccccc1", "Ghemical", "S-N"),
        ("c1ccsc1", "Ghemical", "S-C"),
        ("OB(O)c1ccccc1", "GAFF", "B, C-B, O-B"),
        ("C[Zn]C", "GAFF", "Zn-C"),
    ],
)
def test_missing_parameters_are_refused(any_engine_python, smiles, method, named):
    with pytest.raises(RuntimeError) as error:
        run_engine(any_engine_python, smiles, method)
    message = str(error.value)
    assert message.startswith(f"{method} has no parameters for some bonds")
    assert f"({named})" in message
    assert "Traceback" not in message


@pytest.mark.parametrize(
    "smiles, method",
    [
        ("CCO", "GAFF"),
        ("CCO", "Ghemical"),
        ("CS(=O)(=O)Nc1ccccc1", "GAFF"),
        ("C[N+](=O)[O-]", "GAFF"),
        ("C[Si](C)(C)C", "UFF"),
        ("C[Si](C)(C)C", "MMFF94"),
        # GAFF lacks the aldehyde C-H here, but the stand-in length is right.
        ("C=CC=O", "GAFF"),
        # A free ion has no bond that could collapse.
        ("[Na+].CC(=O)[O-]", "GAFF"),
        ("[Cl-].CC[NH3+]", "GAFF"),
        ("[Cl-].CC[NH3+]", "Ghemical"),
    ],
)
def test_usable_parameters_are_accepted(any_engine_python, smiles, method):
    molecule, points = run_engine(any_engine_python, smiles, method)
    table = Chem.GetPeriodicTable()
    for bond in molecule.GetBonds():
        ends = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        length = math.dist(points[ends[0]], points[ends[1]])
        radii = sum(
            table.GetRcovalent(molecule.GetAtomWithIdx(i).GetAtomicNum()) for i in ends
        )
        assert length > 0.75 * radii
