# Changelog

## 1.0.2 (2026-12-23)

- Refuse GAFF and Ghemical when they have no parameters for a bond or an atom.
  Open Babel then used a rest length of 1.10 A and reported success, so bonds
  collapsed without a message: Si-C, B-O, Se-C and metal bonds with both
  methods, some C-N bonds of heteroaromatic rings (imidazole) with GAFF, and
  sulfonamides, nitro compounds, thiophene, furan and uracil with Ghemical.
  GAFF also stretched water to 1.10 A. Repeat such structures with UFF or MMFF94.
- Say after a GAFF or Ghemical run that the positions of free ions (Na+, Cl-) are
  only rough: both methods treat them as uncharged hydrogen atoms.
- Fix every run failing with "No module named 'openbabel'" when MoleditPy, or the
  selected Python, is in a virtual environment on Linux or macOS.

## 1.0.1 (2026-11-02)

- Offer first-party runtime code under GPL-2.0-or-later so the standalone
  Open Babel worker can use GPLv2 and the PySide6 GUI can use GPLv3.
- Include GPLv2 text and process-boundary licensing notes in all distribution formats.
- Preserve the original grants for historical releases.

## 1.0.0

- Add optional Open Babel MMFF94s, MMFF94, UFF, GAFF and Ghemical optimizers
  through MoleditPy 5's public plugin API.
- Keep Open Babel native libraries in a separate process, with cancellation,
  timeout handling, and validation before applying coordinates.
- Support an external Python interpreter for frozen editor builds.
- Keep the plugin independently licensed under GPL-3.0-or-later.
