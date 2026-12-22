% SPDX-License-Identifier: Apache-2.0
(develop-deterministic-math-page)=

# Deterministic math

The optimizers compare costs exactly. A plan therefore depends on the last bit of every value
on the way from the configuration, the predictions and the measurements to the plan: one changed
bit can make the search take another path and return another plan for the same input. The
golden tests of the optimizers check that the plans stay the same on Linux, Windows and macOS.

## Why the same code gives other bits

Compiled numeric code does not promise the same last bit on every machine:

- **Fused multiply-add.** A compiler may compute `a * b + c` with one rounding instead of two.
  The macOS arm64 wheels of NumPy and SciPy are built that way, the Linux x86-64 wheels are not.
  `numpy.interp` and `scipy.interpolate` give other last bits there.
- **The C math library.** `math.exp`, `math.log`, `math.pow`, `np.exp`, `np.log` and `**` with a
  non-integer exponent are not guaranteed to be correctly rounded. glibc picks an implementation
  per CPU, musl (the Home Assistant images) and macOS have their own.
- **BLAS and LAPACK.** The `@` operator, `np.dot`, `np.einsum`, `np.linalg.solve` and
  `scipy.linalg.expm` choose their kernels per CPU at run time (OpenBLAS `DYNAMIC_ARCH`,
  Accelerate). They sum in other orders and some fuse multiply-add.
- **Solvers.** HiGHS (`scipy.optimize.linprog`) returns other last bits for the same program.
  Round its solution to a grid before it reaches the plan, as `ohmrakel42heatplan.snap_heat`
  does.

## The modules

`aeoz.utils.deterministicmath` replaces these functions with arithmetic that gives the same
result on every CPU: every operation is an IEEE 754 addition, subtraction, multiplication,
division or scaling by a power of two, in a fixed order. It needs only NumPy.

| Function | Replaces |
|---|---|
| `interpolate` | `numpy.interp` |
| `LinearGridInterpolator` | `scipy.interpolate.RegularGridInterpolator` (2-D, linear) |
| `exponential` | `math.exp`, `np.exp` of a scalar |
| `matrix_exponential` | `scipy.linalg.expm` of a small matrix |
| `matrix_vector_product` | `a @ x` |
| `solve_linear_system` | `np.linalg.solve` of a small system |

`aeoz.utils.deterministicmathjit` holds the numba-compiled functions that numba kernels call,
e.g. `interpolate_at`, the scalar twin of `interpolate`. It is a module of its own because
importing numba costs about 57 MB of resident memory: code that only needs NumPy never loads it.
numba compiles without fast-math, so LLVM does not fuse a separate multiplication and addition.

`aeoz.utils.jit.njit` compiles a function with numba and caches it on disk.

## The rule

In new and changed code of the optimizers, their parameter preparation and the thermal models:

- Use the functions of `aeoz.utils.deterministicmath` or `aeoz.utils.deterministicmathjit`
  instead of `numpy.interp`, `scipy.interpolate`, `math.exp`/`np.exp`/`log`/`pow`, `@`,
  `np.dot`, `np.einsum`, `np.linalg` and `scipy.linalg`.
- In numba kernels, sum in an explicit loop in a fixed order.
- Round the solution of a solver to a grid before it reaches the plan.
- Elementwise NumPy additions, subtractions, multiplications, divisions and `np.sqrt` are
  correctly rounded and need no replacement.

Known exceptions:

- The self-consumption tables are evaluated with SciPy by default
  (`optimization.self_consumption_interpolator`); `numpy` selects `LinearGridInterpolator`.
- `aeoz.thermal.thermallearning.fit_room_model` uses `np.exp`, `np.log` and `@`; nothing calls
  it on the way to a plan.
- The predictions interpolate with `interpolate` too, but are not free of the C math library:
  the PV forecast computes the position of the sun with `np.sin`, `np.cos` and their inverses.

## Adding a function

1. Write it in `aeoz.utils.deterministicmath` with the operations above, in a fixed order, and
   say in its docstring what it replaces.
2. If numba kernels need it, add the twin to `aeoz.utils.deterministicmathjit` with the same
   operations in the same order.
3. Test it in `tests/test_deterministicmath.py`: against a reference of separately rounded
   scalar operations, against the function it replaces on a build that does not fuse, and the
   twin against the NumPy version bit for bit.
4. A change of the results of an optimizer is a declared behaviour change: regenerate its
   goldens in a change of its own
   ([ADR 0008](../adr/0008-optimizer-refactoring-preserves-results.md)).
