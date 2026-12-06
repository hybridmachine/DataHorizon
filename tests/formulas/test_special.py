# SPDX-License-Identifier: GPL-3.0-only
"""Thorough numerical accuracy and edge-case tests for special.py and stats_helpers.py."""

import math
import unittest

from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas import special as sp
from datahorizon.formulas import stats_helpers as sh


def _numerical_derivative(fn, x, h=None):
    if h is None:
        h = max(1e-7, abs(x) * 1e-6)
    return (fn(x + h) - fn(x - h)) / (2.0 * h)


class TestGammaFunctions(unittest.TestCase):
    def test_gamma_exact_integers_and_half_integers(self):
        for n in range(1, 23):
            self.assertEqual(sp.gamma(float(n)), float(math.factorial(n - 1)))
        sqrt_pi = math.sqrt(math.pi)
        self.assertAlmostEqual(sp.gamma(0.5), sqrt_pi, places=14)
        self.assertAlmostEqual(sp.gamma(1.5), 0.5 * sqrt_pi, places=14)
        self.assertAlmostEqual(sp.gamma(2.5), 0.75 * sqrt_pi, places=14)
        self.assertAlmostEqual(sp.gamma(-0.5), -2.0 * sqrt_pi, places=13)
        self.assertAlmostEqual(sp.gamma(-1.5), (4.0 / 3.0) * sqrt_pi, places=13)
        self.assertAlmostEqual(sp.gamma(-2.5), (-8.0 / 15.0) * sqrt_pi, places=13)

    def test_gamma_matches_stdlib_and_reflection(self):
        for x in (0.01, 0.25, 0.75, 1.2, 3.7, 10.5, 50.25, 140.5, 170.5, -0.25, -3.7, -20.3):
            expected = math.gamma(x)
            actual = sp.gamma(x)
            self.assertTrue(
                math.isclose(actual, expected, rel_tol=1e-13, abs_tol=1e-15),
                f"gamma({x}): {actual!r} != {expected!r}",
            )
        # Euler reflection identity
        for x in (0.1, 0.3, 0.7, -1.3, -4.25):
            lhs = sp.gamma(x) * sp.gamma(1.0 - x)
            rhs = math.pi / math.sin(math.pi * x)
            self.assertTrue(math.isclose(lhs, rhs, rel_tol=1e-13))

    def test_lgamma_matches_stdlib(self):
        self.assertEqual(sp.lgamma(1.0), 0.0)
        self.assertEqual(sp.lgamma(2.0), 0.0)
        for x in (0.001, 0.2, 0.5, 1.5, 5.0, 9.9, 10.0, 10.1, 100.0, 1e6, -0.5, -3.25, -50.7):
            expected = math.lgamma(x)
            actual = sp.lgamma(x)
            self.assertTrue(
                math.isclose(actual, expected, rel_tol=1e-13, abs_tol=1e-14),
                f"lgamma({x}): {actual!r} != {expected!r}",
            )

    def test_gamma_and_lgamma_errors(self):
        for bad in (0.0, -1.0, -2.0, -100.0, math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                sp.gamma(bad)
            with self.assertRaises(ValueError):
                sp.lgamma(bad)
        for overflow_x in (172.0, 200.0, 1e6):
            with self.assertRaises(ValueError):
                sp.gamma(overflow_x)


class TestIncompleteGamma(unittest.TestCase):
    def test_closed_forms_and_complementarity(self):
        # a = 1: P(1, x) = 1 - exp(-x), Q(1, x) = exp(-x)
        for x in (0.0, 1e-10, 0.5, 2.0, 20.0):
            self.assertTrue(math.isclose(sp.reg_gamma_p(1.0, x), -math.expm1(-x), rel_tol=1e-14, abs_tol=1e-15))
            self.assertTrue(math.isclose(sp.reg_gamma_q(1.0, x), math.exp(-x), rel_tol=1e-14, abs_tol=1e-15))
        # a = 0.5: P(0.5, x) = erf(sqrt(x)), Q(0.5, x) = erfc(sqrt(x))
        for x in (0.01, 0.5, 2.0, 10.0, 25.0):
            self.assertTrue(math.isclose(sp.reg_gamma_p(0.5, x), math.erf(math.sqrt(x)), rel_tol=1e-13))
            self.assertTrue(math.isclose(sp.reg_gamma_q(0.5, x), math.erfc(math.sqrt(x)), rel_tol=1e-13))
        # a = 5: Q(5, x) = exp(-x) * sum_{k=0..4} x^k / k!
        for x in (0.5, 3.0, 5.0, 12.0, 30.0):
            exact_q = math.exp(-x) * sum((x**k) / math.factorial(k) for k in range(5))
            self.assertTrue(math.isclose(sp.reg_gamma_q(5.0, x), exact_q, rel_tol=1e-13))
            self.assertAlmostEqual(sp.reg_gamma_p(5.0, x) + sp.reg_gamma_q(5.0, x), 1.0, places=15)

    def test_large_a_temme_continuity(self):
        # Check continuity across the a = 10000 Temme switch and accuracy at a = 1e6
        p_below = sp.reg_gamma_p(9999.0, 9999.0)
        p_above = sp.reg_gamma_p(10001.0, 10001.0)
        # P(a, a) = 0.5 + (1/3 + 1/(540*a)) / sqrt(2 * pi * a) + O(a^-2.5)
        expected_9999 = 0.5 + (1.0 / 3.0 + 1.0 / (540.0 * 9999.0)) / math.sqrt(2.0 * math.pi * 9999.0)
        expected_10001 = 0.5 + (1.0 / 3.0 + 1.0 / (540.0 * 10001.0)) / math.sqrt(2.0 * math.pi * 10001.0)
        self.assertTrue(math.isclose(p_below, expected_9999, rel_tol=1e-12))
        self.assertTrue(math.isclose(p_above, expected_10001, rel_tol=1e-12))
        self.assertTrue(abs(p_below - p_above) < 1e-6)
        # Very large a = 1e6 without timeout or cancellation
        p_1m = sp.reg_gamma_p(1e6, 1e6)
        expected_1m = 0.5 + 1.0 / (3.0 * math.sqrt(2.0 * math.pi * 1e6))
        self.assertTrue(math.isclose(p_1m, expected_1m, rel_tol=1e-11))
        self.assertAlmostEqual(p_1m + sp.reg_gamma_q(1e6, 1e6), 1.0, places=15)

    def test_reg_gamma_p_inv_round_trip(self):
        self.assertEqual(sp.reg_gamma_p_inv(2.5, 0.0), 0.0)
        probs = (1e-12, 1e-8, 1e-4, 0.05, 0.5, 0.95, 1.0 - 1e-8, 1.0 - 1e-12)
        for a in (0.1, 0.5, 1.0, 2.5, 10.0, 100.0, 5000.0, 50000.0):
            for p in probs:
                x = sp.reg_gamma_p_inv(a, p)
                p_back = sp.reg_gamma_p(a, x)
                self.assertTrue(
                    math.isclose(p_back, p, rel_tol=1e-11, abs_tol=1e-14),
                    f"reg_gamma_p_inv(a={a}, p={p}): x={x}, p_back={p_back}",
                )

    def test_reg_gamma_domain_errors(self):
        with self.assertRaises(ValueError):
            sp.reg_gamma_p(0.0, 1.0)
        with self.assertRaises(ValueError):
            sp.reg_gamma_p(1.0, -1.0)
        with self.assertRaises(ValueError):
            sp.reg_gamma_p_inv(1.0, 1.0)
        with self.assertRaises(ValueError):
            sp.reg_gamma_p_inv(1.0, -0.1)


class TestIncompleteBeta(unittest.TestCase):
    def test_closed_forms_and_symmetry(self):
        self.assertEqual(sp.reg_beta_i(0.0, 2.0, 3.0), 0.0)
        self.assertEqual(sp.reg_beta_i(1.0, 2.0, 3.0), 1.0)
        for x in (0.01, 0.25, 0.5, 0.8, 0.99):
            # a = 1: 1 - (1 - x)^b
            self.assertTrue(math.isclose(sp.reg_beta_i(x, 1.0, 4.5), 1.0 - (1.0 - x) ** 4.5, rel_tol=1e-14))
            # b = 1: x^a
            self.assertTrue(math.isclose(sp.reg_beta_i(x, 3.5, 1.0), x**3.5, rel_tol=1e-14))
            # a = b = 0.5: arcsine
            self.assertTrue(
                math.isclose(sp.reg_beta_i(x, 0.5, 0.5), (2.0 / math.pi) * math.asin(math.sqrt(x)), rel_tol=1e-13)
            )
            # a = 2, b = 3: 6x^2 - 8x^3 + 3x^4
            poly = x * x * (6.0 - 8.0 * x + 3.0 * x * x)
            self.assertTrue(math.isclose(sp.reg_beta_i(x, 2.0, 3.0), poly, rel_tol=1e-13))
            # Symmetry I_x(a, b) + I_{1-x}(b, a) = 1
            self.assertAlmostEqual(sp.reg_beta_i(x, 2.5, 7.2) + sp.reg_beta_i(1.0 - x, 7.2, 2.5), 1.0, places=14)

    def test_reg_beta_i_inv_round_trip(self):
        self.assertEqual(sp.reg_beta_i_inv(0.0, 2.0, 3.0), 0.0)
        self.assertEqual(sp.reg_beta_i_inv(1.0, 2.0, 3.0), 1.0)
        probs = (1e-12, 1e-8, 0.01, 0.25, 0.5, 0.75, 0.99, 1.0 - 1e-8, 1.0 - 1e-12)
        shapes = ((0.2, 0.5), (0.5, 0.5), (1.0, 5.0), (5.0, 1.0), (0.5, 10.0), (2.5, 7.5), (50.0, 50.0), (500.0, 1000.0))
        for a, b in shapes:
            for p in probs:
                x = sp.reg_beta_i_inv(p, a, b)
                p_back = sp.reg_beta_i(x, a, b)
                # When b < 1 and 1 - x approaches float64 ULP of 1.0 (~1e-15),
                # dI/dx ~ (1 - x)^(b - 1) amplifies 1 ULP of x; verify x is within 1 ULP instead.
                if b < 1.0 and 1.0 - x < 1e-12:
                    y_exact = sp.reg_beta_i_inv(1.0 - p, b, a)
                    self.assertTrue(
                        abs(x - (1.0 - y_exact)) <= 2.5e-16,
                        f"reg_beta_i_inv(p={p}, a={a}, b={b}): x={x}, 1-y={1.0 - y_exact}",
                    )
                    continue
                self.assertTrue(
                    math.isclose(p_back, p, rel_tol=1e-11, abs_tol=1e-14),
                    f"reg_beta_i_inv(p={p}, a={a}, b={b}): x={x}, p_back={p_back}",
                )

    def test_reg_beta_domain_errors(self):
        with self.assertRaises(ValueError):
            sp.reg_beta_i(-0.01, 2.0, 3.0)
        with self.assertRaises(ValueError):
            sp.reg_beta_i(1.01, 2.0, 3.0)
        with self.assertRaises(ValueError):
            sp.reg_beta_i(0.5, 0.0, 3.0)
        with self.assertRaises(ValueError):
            sp.reg_beta_i_inv(-0.1, 2.0, 3.0)
        with self.assertRaises(ValueError):
            sp.reg_beta_i_inv(1.1, 2.0, 3.0)


class TestContinuousDistributions(unittest.TestCase):
    def test_normal_distribution(self):
        self.assertAlmostEqual(sp.norm_pdf(0.0), 1.0 / math.sqrt(2.0 * math.pi), places=15)
        self.assertEqual(sp.norm_cdf(0.0), 0.5)
        self.assertEqual(sp.norm_inv(0.5), 0.0)
        self.assertAlmostEqual(sp.norm_inv(0.975), 1.959963984540054, places=14)
        self.assertAlmostEqual(sp.norm_inv(0.995), 2.5758293035489004, places=14)
        for p in (1e-15, 1e-12, 1e-8, 0.001, 0.02424, 0.02426, 0.25, 0.5, 0.75, 0.999, 1.0 - 1e-8, 1.0 - 1e-12):
            z = sp.norm_inv(p)
            self.assertTrue(math.isclose(sp.norm_cdf(z), p, rel_tol=1e-13, abs_tol=1e-15))
            if p > 0.5:
                # 1.0 - p is exact in float64 for p >= 0.5 (Sterbenz's lemma)
                self.assertEqual(sp.norm_inv(1.0 - p), -z)
        for z in (-3.0, -1.0, 0.0, 1.5, 4.0):
            self.assertTrue(math.isclose(_numerical_derivative(sp.norm_cdf, z), sp.norm_pdf(z), rel_tol=1e-7))
        for bad in (0.0, 1.0, -0.5, 1.5, math.nan):
            with self.assertRaises(ValueError):
                sp.norm_inv(bad)

    def test_student_t_distribution(self):
        # df = 1 (Cauchy) exact closed form including extreme tails
        for t in (-1e6, -10.0, -1.0, 0.0, 1.0, 10.0, 1e6):
            expected = math.atan(-1.0 / t) / math.pi if t < -1.0 else (
                1.0 - math.atan(1.0 / t) / math.pi if t > 1.0 else 0.5 + math.atan(t) / math.pi
            )
            self.assertTrue(math.isclose(sp.t_cdf(t, 1.0), expected, rel_tol=1e-14))
        # df = 2 exact closed form
        for t in (-100.0, -2.0, 0.0, 2.0, 100.0):
            expected = 0.5 * (1.0 + t / math.sqrt(t * t + 2.0))
            self.assertTrue(math.isclose(sp.t_cdf(t, 2.0), expected, rel_tol=1e-12))
        # Large df approaches normal
        for t in (-4.0, -1.96, 0.0, 1.96, 4.0):
            self.assertTrue(math.isclose(sp.t_cdf(t, 1e10), sp.norm_cdf(t), rel_tol=1e-8))
            self.assertTrue(math.isclose(sp.t_pdf(t, 1e10), sp.norm_pdf(t), rel_tol=1e-8))
        # Round-trips including fractional df, large df, and extreme tails
        probs = (1e-12, 1e-8, 0.025, 0.25, 0.5, 0.75, 0.975, 1.0 - 1e-8, 1.0 - 1e-12)
        for df in (1.0, 1.5, 2.0, 3.7, 10.0, 100.0, 1e6, 1e9):
            for p in probs:
                t_val = sp.t_inv(p, df)
                p_back = sp.t_cdf(t_val, df)
                self.assertTrue(
                    math.isclose(p_back, p, rel_tol=1e-11, abs_tol=1e-14),
                    f"t_inv(p={p}, df={df}): t={t_val}, p_back={p_back}",
                )
        # Derivative check
        for df in (1.0, 2.5, 10.0, 500.0):
            for t in (-2.0, 0.0, 1.5):
                self.assertTrue(
                    math.isclose(_numerical_derivative(lambda v: sp.t_cdf(v, df), t), sp.t_pdf(t, df), rel_tol=1e-7)
                )

    def test_chisq_distribution(self):
        # Closed forms
        self.assertEqual(sp.chisq_pdf(0.0, 2.0), 0.5)
        self.assertEqual(sp.chisq_pdf(0.0, 3.0), 0.0)
        with self.assertRaises(ValueError):
            sp.chisq_pdf(0.0, 1.0)
        self.assertTrue(math.isclose(sp.chisq_cdf(3.0, 2.0), 1.0 - math.exp(-1.5), rel_tol=1e-14))
        self.assertTrue(math.isclose(sp.chisq_sf(3.0, 2.0), math.exp(-1.5), rel_tol=1e-14))
        # Round-trips for both left and right tails
        probs = (1e-12, 1e-8, 0.05, 0.5, 0.95, 1.0 - 1e-8, 1.0 - 1e-12)
        for df in (1.0, 2.0, 5.0, 30.0, 500.0, 50000.0):
            for p in probs:
                x = sp.chisq_inv(p, df)
                self.assertTrue(
                    math.isclose(sp.chisq_cdf(x, df), p, rel_tol=1e-11, abs_tol=1e-14),
                    f"chisq_inv(p={p}, df={df})",
                )
                x_rt = sp.chisq_inv_rt(p, df)
                self.assertTrue(
                    math.isclose(sp.chisq_sf(x_rt, df), p, rel_tol=1e-11, abs_tol=1e-14),
                    f"chisq_inv_rt(p={p}, df={df})",
                )
        # Derivative check
        for df in (1.0, 4.0, 25.0):
            x = df * 1.2
            self.assertTrue(
                math.isclose(_numerical_derivative(lambda v: sp.chisq_cdf(v, df), x), sp.chisq_pdf(x, df), rel_tol=1e-7)
            )

    def test_f_distribution(self):
        self.assertEqual(sp.f_pdf(0.0, 2.0, 5.0), 1.0)
        self.assertEqual(sp.f_pdf(0.0, 4.0, 5.0), 0.0)
        with self.assertRaises(ValueError):
            sp.f_pdf(0.0, 1.0, 5.0)
        # Closed form for d1 = 2: F_cdf(x, 2, d2) = 1 - (1 + 2x/d2)^(-d2/2)
        for x, d2 in ((0.5, 5.0), (3.0, 10.0), (12.0, 3.0)):
            expected = 1.0 - (1.0 + 2.0 * x / d2) ** (-0.5 * d2)
            self.assertTrue(math.isclose(sp.f_cdf(x, 2.0, d2), expected, rel_tol=1e-13))
        # Relation to Student's t: F(1, d2) = T(d2)^2
        for t, d2 in ((1.5, 7.0), (3.0, 12.0)):
            self.assertTrue(math.isclose(sp.f_sf(t * t, 1.0, d2), 2.0 * sp.t_cdf(-t, d2), rel_tol=1e-13))
        # Reciprocal symmetry
        self.assertTrue(math.isclose(sp.f_cdf(2.5, 5.0, 12.0), sp.f_sf(1.0 / 2.5, 12.0, 5.0), rel_tol=1e-14))
        self.assertTrue(math.isclose(sp.f_inv(0.05, 5.0, 12.0), 1.0 / sp.f_inv_rt(0.05, 12.0, 5.0), rel_tol=1e-12))
        # Round-trips
        probs = (1e-12, 1e-8, 0.05, 0.5, 0.95, 1.0 - 1e-8, 1.0 - 1e-12)
        for d1, d2 in ((1.0, 5.0), (2.0, 10.0), (5.0, 12.0), (50.0, 80.0), (500.0, 500.0)):
            for p in probs:
                x = sp.f_inv(p, d1, d2)
                self.assertTrue(
                    math.isclose(sp.f_cdf(x, d1, d2), p, rel_tol=1e-11, abs_tol=1e-14),
                    f"f_inv(p={p}, d1={d1}, d2={d2})",
                )
                x_rt = sp.f_inv_rt(p, d1, d2)
                self.assertTrue(
                    math.isclose(sp.f_sf(x_rt, d1, d2), p, rel_tol=1e-11, abs_tol=1e-14),
                    f"f_inv_rt(p={p}, d1={d1}, d2={d2})",
                )
        # Derivative check
        for d1, d2, x in ((3.0, 8.0, 1.7), (12.0, 20.0, 0.9)):
            self.assertTrue(
                math.isclose(_numerical_derivative(lambda v: sp.f_cdf(v, d1, d2), x), sp.f_pdf(x, d1, d2), rel_tol=1e-7)
            )

    def test_weibull_expon_lognorm(self):
        # Weibull with alpha=1 equals Exponential(1/beta)
        for x in (0.0, 1e-9, 0.5, 3.0, 10.0):
            self.assertTrue(math.isclose(sp.weibull_pdf(x, 1.0, 2.0), sp.expon_pdf(x, 0.5), rel_tol=1e-14))
            self.assertTrue(math.isclose(sp.weibull_cdf(x, 1.0, 2.0), sp.expon_cdf(x, 0.5), rel_tol=1e-14))
        self.assertEqual(sp.weibull_pdf(0.0, 2.0, 3.0), 0.0)
        with self.assertRaises(ValueError):
            sp.weibull_pdf(0.0, 0.5, 3.0)
        # Derivative checks
        self.assertTrue(
            math.isclose(_numerical_derivative(lambda v: sp.weibull_cdf(v, 2.5, 4.0), 3.0), sp.weibull_pdf(3.0, 2.5, 4.0), rel_tol=1e-7)
        )
        self.assertTrue(
            math.isclose(_numerical_derivative(lambda v: sp.expon_cdf(v, 1.7), 2.0), sp.expon_pdf(2.0, 1.7), rel_tol=1e-7)
        )
        # Lognormal round-trip + derivative
        for mu, sigma in ((0.0, 1.0), (3.5, 1.2)):
            for p in (1e-12, 0.01, 0.5, 0.99, 1.0 - 1e-12):
                x = sp.lognorm_inv(p, mu, sigma)
                self.assertTrue(math.isclose(sp.lognorm_cdf(x, mu, sigma), p, rel_tol=1e-12, abs_tol=1e-15))
            self.assertTrue(
                math.isclose(_numerical_derivative(lambda v: sp.lognorm_cdf(v, mu, sigma), 4.0), sp.lognorm_pdf(4.0, mu, sigma), rel_tol=1e-7)
            )


class TestDiscreteDistributions(unittest.TestCase):
    def test_binomial_small_and_large_n(self):
        # Exact small distribution sum = 1 and CDF consistency
        n, p = 15, 0.35
        pmfs = [sp.binom_pmf(k, n, p) for k in range(n + 1)]
        self.assertAlmostEqual(sum(pmfs), 1.0, places=14)
        running = 0.0
        for k, pmf in enumerate(pmfs):
            running += pmf
            self.assertTrue(math.isclose(sp.binom_cdf(k, n, p), running, rel_tol=1e-13))
        # Boundary probabilities
        self.assertEqual(sp.binom_pmf(0, 10, 0.0), 1.0)
        self.assertEqual(sp.binom_pmf(1, 10, 0.0), 0.0)
        self.assertEqual(sp.binom_pmf(10, 10, 1.0), 1.0)
        self.assertEqual(sp.binom_cdf(5, 10, 1.0), 0.0)
        # binom_inv exact quantile invariant across small and huge n
        for n_val, p_val in ((6, 0.5), (20, 0.2), (1000, 0.3), (1_000_000, 0.5)):
            for alpha in (1e-6, 0.05, 0.5, 0.75, 0.999999):
                k = sp.binom_inv(n_val, p_val, alpha)
                self.assertGreaterEqual(sp.binom_cdf(k, n_val, p_val), alpha)
                if k > 0:
                    self.assertLess(sp.binom_cdf(k - 1, n_val, p_val), alpha)
        # Huge n = 1_000_000 no overflow: Bin(2m, 0.5) at m ~ 1 / sqrt(pi * m)
        pmf_1m = sp.binom_pmf(500_000, 1_000_000, 0.5)
        stirling_approx = 1.0 / math.sqrt(500_000.0 * math.pi)
        self.assertTrue(math.isclose(pmf_1m, stirling_approx, rel_tol=1e-6))

    def test_poisson_small_and_large(self):
        lam = 4.5
        running = 0.0
        for k in range(25):
            pmf = sp.poisson_pmf(k, lam)
            exact = math.exp(-lam) * (lam**k) / math.factorial(k)
            self.assertTrue(math.isclose(pmf, exact, rel_tol=1e-13))
            running += pmf
            self.assertTrue(math.isclose(sp.poisson_cdf(k, lam), running, rel_tol=1e-13))
        self.assertEqual(sp.poisson_pmf(0, 0.0), 1.0)
        self.assertEqual(sp.poisson_pmf(1, 0.0), 0.0)
        self.assertEqual(sp.poisson_cdf(0, 0.0), 1.0)
        # Large lambda = 100_000 without overflow
        pmf_large = sp.poisson_pmf(100_000, 100_000.0)
        self.assertTrue(math.isclose(pmf_large, 1.0 / math.sqrt(2.0 * math.pi * 100_000.0), rel_tol=1e-5))
        cdf_large = sp.poisson_cdf(100_000, 100_000.0)
        self.assertTrue(0.5 < cdf_large < 0.502)

    def test_hypergeom_small_and_large(self):
        # Excel HYPGEOM.DIST(1, 4, 8, 20, FALSE) = C(8,1)*C(12,3)/C(20,4) = 1760/4845
        self.assertTrue(math.isclose(sp.hypergeom_pmf(1, 4, 8, 20), 1760.0 / 4845.0, rel_tol=1e-14))
        # Sum of PMFs = 1 and CDF matches cumulative sum on both sides of mean
        n, M, N = 12, 18, 40
        pmfs = [sp.hypergeom_pmf(k, n, M, N) for k in range(n + 1)]
        self.assertAlmostEqual(sum(pmfs), 1.0, places=13)
        running = 0.0
        for k, pmf in enumerate(pmfs):
            running += pmf
            self.assertTrue(math.isclose(sp.hypergeom_cdf(k, n, M, N), running, rel_tol=1e-13))
        # Large population without overflow
        pmf_big = sp.hypergeom_pmf(500, 1000, 50_000, 100_000)
        self.assertTrue(0.025 < pmf_big < 0.026)
        cdf_big = sp.hypergeom_cdf(500, 1000, 50_000, 100_000)
        self.assertTrue(math.isclose(cdf_big, 0.5 + 0.5 * pmf_big, rel_tol=1e-12))

    def test_negbinom_small_and_large(self):
        # Excel NEGBINOM.DIST(10, 5, 0.25, FALSE) = C(14, 4) * 0.25^5 * 0.75^10
        expected = math.comb(14, 4) * (0.25**5) * (0.75**10)
        self.assertTrue(math.isclose(sp.negbinom_pmf(10, 5, 0.25), expected, rel_tol=1e-14))
        running = 0.0
        for k in range(30):
            running += sp.negbinom_pmf(k, 5, 0.25)
            self.assertTrue(math.isclose(sp.negbinom_cdf(k, 5, 0.25), running, rel_tol=1e-13))
        # Large k and r without overflow
        pmf_big = sp.negbinom_pmf(50_000, 50_000, 0.5)
        self.assertTrue(math.isfinite(pmf_big) and pmf_big > 0.0)
        cdf_big = sp.negbinom_cdf(50_000, 50_000, 0.5)
        self.assertTrue(0.5 < cdf_big < 0.505)


class TestCheckCallbacks(unittest.TestCase):
    def test_check_callback_propagates_limit(self):
        calls = 0

        def trip():
            nonlocal calls
            calls += 1
            if calls >= 2:
                raise FormulaError("#LIMIT!", "Budget exceeded")

        with self.assertRaises(FormulaError) as ctx:
            sp.reg_gamma_p_inv(5.0, 0.9, check=trip)
        self.assertEqual(ctx.exception.code, "#LIMIT!")

        calls = 0
        with self.assertRaises(FormulaError) as ctx:
            sp.reg_beta_i_inv(0.25, 3.0, 7.0, check=trip)
        self.assertEqual(ctx.exception.code, "#LIMIT!")

        calls = 0
        with self.assertRaises(FormulaError) as ctx:
            sp.binom_inv(100_000, 0.001, 0.999999, check=trip)
        self.assertEqual(ctx.exception.code, "#LIMIT!")


class TestStatsHelpers(unittest.TestCase):
    def test_mean_var_stdev(self):
        m, v, s = sh.mean_var_stdev([2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0], sample=False)
        self.assertEqual(m, 5.0)
        self.assertAlmostEqual(v, 4.0, places=14)
        self.assertAlmostEqual(s, 2.0, places=14)

        m_s, v_s, s_s = sh.mean_var_stdev([2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0], sample=True)
        self.assertEqual(m_s, 5.0)
        self.assertAlmostEqual(v_s, 32.0 / 7.0, places=14)
        self.assertAlmostEqual(s_s, math.sqrt(32.0 / 7.0), places=14)

        # Numerical stability against catastrophic cancellation
        shifted = [1e9 + 1.0, 1e9 + 2.0, 1e9 + 3.0]
        ms, vs, ss = sh.mean_var_stdev(shifted, sample=True)
        self.assertAlmostEqual(ms, 1e9 + 2.0, places=6)
        self.assertAlmostEqual(vs, 1.0, places=14)
        self.assertAlmostEqual(ss, 1.0, places=14)

        with self.assertRaises(FormulaError) as ctx:
            sh.mean_var_stdev([], sample=False)
        self.assertEqual(ctx.exception.code, "#DIV/0!")
        with self.assertRaises(FormulaError) as ctx:
            sh.mean_var_stdev([5.0], sample=True)
        self.assertEqual(ctx.exception.code, "#DIV/0!")

    def test_percentile(self):
        vals = [1.0, 2.0, 3.0, 4.0]
        self.assertEqual(sh.percentile(vals, 0.0, inclusive=True), 1.0)
        self.assertEqual(sh.percentile(vals, 1.0, inclusive=True), 4.0)
        self.assertAlmostEqual(sh.percentile(vals, 0.3, inclusive=True), 1.9, places=14)
        self.assertAlmostEqual(sh.percentile(vals, 0.25, inclusive=True), 1.75, places=14)
        # Exclusive
        self.assertAlmostEqual(sh.percentile(vals, 0.25, inclusive=False), 1.25, places=14)
        self.assertAlmostEqual(sh.percentile(vals, 0.5, inclusive=False), 2.5, places=14)
        self.assertEqual(sh.percentile([10.0], 0.5, inclusive=False), 10.0)
        for bad_k in (0.0, 1.0, 0.19, 0.81):
            with self.assertRaises(FormulaError) as ctx:
                sh.percentile(vals, bad_k, inclusive=False)
            self.assertEqual(ctx.exception.code, "#NUM!")

    def test_percentrank(self):
        vals = [1.0, 2.0, 2.0, 4.0]
        self.assertEqual(sh.percentrank(vals, 1.0, 3, inclusive=True), 0.0)
        self.assertEqual(sh.percentrank(vals, 4.0, 3, inclusive=True), 1.0)
        # Truncation toward zero: 1/3 -> 0.333, 2.5/3 -> 0.833
        self.assertEqual(sh.percentrank(vals, 2.0, 3, inclusive=True), 0.333)
        self.assertEqual(sh.percentrank(vals, 3.0, 3, inclusive=True), 0.833)
        self.assertEqual(sh.percentrank(vals, 3.0, 4, inclusive=True), 0.8333)
        # Exclusive
        self.assertEqual(sh.percentrank([1.0, 2.0, 3.0, 4.0], 1.0, 3, inclusive=False), 0.2)
        self.assertEqual(sh.percentrank([1.0, 2.0, 3.0, 4.0], 4.0, 3, inclusive=False), 0.8)
        self.assertEqual(sh.percentrank([5.0], 5.0, 3, inclusive=True), 1.0)
        self.assertEqual(sh.percentrank([5.0], 5.0, 3, inclusive=False), 0.5)
        # Decimal boundary: 29/100 should truncate to 0.29, not 0.289
        hundred = [float(i) for i in range(101)]
        self.assertEqual(sh.percentrank(hundred, 29.0, 3, inclusive=True), 0.29)
        # Out of range -> #N/A, bad significance -> #NUM!
        with self.assertRaises(FormulaError) as ctx:
            sh.percentrank(vals, 5.0, 3, inclusive=True)
        self.assertEqual(ctx.exception.code, "#N/A")
        with self.assertRaises(FormulaError) as ctx:
            sh.percentrank(vals, 2.0, 0, inclusive=True)
        self.assertEqual(ctx.exception.code, "#NUM!")

    def test_rank_value_and_mode_single(self):
        vals = [7.0, 3.5, 3.5, 1.0, 2.0]
        self.assertEqual(sh.rank_value(7.0, vals), 1.0)
        self.assertEqual(sh.rank_value(3.5, vals), 2.0)
        self.assertEqual(sh.rank_value(3.5, vals, avg_ties=True), 2.5)
        self.assertEqual(sh.rank_value(3.5, vals, ascending=True), 3.0)
        self.assertEqual(sh.rank_value(3.5, vals, ascending=True, avg_ties=True), 3.5)
        self.assertEqual(sh.rank(3.5, vals, avg_ties=True), 2.5)
        with self.assertRaises(FormulaError) as ctx:
            sh.rank_value(99.0, vals)
        self.assertEqual(ctx.exception.code, "#N/A")

        # Mode: tie broken by first occurrence
        self.assertEqual(sh.mode_single([5.0, 2.0, 5.0, 2.0, 9.0]), 5.0)
        self.assertEqual(sh.mode_single([2.0, 5.0, 5.0, 2.0, 9.0]), 2.0)
        with self.assertRaises(FormulaError) as ctx:
            sh.mode_single([1.0, 2.0, 3.0])
        self.assertEqual(ctx.exception.code, "#N/A")

    def test_covariance_pearson_and_linear_regression(self):
        xs = [3.0, 2.0, 4.0, 5.0, 6.0]
        ys = [9.0, 7.0, 12.0, 15.0, 17.0]
        self.assertAlmostEqual(sh.covariance(xs, ys, sample=False), 5.2, places=14)
        self.assertAlmostEqual(sh.covariance(xs, ys, sample=True), 6.5, places=14)
        # Excel CORREL({3,2,4,5,6}, {9,7,12,15,17}) = 0.9970544855015815
        self.assertAlmostEqual(sh.pearson_r(xs, ys), 0.9970544855015815, places=14)
        # Linear regression exact collinear line y = 2x + 3
        slope, intercept, steyx = sh.linear_regression([5.0, 7.0, 9.0, 11.0], [1.0, 2.0, 3.0, 4.0])
        self.assertAlmostEqual(slope, 2.0, places=14)
        self.assertAlmostEqual(intercept, 3.0, places=14)
        self.assertEqual(steyx, 0.0)
        # Excel SLOPE/INTERCEPT/STEYX on Microsoft docs example
        ys_doc = [2.0, 3.0, 9.0, 1.0, 8.0, 7.0, 5.0]
        xs_doc = [6.0, 5.0, 11.0, 7.0, 5.0, 4.0, 4.0]
        s_doc, i_doc, e_doc = sh.linear_regression(ys_doc, xs_doc)
        self.assertAlmostEqual(s_doc, 0.3055555555555556, places=14)
        self.assertAlmostEqual(i_doc, 3.1666666666666665, places=14)
        self.assertAlmostEqual(e_doc, 3.305718950210041, places=12)
        # n == 2 gives valid slope/intercept and NaN steyx
        s2, i2, e2 = sh.linear_regression([1.0, 3.0], [0.0, 1.0])
        self.assertAlmostEqual(s2, 2.0, places=14)
        self.assertAlmostEqual(i2, 1.0, places=14)
        self.assertTrue(math.isnan(e2))

        with self.assertRaises(FormulaError) as ctx:
            sh.pearson_r([1.0, 1.0, 1.0], [1.0, 2.0, 3.0])
        self.assertEqual(ctx.exception.code, "#DIV/0!")
        with self.assertRaises(FormulaError) as ctx:
            sh.covariance([1.0, 2.0], [1.0], sample=False)
        self.assertEqual(ctx.exception.code, "#N/A")

    def test_hypothesis_tests(self):
        # T.TEST Microsoft docs example (verified against exact closed-form t integrals)
        a1 = [3.0, 4.0, 5.0, 8.0, 9.0, 1.0, 2.0, 4.0, 5.0]
        a2 = [6.0, 19.0, 3.0, 2.0, 14.0, 4.0, 5.0, 17.0, 1.0]
        p_paired = sh.ttest_pvalue(a1, a2, tails=2, kind=1)
        self.assertAlmostEqual(p_paired, 0.19601578492528193, places=14)
        self.assertAlmostEqual(sh.ttest_pvalue(a1, a2, tails=1, kind=1), 0.5 * p_paired, places=14)
        p_homo = sh.ttest_pvalue(a1, a2, tails=2, kind=2)
        self.assertAlmostEqual(p_homo, 0.19199588676039647, places=14)
        p_welch = sh.ttest_pvalue(a1, a2, tails=2, kind=3)
        self.assertAlmostEqual(p_welch, 0.2022939233686748, places=14)

        with self.assertRaises(FormulaError) as ctx:
            sh.ttest_pvalue(a1, a2, tails=3, kind=1)
        self.assertEqual(ctx.exception.code, "#NUM!")
        with self.assertRaises(FormulaError) as ctx:
            sh.ttest_pvalue([1.0, 2.0], [1.0], tails=2, kind=1)
        self.assertEqual(ctx.exception.code, "#N/A")

        # F.TEST Microsoft docs example
        f1 = [6.0, 7.0, 9.0, 15.0, 21.0]
        f2 = [20.0, 28.0, 31.0, 38.0, 40.0]
        p_f = sh.ftest_pvalue(f1, f2)
        self.assertAlmostEqual(p_f, 0.648317846786175, places=12)
        # Symmetry in argument order
        self.assertAlmostEqual(sh.ftest_pvalue(f2, f1), p_f, places=14)

        # CHISQ.TEST Microsoft docs 3x2 contingency table example
        actual = [[58.0, 35.0], [11.0, 25.0], [10.0, 23.0]]
        expected = [[45.35, 47.65], [17.56, 18.44], [16.09, 16.91]]
        p_chi = sh.chisq_test_pvalue(actual, expected)
        self.assertAlmostEqual(p_chi, 0.0003081920170257996, places=12)
        # 1D row / column df rule: df = max(r, c) - 1
        p_1d = sh.chisq_test_pvalue([[10.0, 20.0, 30.0]], [[20.0, 20.0, 20.0]])
        self.assertAlmostEqual(p_1d, sp.chisq_sf(10.0, 2.0), places=14)
        with self.assertRaises(FormulaError) as ctx:
            sh.chisq_test_pvalue([[5.0]], [[5.0]])
        self.assertEqual(ctx.exception.code, "#N/A")
        with self.assertRaises(FormulaError) as ctx:
            sh.chisq_test_pvalue([[5.0, 5.0]], [[0.0, 5.0]])
        self.assertEqual(ctx.exception.code, "#DIV/0!")

        # Z.TEST Microsoft docs example
        zvals = [3.0, 6.0, 7.0, 8.0, 6.0, 5.0, 4.0, 2.0, 1.0, 9.0]
        self.assertAlmostEqual(sh.ztest_pvalue(zvals, 4.0), 0.09057419685136381, places=13)
        self.assertAlmostEqual(sh.ztest_pvalue(zvals, 6.0), 0.8630433891295299, places=13)
        self.assertAlmostEqual(sh.ztest_pvalue(zvals, 4.0, sigma=2.5), sp.norm_cdf(-(1.1 / (2.5 / math.sqrt(10.0)))), places=14)
        with self.assertRaises(FormulaError) as ctx:
            sh.ztest_pvalue([], 4.0)
        self.assertEqual(ctx.exception.code, "#N/A")
        with self.assertRaises(FormulaError) as ctx:
            sh.ztest_pvalue(zvals, 4.0, sigma=0.0)
        self.assertEqual(ctx.exception.code, "#DIV/0!")
        with self.assertRaises(FormulaError) as ctx:
            sh.ztest_pvalue(zvals, 4.0, sigma=-1.0)
        self.assertEqual(ctx.exception.code, "#NUM!")


if __name__ == "__main__":
    unittest.main()
