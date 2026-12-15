# ipkiss-test-evaluation

Script client-side para avaliacao de testes de candidatos do Ipkiss

## Local validator (Python 3)

Candidates can validate their implementation locally without deploying or exposing it publicly using `ipkiss_test.py` (standard library only, no external dependencies):

```bash
python3 ipkiss_test.py http://localhost:8080
```

Exit code is `0` when all 9 test cases pass and `1` if any case fails.

To run the validator's unit tests:

```bash
python3 -m unittest test_ipkiss_test.py
```
