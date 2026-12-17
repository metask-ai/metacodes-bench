# AutoFA upstream

- Upstream: https://github.com/NVIDIA/AutoFA
- Commit: `70980d4e42882adb6a7b264117b4305f4369a1cc`
- License: CC-BY-4.0 AND Apache-2.0 (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md`)

## Copied

`src/autofa`, `src/evalrdl_readers` and `src/evalrdl_schema` are copied unchanged
from the upstream commit, SPDX headers included. `evalrdl_schema` is copied too
because `evalrdl_readers` imports it at module level. `third_party/evalrdl/README.md`
is the upstream note on the bundled EvalRDL code.

Not copied: `autofa_library_server`, `evalrdl_export`, `evalrdl_trace` (the English
library pages and trace viewer), tests, docs, skills and examples.

## Local patches

1. `src/evalrdl_readers/readers/dialects/atif.py`: add the `ATIF-v1.8` decoder to
   `ATIF_CANDIDATES`, so Harbor trajectories written as ATIF-v1.8 are parsed.
2. `src/autofa/taxonomy/cli.py` (`_dataset_batches`): also read the dataset `lane`
   column. Without it every row's lane is `""`, while Harbor runs that only have an
   ATIF trajectory put their events in lane `trace`, so classification found no
   trace events and stopped at `needs_evidence`.

## Dependencies

`pyproject.toml` is upstream's minus `fastapi`, `uvicorn`, `jinja2` and
`python-multipart`: no copied module imports them.

Kept although only the wizard and settings use them, because copied modules import
them at module level:

- `prompt-toolkit`: `autofa/harness/commands.py`, `autofa/ui/*`
- `keyring`: `autofa/data/remote_library_credentials.py`

## Updating

Copy the three packages from the new upstream commit over `src/`, reapply the local
patches above, and update the commit here.
