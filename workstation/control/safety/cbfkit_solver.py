"""CBFKit solver for manual WebRTC velocities, with a fixed compilation shape."""
import sys

import numpy as np
from runtime.config.runtime_config import ROOT


class KitSolver:
    def __init__(self):
        extra = ROOT / ".cache/cbfkit-site"
        if extra.is_dir() and str(extra) not in sys.path:
            sys.path.append(str(extra))
        from cbfkit.optimization.quadratic_program.qp_solver_pdipm import solve_qp_pdipm
        import jax
        jax.config.update("jax_enable_x64", True)
        self.solve = solve_qp_pdipm
        self.hessian = np.eye(3)
        # Compile on a worker before accepting any user input.
        self(np.ones(3), np.eye(3), np.zeros(3))

    def __call__(self, target, rows, limits):
        # Start at the nominal velocity and add the worst violated scan plane.
        # Repeated wall returns otherwise make the interior point system singular.
        # A subset optimum is valid only when it satisfies EVERY original row.
        matrix = np.zeros((24, 3))
        rhs = np.ones(24)
        count = 0
        result = target
        while True:
            residual = rows @ result - limits
            i = int(residual.argmax())
            if residual[i] <= 1e-9:
                return np.where(np.abs(result) < 1e-8, 0., result)
            if count == len(rhs):
                raise ArithmeticError("CBFKit working set exhausted")
            matrix[count], rhs[count] = rows[i], limits[i]
            count += 1
            x, status, _ = self.solve(self.hessian, -target, matrix, rhs, max_iter=40, tol=1e-9)
            if int(status) != 1:
                raise ArithmeticError("CBFKit did not converge")
            result = np.asarray(x)
