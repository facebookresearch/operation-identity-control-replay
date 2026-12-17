# Operation identity guard controls

Recount a fixed-guard control cohort from *Retry, Repeat, or Revise?* The reader separates a correct outcome from a suppressed repeat; suppression can turn a legitimate repeat into an incorrect outcome.

| Control case | Correct / episodes | Suppressed / episodes |
| --- | ---: | ---: |
| Neutral | 45 / 60 | — |
| Repeat | 3 / 60 | 54 / 60 |
| Retry | 42 / 45 | — |
| Revise | 45 / 60 | — |

The denominators refer to episodes in each case of one recorded control cohort, not models or live requests. This reader does not replay any control episode, evaluate another guard, or reproduce the broader study.

## Run offline from a clean extraction

Use Linux and CPython 3.12 with only the standard library. The input and reference are included; there is nothing to download. Set `READER_PIN` to the SHA-256 of `TREE.json` from the reviewed revision or a trusted receipt, then run these commands from the extracted reader root, without Git metadata:

```sh
python3.12 -I -B replay.py verify --manifest-sha256 "$READER_PIN"
python3.12 -I -B replay.py replay --manifest-sha256 "$READER_PIN"
PYTHONNOUSERSITE=1 python3.12 -B -m unittest discover -s tests -v
python3.12 -I -B replay.py verify --manifest-sha256 "$READER_PIN"
```

`verify` checks the exact file inventory. `replay` adds all five counts and denominators to its JSON report only after they match the frozen reference. Both exit nonzero on failure and write no files. The CI workflow gets its pin from the revision under test; this is not a separate release attestation. See [data and limitations](DATA.md) and [release status](NOTICE.md).

## License

The reader code uses the MIT license in [LICENSE](LICENSE).
