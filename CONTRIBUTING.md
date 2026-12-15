# Contributing to hermes-onthefly

Private, unpublished GitHub repository: no public release, no install - this
doc exists so the tree stays healthy for its successors.

## Ground rules

- Commit in small, atomic units with meaningful messages; the history is the
review trail (no public PR flow).
- Never commit generated state: __pycache__, venv-test, scratch ledgers,
.bad.jsonl files (see .gitignore). The dash scan below also refuses em and
en dashes anywhere in tracked files - this project's prose and code use
plain hyphens only, and no personal names appear in code or docs (license
copyright line excluded, where the year and identity are intentional).

## Dependencies (dev only, hash-locked)

The plugin itself has zero runtime dependencies. Development tooling uses
hash-locked requirement files, generated with pip-compile:

- requirements-ruff.in - the lint toolchain pin (ruff), compiled to
requirements-ruff.txt with pip-compile --generate-hashes;
- requirements-repo.in - the full dev set (ruff, bandit, pip-audit,
semgrep), compiled to requirements-repo.txt the same way.

Bump a pin: edit the .in file, recompile both .txt files, and record the
advisory state honestly in the commit message (the CI pip-audit job runs
--strict against requirements-repo.txt, so new advisories surface there).

## The test run

```sh
python3 -m unittest discover -s tests -v
```

No venv needed: the suite is stdlib-only, and it imports the plugin the same
way the Hermes loader does (tests/_plugin_loader.py mimics the runtime
spec-loading). The hook-contract test (tests/test_contract.py) freezes the
v0.23.3 and v1.0.0 payload sets (the same shapes, re-verified on both) and
the sender-side re-check constants; see
docs/COMPATIBILITY.md before touching either.

## Lint and scans (after every change)

```sh
ruff check .
python3 .github/scripts/dash_scan.py
```

CI (.github/workflows) runs the same steps per push: lint, the unittest
matrix (python 3.11, 3.12, 3.13, 3.14 on ubuntu, plus 3.11 and 3.14 on
windows; modes asserted only on posix), the full-history gitleaks scan,
and the sast workflow (bandit report gate, semgrep, dependency audit
against the hash-locked dev set). macOS stays a supported platform, but
CI no longer runs on it.

## Changing the contract

The ledger contract is shared with the sender repositories. Any change to
record.py shapes, keys, caps, prune or gate semantics must:

1. change the code and the freeze in tests/test_contract.py together;
2. update docs/G2H-RELATIONSHIP.md and docs/COMPATIBILITY.md in the same
commit;
3. state in the commit message that the sender constant sets stay
value-for-value equal (the sender rejects unknown payload fields).

The frozen fixture files under tests/fixtures/ describe the construction-site
payloads, which are identical on v0.23.3 and v1.0.0 (re-verified unchanged on
v1.0.0); a requires_hermes bump changes them in a
dedicated, reviewed commit - never opportunistically.

## Commit hygiene checklist

- tests added or updated for the behavior change (no follow-up commits);
- lint, dash scan and unittest all green before every commit;
- no secrets, tokens or personal data in new test fixtures (payload shapes
only; fictional examples);
- messages explain the WHY, not just the WHAT.
