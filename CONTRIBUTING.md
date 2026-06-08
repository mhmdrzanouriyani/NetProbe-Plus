# Contributing to NetProbe++

This is a course project, so the scope is intentionally limited. That said, if you find a bug or want to experiment with the code, here is how the project is structured and how to work with it cleanly.

## Running from source

Always run from the repository root so the package imports resolve:

```
python -m client.client ...
python -m server.server ...
python -m simulator ...
python -m experiments all
python -m analysis ...
streamlit run dashboard/app.py
```

## Code style

- Python 3.10+ only (we use `match`, structural pattern matching is not used yet but `|` union types are).
- Type hints on all public functions.
- Docstrings on all public classes and functions. Private helpers (`_name`) can have shorter comments.
- `from __future__ import annotations` at the top of every module.
- No external dependencies beyond what is in `requirements.txt`.

## Protocol rule

**Do not change packet encoding or decoding** in `common/packet.py` or `common/metadata.py` without updating the wire format documentation in `docs/TECHNICAL_REPORT.md`. The binary layout is the contract between client and server; breaking it silently is the worst kind of bug in a networking project.

## Adding tests

There are no automated tests yet (time constraints). If you add them, put them under a `tests/` directory and use `pytest`. Do not import from `__pycache__`.

## What the directories mean

| Directory | What lives there |
|-----------|-----------------|
| `common/` | Shared protocol code — packet codec, constants, ACK helpers |
| `client/` | Sender CLI |
| `server/` | Receiver CLI |
| `simulator/` | UDP impairment proxy |
| `utils/` | Metrics model, CSV helpers |
| `experiments/` | Automated experiment harness |
| `analysis/` | Plot generator |
| `dashboard/` | Streamlit log viewer |
| `docs/` | Technical report and presentation notes |
| `test_files/` | Small sample files for manual testing |

## Things that are known limitations (not bugs)

- The simulator tracks only one client at a time ("last source wins"). Multi-client support would need a session table keyed by `(src_ip, src_port)`.
- SR window timers use a fixed timeout per packet rather than per-sequence RTT estimates.
- The server handles one transfer at a time sequentially; concurrent transfers from multiple clients are not supported.

These are documented in the README under Future Improvements and are out of scope for the course project.
