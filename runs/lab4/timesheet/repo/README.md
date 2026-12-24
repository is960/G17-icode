# timesheet

A command-line timesheet tool written in Python 3.12. It uses only the
standard library, so no third-party dependencies are required.

## Requirements

- Python 3.12 or newer

## Installation

Install the package in editable mode from the repository root:

```bash
python -m pip install -e .
```

## Usage

Run the tool from the directory you want to work in:

```bash
python -m pkg.cli
```

Data files are read from and written to the **current working directory**,
so always run the command from the directory that should contain them.

## Exit codes

- `0` — the command finished successfully.
- `1` — a general error occurred (for example, invalid input or a missing data file).
- `2` — a command-line usage error (for example, an unknown or malformed argument).
