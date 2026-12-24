CI fails on a test function with more than eight variants, fixture and class parameters included,
unless its docstring gives the reason in a line `Variants: <reason>`
(`scripts/check_test_budget.py`, from Akkudoktor-EOS/EOS#1866). The functions above the limit today
are listed in `scripts/test_budget.json`. It replaces the `parametrize-variants` rule of
`tests/test_architecture.py`; its `stacked-parametrize` rule stays.
