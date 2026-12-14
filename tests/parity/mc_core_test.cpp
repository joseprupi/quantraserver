// Shared Monte Carlo core (src/mc: basket_model, time_grid, path_engine):
// collapse tests against closed forms, with tolerances stated as multiples
// of the standard error the engine reports (a test fails when that standard
// error is zero or not finite), plus determinism, variance reduction, the
// convergence diagnostic, sample paths, the time grid and the 400 contract.
//
//  a. one asset, constant vol, ONE step to T = 1: European call and
//     cash-or-nothing digital vs AnalyticEuropeanEngine within 3 SE (the
//     step is exact for a strike-independent vol);
//  b. term vol (BlackVarianceCurve), one step to a T between the curve's
//     nodes: call vs Black at the integrated (interpolated-variance) vol;
//  c. two assets, rho in {-0.5, 0, 0.7}: P(S1 > K1 and S2 > K2) vs the
//     bivariate normal (BivariateCumulativeNormalDistributionWe04DP);
//  d. strike x expiry surface with a skew: 252 steps/year (Dupire local vol,
//     log-Euler) reproduces Black at the surface's own implied vol within
//     3 SE + a stated discretisation allowance, and ONE step is visibly
//     wrong (> 3 SE): a surface needs steps_per_year. exactStepCapable is
//     false for the surface, true for constant/term vol;
//  e. quanto: a foreign asset through buildQuantoDividendCurve has
//     E[S_T] = S exp((r_local - q - rho sigma_S sigma_FX) T) within 3 SE;
//  f. same seed -> identical means, different Mersenne-Twister seed ->
//     different means (Sobol: same stream for every seed, by design);
//     antithetic SE <= plain SE; Sobol error vs analytic < pseudo-random
//     error; running means at 1/4, 1/2, 3/4 present and within 4 SE of the
//     final mean (scaled for the sample count);
//  g. samplePaths = 3 returns three [asset][grid point] paths;
//  h. time grid: mandatory-only, refined (spacing <= 1 / stepsPerYear even
//     where QuantLib's rounding would not), indexOf, and the 400 rows;
//  i. exact-step table vs QuantLib's MultiPathGenerator on the market of the
//     four-index quanto autocall example (SOFR OIS discount curve, quanto
//     dividend curves, constant vols, 10 observation dates): every level of
//     every sample path and every accumulator mean are bit-identical, for
//     Sobol + bridge, Sobol and Mersenne Twister, with and without antithetic.
#include "basket_model.h"
#include "error.h"
#include "path_engine.h"
#include "quanto_builder.h"
#include "request_budget.h"
#include "smile_slice_vol_surface.h"
#include "time_grid.h"

#include <ql/exercise.hpp>
#include <ql/indexes/ibor/sofr.hpp>
#include <ql/instruments/payoffs.hpp>
#include <ql/instruments/vanillaoption.hpp>
#include <ql/math/distributions/bivariatenormaldistribution.hpp>
#include <ql/math/interpolations/bilinearinterpolation.hpp>
#include <ql/math/matrix.hpp>
#include <ql/pricingengines/blackformula.hpp>
#include <ql/pricingengines/vanilla/analyticeuropeanengine.hpp>
#include <ql/processes/blackscholesprocess.hpp>
#include <ql/quotes/simplequote.hpp>
#include <ql/settings.hpp>
#include <ql/termstructures/volatility/equityfx/blackconstantvol.hpp>
#include <ql/termstructures/volatility/equityfx/blackvariancecurve.hpp>
#include <ql/termstructures/volatility/equityfx/blackvariancesurface.hpp>
#include <ql/termstructures/volatility/equityfx/localvolsurface.hpp>
#include <ql/termstructures/yield/flatforward.hpp>
#include <ql/termstructures/yield/oisratehelper.hpp>
#include <ql/termstructures/yield/piecewiseyieldcurve.hpp>
#include <ql/termstructures/yield/zerocurve.hpp>
#include <ql/time/calendars/japan.hpp>
#include <ql/time/calendars/nullcalendar.hpp>
#include <ql/time/calendars/switzerland.hpp>
#include <ql/time/calendars/target.hpp>
#include <ql/time/calendars/unitedstates.hpp>
#include <ql/time/daycounters/actual365fixed.hpp>

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <functional>
#include <iostream>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace quantra { namespace testing {

namespace {

using QuantLib::Date;
using QuantLib::Handle;
using QuantLib::Real;
using QuantLib::Size;

struct McMarket {
    Date valuation{15, QuantLib::October, 2026};
    QuantLib::DayCounter dc = QuantLib::Actual365Fixed();
    QuantLib::Calendar cal = QuantLib::NullCalendar();

    Handle<QuantLib::Quote> spot(Real s) const {
        return Handle<QuantLib::Quote>(std::make_shared<QuantLib::SimpleQuote>(s));
    }
    Handle<QuantLib::YieldTermStructure> flat(QuantLib::Rate r) const {
        return Handle<QuantLib::YieldTermStructure>(
            std::make_shared<QuantLib::FlatForward>(valuation, r, dc));
    }
    Handle<QuantLib::BlackVolTermStructure> constVol(QuantLib::Volatility v) const {
        return Handle<QuantLib::BlackVolTermStructure>(
            std::make_shared<QuantLib::BlackConstantVol>(valuation, cal, v, dc));
    }
    Date plusDays(int days) const { return valuation + days; }
};

mc::PathEngineConfig config(
    Size paths,
    mc::PathEngineConfig::Sequence sequence,
    bool antithetic,
    bool brownianBridge,
    unsigned long seed = 42) {
    mc::PathEngineConfig cfg;
    cfg.paths = paths;
    cfg.seed = seed;
    cfg.sequence = sequence;
    cfg.antithetic = antithetic;
    cfg.brownianBridge = brownianBridge;
    return cfg;
}

const Size kPaths = 1 << 14;
const auto kSobol = mc::PathEngineConfig::Sequence::Sobol;
const auto kPseudo = mc::PathEngineConfig::Sequence::PseudoRandom;

QuantLib::Matrix identity(Size n) {
    QuantLib::Matrix m(n, n, 0.0);
    for (Size i = 0; i < n; ++i) {
        m[i][i] = 1.0;
    }
    return m;
}

QuantLib::Matrix correlation2(Real rho) {
    QuantLib::Matrix m = identity(2);
    m[0][1] = m[1][0] = rho;
    return m;
}

// The standard error must be a usable number; the gap is then measured in
// multiples of it (plus an explicit absolute allowance where stated).
void expectWithinSE(
    const std::string& what,
    Real mean,
    Real se,
    Real reference,
    Real multiple,
    Real allowance = 0.0) {
    ASSERT_TRUE(std::isfinite(se)) << what << ": standard error is not finite";
    ASSERT_GT(se, 0.0) << what << ": standard error is zero";
    const Real gap = std::fabs(mean - reference);
    std::cout << "[ mc ] " << what << ": mean=" << mean << " reference=" << reference
              << " se=" << se << " gap/se=" << gap / se << std::endl;
    EXPECT_LE(gap, multiple * se + allowance)
        << what << ": mean " << mean << " vs reference " << reference << " gap " << gap << " = "
        << gap / se << " SE (limit " << multiple << " SE + " << allowance << ")";
}

Real analyticEuropean(
    const McMarket& m,
    const std::shared_ptr<QuantLib::StrikedTypePayoff>& payoff,
    const Date& expiry,
    const Handle<QuantLib::Quote>& spot,
    const Handle<QuantLib::YieldTermStructure>& dividend,
    const Handle<QuantLib::YieldTermStructure>& riskFree,
    const Handle<QuantLib::BlackVolTermStructure>& vol) {
    QuantLib::Settings::instance().evaluationDate() = m.valuation;
    auto process =
        std::make_shared<QuantLib::BlackScholesMertonProcess>(spot, dividend, riskFree, vol);
    QuantLib::VanillaOption option(payoff, std::make_shared<QuantLib::EuropeanExercise>(expiry));
    option.setPricingEngine(std::make_shared<QuantLib::AnalyticEuropeanEngine>(process));
    return option.NPV();
}

template <class Fn> void expectInvalidArgument(Fn&& fn, const std::vector<std::string>& needles) {
    try {
        fn();
        FAIL() << "expected QuantraInvalidArgument";
    } catch (const QuantraInvalidArgument& e) {
        const std::string msg = e.what();
        for (const auto& n : needles) {
            EXPECT_NE(msg.find(n), std::string::npos)
                << "message '" << msg << "' lacks '" << n << "'";
        }
    }
}

} // namespace

// a. One asset, constant vol, one step: the step is exact.
TEST(McCoreTest, OneAssetConstantVolOneStepMatchesAnalytic) {
    QuantLib::SavedSettings backup;
    McMarket m;
    const Real S = 100.0, K = 100.0, r = 0.05, q = 0.02, sigma = 0.20;
    const Date expiry = m.plusDays(365); // T = 1 on Actual/365 (Fixed)
    const auto spot = m.spot(S);
    const auto dividend = m.flat(q);
    const auto riskFree = m.flat(r);
    const auto vol = m.constVol(sigma);

    const auto asset = mc::MakeBasketAsset("SPX", spot, dividend, riskFree, vol);
    EXPECT_TRUE(asset.exactStepCapable);
    const auto processes = mc::BasketModel::build({asset}, identity(1));
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiry}, std::nullopt);
    ASSERT_EQ(grid.size(), 2u);
    const Size idx = grid.indexOf(expiry);
    const Real df = riskFree->discount(grid.grid[idx]);

    const Real callRef = analyticEuropean(
        m, std::make_shared<QuantLib::PlainVanillaPayoff>(QuantLib::Option::Call, K), expiry, spot,
        dividend, riskFree, vol);
    const Real digitalRef = analyticEuropean(
        m, std::make_shared<QuantLib::CashOrNothingPayoff>(QuantLib::Option::Call, K, 1.0), expiry,
        spot, dividend, riskFree, vol);

    const mc::PathFunctor payoff = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        const Real sT = path[0][idx];
        acc[0] = df * std::max(sT - K, 0.0);
        acc[1] = df * (sT > K ? 1.0 : 0.0);
    };

    for (const auto& [label, cfg] :
         {std::pair<std::string, mc::PathEngineConfig>{
              "pseudo-random", config(kPaths, kPseudo, false, false)},
          std::pair<std::string, mc::PathEngineConfig>{
              "sobol+bridge", config(kPaths, kSobol, false, true)}}) {
        const auto res = mc::RunPaths(processes, grid.grid, cfg, 2, payoff);
        EXPECT_EQ(res.paths, kPaths);
        EXPECT_EQ(res.samples, kPaths);
        expectWithinSE(
            "a. call constant vol one step (" + label + ")", res.mean[0], res.standardError[0],
            callRef, 3.0);
        expectWithinSE(
            "a. digital constant vol one step (" + label + ")", res.mean[1], res.standardError[1],
            digitalRef, 3.0);
    }
}

// b. Term vol: one step to a date between the curve nodes uses the
// interpolated (integrated) variance.
TEST(McCoreTest, TermVolOneStepUsesIntegratedVariance) {
    QuantLib::SavedSettings backup;
    McMarket m;
    const Real S = 100.0, K = 105.0, r = 0.03, q = 0.01;
    const std::vector<Date> dates = {m.plusDays(182), m.plusDays(365), m.plusDays(730)};
    const std::vector<QuantLib::Volatility> vols = {0.15, 0.25, 0.22};
    const Handle<QuantLib::BlackVolTermStructure> termVol(
        std::make_shared<QuantLib::BlackVarianceCurve>(m.valuation, dates, vols, m.dc, true));
    const Date expiry = m.plusDays(274);
    const Real T = 274.0 / 365.0;
    // Variance is linear in time between the nodes.
    const Real t1 = 182.0 / 365.0, t2 = 1.0;
    const Real v1 = 0.15 * 0.15 * t1, v2 = 0.25 * 0.25 * t2;
    const Real variance = v1 + (v2 - v1) * (T - t1) / (t2 - t1);
    EXPECT_NEAR(termVol->blackVariance(T, K), variance, 1e-12);

    const auto spot = m.spot(S);
    const auto dividend = m.flat(q);
    const auto riskFree = m.flat(r);
    const auto asset = mc::MakeBasketAsset("SX5E", spot, dividend, riskFree, termVol);
    EXPECT_TRUE(asset.exactStepCapable);
    const auto processes = mc::BasketModel::build({asset}, identity(1));
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiry}, std::nullopt);
    ASSERT_EQ(grid.size(), 2u);
    const Real df = riskFree->discount(T);
    const Real forward = S * dividend->discount(T) / df;
    const Real callRef =
        QuantLib::blackFormula(QuantLib::Option::Call, K, forward, std::sqrt(variance), df);

    const mc::PathFunctor payoff = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = df * std::max(path[0].back() - K, 0.0);
    };
    const auto res =
        mc::RunPaths(processes, grid.grid, config(kPaths, kPseudo, false, false), 1, payoff);
    expectWithinSE("b. call term vol one step", res.mean[0], res.standardError[0], callRef, 3.0);
}

// c. Two correlated assets: joint exceedance probability vs the bivariate
// normal distribution.
TEST(McCoreTest, TwoAssetsJointExceedanceMatchesBivariateNormal) {
    McMarket m;
    const Real S1 = 100.0, S2 = 120.0, K1 = 95.0, K2 = 130.0;
    const Real r = 0.04, q1 = 0.02, q2 = 0.0, sigma1 = 0.20, sigma2 = 0.30, T = 1.0;
    const Date expiry = m.plusDays(365);
    const auto riskFree = m.flat(r);
    const auto a1 = mc::MakeBasketAsset("A1", m.spot(S1), m.flat(q1), riskFree, m.constVol(sigma1));
    const auto a2 = mc::MakeBasketAsset("A2", m.spot(S2), m.flat(q2), riskFree, m.constVol(sigma2));
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiry}, std::nullopt);
    const Size idx = grid.indexOf(expiry);

    const Real d1 =
        (std::log(S1 / K1) + (r - q1 - 0.5 * sigma1 * sigma1) * T) / (sigma1 * std::sqrt(T));
    const Real d2 =
        (std::log(S2 / K2) + (r - q2 - 0.5 * sigma2 * sigma2) * T) / (sigma2 * std::sqrt(T));

    const mc::PathFunctor indicator = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = (path[0][idx] > K1 && path[1][idx] > K2) ? 1.0 : 0.0;
    };

    for (const Real rho : {-0.5, 0.0, 0.7}) {
        const QuantLib::BivariateCumulativeNormalDistributionWe04DP bivariate(rho);
        const Real probability = bivariate(d1, d2);
        const auto processes = mc::BasketModel::build({a1, a2}, correlation2(rho));
        for (const auto& [label, cfg] :
             {std::pair<std::string, mc::PathEngineConfig>{
                  "pseudo-random", config(kPaths, kPseudo, false, false)},
              std::pair<std::string, mc::PathEngineConfig>{
                  "sobol+bridge", config(kPaths, kSobol, false, true)}}) {
            const auto res = mc::RunPaths(processes, grid.grid, cfg, 1, indicator);
            expectWithinSE(
                "c. P(S1>K1, S2>K2) rho=" + std::to_string(rho) + " (" + label + ")", res.mean[0],
                res.standardError[0], probability, 3.0);
        }
    }
}

// d. A strike x expiry surface needs the fine grid: 252 steps/year
// reproduces the surface's implied vol, one step does not.
TEST(McCoreTest, SurfaceVolNeedsFineGrid) {
    McMarket m;
    const Real S = 100.0, K = 130.0, r = 0.05, q = 0.02, T = 1.0;
    const Date expiry = m.plusDays(365);
    // Implied variance linear in strike (a skew): bilinear interpolation of
    // variance reproduces it exactly between the nodes, so the Dupire local
    // vol is well defined everywhere. Constant extrapolation beyond the
    // strike range.
    const std::vector<Date> dates = {m.plusDays(182), m.plusDays(365), m.plusDays(730)};
    const std::vector<Real> strikes = {20, 40, 60, 80, 100, 120, 140, 160, 180, 200};
    QuantLib::Matrix vols(strikes.size(), dates.size());
    for (Size i = 0; i < strikes.size(); ++i) {
        const Real variance = 0.0625 - 0.0005 * (strikes[i] - 100.0);
        for (Size j = 0; j < dates.size(); ++j) {
            vols[i][j] = std::sqrt(variance);
        }
    }
    auto surface = std::make_shared<QuantLib::BlackVarianceSurface>(
        m.valuation, m.cal, dates, strikes, vols, m.dc,
        QuantLib::BlackVarianceSurface::ConstantExtrapolation,
        QuantLib::BlackVarianceSurface::ConstantExtrapolation);
    surface->setInterpolation<QuantLib::Bilinear>();
    const Handle<QuantLib::BlackVolTermStructure> surfaceVol(surface);
    EXPECT_FALSE(mc::IsExactStepCapable(surfaceVol));
    EXPECT_TRUE(mc::IsExactStepCapable(m.constVol(0.2)));

    const auto spot = m.spot(S);
    const auto dividend = m.flat(q);
    const auto riskFree = m.flat(r);
    const auto asset = mc::MakeBasketAsset("NKY", spot, dividend, riskFree, surfaceVol);
    EXPECT_FALSE(asset.exactStepCapable);
    EXPECT_FALSE(mc::BasketModel::allExactStepCapable({asset}));
    const auto processes = mc::BasketModel::build({asset}, identity(1));

    const Real impliedVol = surfaceVol->blackVol(T, K);
    EXPECT_NEAR(impliedVol, std::sqrt(0.0625 - 0.0005 * (K - 100.0)), 1e-12);
    const Real df = riskFree->discount(T);
    const Real forward = S * dividend->discount(T) / df;
    const Real callRef =
        QuantLib::blackFormula(QuantLib::Option::Call, K, forward, impliedVol * std::sqrt(T), df);

    const auto fine = mc::BuildSimulationGrid(m.valuation, {expiry}, Size(252));
    ASSERT_EQ(fine.size(), 253u);
    const Size fineIdx = fine.indexOf(expiry);
    const mc::PathFunctor finePayoff = [&](const QuantLib::MultiPath& path,
                                           std::vector<Real>& acc) {
        acc[0] = df * std::max(path[0][fineIdx] - K, 0.0);
    };
    const auto fineRes =
        mc::RunPaths(processes, fine.grid, config(kPaths, kSobol, false, true), 1, finePayoff);
    // Discretisation allowance for the log-Euler local-vol step at 1/252
    // year: 0.5% of the reference price (achieved: 0.1%).
    expectWithinSE(
        "d. call surface vol 252 steps/year", fineRes.mean[0], fineRes.standardError[0], callRef,
        3.0, 0.005 * callRef);

    const auto coarse = mc::BuildSimulationGrid(m.valuation, {expiry}, std::nullopt);
    ASSERT_EQ(coarse.size(), 2u);
    const mc::PathFunctor coarsePayoff = [&](const QuantLib::MultiPath& path,
                                             std::vector<Real>& acc) {
        acc[0] = df * std::max(path[0].back() - K, 0.0);
    };
    const auto coarseRes =
        mc::RunPaths(processes, coarse.grid, config(kPaths, kSobol, false, true), 1, coarsePayoff);
    ASSERT_TRUE(std::isfinite(coarseRes.standardError[0]));
    ASSERT_GT(coarseRes.standardError[0], 0.0);
    const Real coarseGap = std::fabs(coarseRes.mean[0] - callRef);
    std::cout << "[ mc ] d. call surface vol ONE step: mean=" << coarseRes.mean[0]
              << " reference=" << callRef << " se=" << coarseRes.standardError[0]
              << " gap/se=" << coarseGap / coarseRes.standardError[0] << std::endl;
    EXPECT_GT(coarseGap, 3.0 * coarseRes.standardError[0])
        << "one step on a surface should be visibly wrong (local vol frozen at the spot)";
}

// e. Quanto asset: drift r_local - q - rho sigma_S sigma_FX in the note measure.
TEST(McCoreTest, QuantoAssetDriftsAtLocalRateMinusQuantoAdjustment) {
    McMarket m;
    const Real S = 100.0, q = 0.01, rLocal = 0.03, rNote = 0.05, sigmaS = 0.25, sigmaFx = 0.12;
    const Real fxSpot = 0.9, T = 1.0;
    const Date expiry = m.plusDays(365);
    const auto dividend = m.flat(q);
    const auto localRiskFree = m.flat(rLocal);
    const auto noteRiskFree = m.flat(rNote);
    const auto equityVol = m.constVol(sigmaS);
    const auto fxVol = m.constVol(sigmaFx);
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiry}, std::nullopt);
    const Size idx = grid.indexOf(expiry);
    const mc::PathFunctor level = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = path[0][idx];
    };

    for (const Real rho : {-0.5, 0.7}) {
        const auto quantoDividend = buildQuantoDividendCurve(
            dividend, localRiskFree, noteRiskFree, equityVol, fxVol, fxSpot, rho, S);
        const auto asset =
            mc::MakeBasketAsset("SMI", m.spot(S), quantoDividend, noteRiskFree, equityVol);
        EXPECT_TRUE(asset.exactStepCapable);
        const auto processes = mc::BasketModel::build({asset}, identity(1));
        const Real expected = S * std::exp((rLocal - q - rho * sigmaS * sigmaFx) * T);
        const auto res =
            mc::RunPaths(processes, grid.grid, config(kPaths, kPseudo, false, false), 1, level);
        expectWithinSE(
            "e. quanto E[S_T] rho=" + std::to_string(rho), res.mean[0], res.standardError[0],
            expected, 3.0);
    }
}

// e2. Quanto asset on a strike x expiry surface: the local vol is derived on
// the asset's own curves (r_local, q), and the drift carries
// -rho sigma_loc(t, S_t) sigma_FX(t) read at the simulated level. On a flat
// surface sigma_loc = sigma_S, so E[S_T] is the deterministic quanto forward.
TEST(McCoreTest, QuantoLocalVolAssetOwnMeasureAndPathwiseDrift) {
    McMarket m;
    const Real S = 100.0, q = 0.01, rLocal = 0.03, rNote = 0.05, sigmaS = 0.25, sigmaFx = 0.12;
    const Real fxSpot = 0.9, T = 1.0;
    const Date expiry = m.plusDays(365);
    const auto dividend = m.flat(q);
    const auto localRiskFree = m.flat(rLocal);
    const auto noteRiskFree = m.flat(rNote);
    const auto fxVol = m.constVol(sigmaFx);
    // A flat strike x expiry surface (BlackVarianceSurface: local vol path).
    const std::vector<Date> dates = {m.plusDays(182), m.plusDays(365), m.plusDays(730)};
    const std::vector<Real> strikes = {50.0, 80.0, 100.0, 120.0, 200.0};
    QuantLib::Matrix vols(strikes.size(), dates.size(), sigmaS);
    const Handle<QuantLib::BlackVolTermStructure> surface(
        std::make_shared<QuantLib::BlackVarianceSurface>(
            m.valuation, m.cal, dates, strikes, vols, m.dc));
    const auto spot = m.spot(S);
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiry}, Size(52));
    const Size idx = grid.indexOf(expiry);
    const mc::PathFunctor level = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = path[0][idx];
    };
    (void)noteRiskFree;

    for (const Real rho : {-0.5, 0.0, 0.7}) {
        mc::LocalVolCache cache;
        auto asset = mc::MakeBasketAsset("SX5E", spot, dividend, localRiskFree, surface);
        ASSERT_FALSE(asset.exactStepCapable);
        asset.quantoDrift = mc::QuantoDriftSpec{fxVol, fxSpot, rho};
        cache.attach(asset);
        // The local vol is QuantLib's LocalVolSurface on the asset's own
        // curves, bit for bit inside the strike grid.
        const QuantLib::LocalVolSurface own(surface, localRiskFree, dividend, spot);
        for (const Real t : {0.1, 0.5, 0.9}) {
            for (const Real s : {85.0, 100.0, 115.0}) {
                EXPECT_EQ(asset.localVol->localVol(t, s, true), own.localVol(t, s, true));
            }
        }
        const auto processes = mc::BasketModel::build({asset}, identity(1));
        const auto process =
            std::dynamic_pointer_cast<mc::QuantoLocalVolProcess>(processes->process(0));
        ASSERT_TRUE(process);
        // The drift formula at a point, against GeneralizedBlackScholesProcess's
        // own drift on the same handles plus the quanto term.
        const QuantLib::GeneralizedBlackScholesProcess plain(
            spot, dividend, localRiskFree, surface, asset.localVol);
        const Real t0 = 0.3, x0 = 104.0;
        const Real sigma = plain.diffusion(t0, x0);
        EXPECT_NEAR(process->drift(t0, x0), plain.drift(t0, x0) - rho * sigma * sigmaFx, 1e-12);
        EXPECT_NEAR(process->fxVol(t0), sigmaFx, 1e-9);
        if (rho == 0.0) EXPECT_EQ(process->drift(t0, x0), plain.drift(t0, x0));
        const Real expected = S * std::exp((rLocal - q - rho * sigmaS * sigmaFx) * T);
        const auto res =
            mc::RunPaths(processes, grid.grid, config(kPaths, kPseudo, false, false), 1, level);
        expectWithinSE(
            "e2. quanto local vol E[S_T] rho=" + std::to_string(rho), res.mean[0],
            res.standardError[0], expected, 3.5);
    }
    // A quanto drift on an exact-step asset is a wiring error.
    auto exact = mc::MakeBasketAsset("X", spot, dividend, localRiskFree, m.constVol(sigmaS));
    exact.quantoDrift = mc::QuantoDriftSpec{fxVol, fxSpot, 0.3};
    EXPECT_THROW(mc::BasketModel::build({exact}, identity(1)), QuantraError);
}

// f2. Scrambled Sobol (Burley 2020) with replicates: the statistics are over
// the replicate means (the standard error is that of K independent
// estimates, far below the plain Sobol sample statistic on a smooth payoff
// and close to the actual error); the seed changes the scrambles; a run
// beyond QuantLib's Sobol dimensions or with fewer than two scrambles is 400.
TEST(McCoreTest, ScrambledSobolReplicates) {
    QuantLib::SavedSettings backup;
    McMarket m;
    const Real S = 100.0, K = 100.0, r = 0.05, q = 0.02, sigma = 0.20;
    const Date expiry = m.plusDays(365);
    const auto spot = m.spot(S);
    const auto dividend = m.flat(q);
    const auto riskFree = m.flat(r);
    const auto vol = m.constVol(sigma);
    const auto processes = mc::BasketModel::build(
        {mc::MakeBasketAsset("SPX", spot, dividend, riskFree, vol)}, identity(1));
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiry}, std::nullopt);
    const Real df = riskFree->discount(1.0);
    const Real callRef = analyticEuropean(
        m, std::make_shared<QuantLib::PlainVanillaPayoff>(QuantLib::Option::Call, K), expiry, spot,
        dividend, riskFree, vol);
    const mc::PathFunctor payoff = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = df * std::max(path[0].back() - K, 0.0);
    };
    const auto kScrambled = mc::PathEngineConfig::Sequence::SobolScrambled;
    for (const bool bridge : {true, false}) {
        auto cfg = config(1 << 13, kScrambled, true, bridge, 42);
        cfg.scrambles = 16;
        cfg.samplePaths = 3;
        const auto res = mc::RunPaths(processes, grid.grid, cfg, 1, payoff);
        EXPECT_EQ(res.replicates, 16u);
        EXPECT_EQ(res.samples, Size(1 << 12));
        EXPECT_EQ(res.samplePaths.size(), 3u);
        ASSERT_EQ(res.runningMeans.size(), 3u);
        EXPECT_EQ(res.runningMeans[0].samples, Size(1 << 10)); // 4 of 16 replicates
        expectWithinSE("f2. scrambled call", res.mean[0], res.standardError[0], callRef, 4.0);
        const auto plain =
            mc::RunPaths(processes, grid.grid, config(1 << 13, kSobol, true, bridge), 1, payoff);
        std::cout << "[ mc ] f2. bridge=" << bridge << " SE scrambled=" << res.standardError[0]
                  << " (error " << res.mean[0] - callRef
                  << ") plain Sobol sample SE=" << plain.standardError[0] << std::endl;
        EXPECT_LT(res.standardError[0], plain.standardError[0]);
        auto other = cfg;
        other.seed = 43;
        EXPECT_NE(mc::RunPaths(processes, grid.grid, other, 1, payoff).mean[0], res.mean[0]);
        // Determinism.
        EXPECT_EQ(mc::RunPaths(processes, grid.grid, cfg, 1, payoff).mean[0], res.mean[0]);
    }
    EXPECT_NE(mc::ScrambleSeed(42, 0), mc::ScrambleSeed(42, 1));
    EXPECT_NE(mc::ScrambleSeed(42, 1), mc::ScrambleSeed(43, 0));
    EXPECT_LE(mc::ScrambleSeed(42, 7), 0xFFFFFFFFUL);

    auto one = config(64, kScrambled, true, true);
    one.scrambles = 1;
    EXPECT_THROW(mc::RunPaths(processes, grid.grid, one, 1, payoff), QuantraInvalidArgument);
    auto uneven = config(64, kScrambled, true, true);
    uneven.scrambles = 5;
    EXPECT_THROW(mc::RunPaths(processes, grid.grid, uneven, 1, payoff), QuantraInvalidArgument);
    // 21201 one-asset steps: beyond QuantLib's Sobol dimensions (Sobol and
    // SobolScrambled), fine for the pseudo-random sequence.
    std::vector<Real> times(21202);
    for (Size i = 0; i < times.size(); ++i)
        times[i] = static_cast<Real>(i) / 21201.0;
    const QuantLib::TimeGrid wide(times.begin(), times.end());
    EXPECT_THROW(
        mc::RunPaths(processes, wide, config(2, kSobol, true, true), 1, payoff),
        QuantraInvalidArgument);
    auto wideScrambled = config(4, kScrambled, true, true);
    wideScrambled.scrambles = 2;
    EXPECT_THROW(mc::RunPaths(processes, wide, wideScrambled, 1, payoff), QuantraInvalidArgument);
    EXPECT_NO_THROW(mc::RunPaths(processes, wide, config(2, kPseudo, true, false), 1, payoff));
}

// f. Determinism, variance reduction, convergence diagnostic.
TEST(McCoreTest, SeedDeterminismVarianceReductionAndRunningMeans) {
    QuantLib::SavedSettings backup;
    McMarket m;
    const Real S = 100.0, K = 100.0, r = 0.05, q = 0.02, sigma = 0.20;
    const Date expiry = m.plusDays(365);
    const auto spot = m.spot(S);
    const auto dividend = m.flat(q);
    const auto riskFree = m.flat(r);
    const auto vol = m.constVol(sigma);
    const auto processes = mc::BasketModel::build(
        {mc::MakeBasketAsset("SPX", spot, dividend, riskFree, vol)}, identity(1));
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiry}, std::nullopt);
    const Real df = riskFree->discount(1.0);
    const Real callRef = analyticEuropean(
        m, std::make_shared<QuantLib::PlainVanillaPayoff>(QuantLib::Option::Call, K), expiry, spot,
        dividend, riskFree, vol);
    const mc::PathFunctor payoff = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = df * std::max(path[0].back() - K, 0.0);
    };
    auto run = [&](const mc::PathEngineConfig& cfg) {
        return mc::RunPaths(processes, grid.grid, cfg, 1, payoff);
    };

    // Same Mersenne-Twister seed twice: identical; another seed: different.
    const auto pr42a = run(config(kPaths, kPseudo, false, false, 42));
    const auto pr42b = run(config(kPaths, kPseudo, false, false, 42));
    const auto pr43 = run(config(kPaths, kPseudo, false, false, 43));
    EXPECT_EQ(pr42a.mean[0], pr42b.mean[0]);
    EXPECT_EQ(pr42a.standardError[0], pr42b.standardError[0]);
    EXPECT_NE(pr42a.mean[0], pr43.mean[0]);

    // Sobol: the seed only affects dimensions beyond the tabulated direction
    // integers, so at this dimension every seed gives the same stream.
    const auto sobol1 = run(config(kPaths, kSobol, false, true, 1));
    const auto sobol2 = run(config(kPaths, kSobol, false, true, 2));
    EXPECT_EQ(sobol1.mean[0], sobol2.mean[0]);

    // Antithetic pairs on a monotone payoff: smaller standard error at the
    // same number of simulated paths (half the samples).
    const auto antithetic = run(config(kPaths, kPseudo, true, false, 42));
    EXPECT_EQ(antithetic.paths, kPaths);
    EXPECT_EQ(antithetic.samples, kPaths / 2);
    ASSERT_GT(antithetic.standardError[0], 0.0);
    ASSERT_GT(pr42a.standardError[0], 0.0);
    std::cout << "[ mc ] f. SE plain=" << pr42a.standardError[0]
              << " antithetic=" << antithetic.standardError[0] << std::endl;
    EXPECT_LE(antithetic.standardError[0], pr42a.standardError[0]);
    expectWithinSE(
        "f. call antithetic", antithetic.mean[0], antithetic.standardError[0], callRef, 3.0);

    // Sobol vs pseudo-random at 2^14 paths: the reported standard error is
    // the same sample statistic for both (the payoff's standard deviation /
    // sqrt(N)); the low-discrepancy gain shows in the actual error.
    const Real sobolError = std::fabs(sobol1.mean[0] - callRef);
    const Real prError = std::fabs(pr42a.mean[0] - callRef);
    std::cout << "[ mc ] f. actual error sobol=" << sobolError << " ("
              << sobolError / sobol1.standardError[0] << " SE) pseudo-random=" << prError << " ("
              << prError / pr42a.standardError[0] << " SE); SE sobol=" << sobol1.standardError[0]
              << " pseudo-random=" << pr42a.standardError[0] << std::endl;
    EXPECT_LT(sobolError, prError);

    // Running means at 1/4, 1/2, 3/4 of the samples, each within 4 SE of
    // the final mean once the SE is scaled to its own sample count.
    ASSERT_EQ(pr42a.runningMeans.size(), 3u);
    const std::vector<double> fractions = {0.25, 0.5, 0.75};
    for (Size k = 0; k < 3; ++k) {
        const auto& rm = pr42a.runningMeans[k];
        EXPECT_DOUBLE_EQ(rm.fraction, fractions[k]);
        EXPECT_EQ(rm.samples, Size(kPaths * fractions[k]));
        ASSERT_EQ(rm.means.size(), 1u);
        const Real scaledSE = pr42a.standardError[0] * std::sqrt(Real(kPaths) / Real(rm.samples));
        std::cout << "[ mc ] f. running mean at " << rm.samples << " samples: " << rm.means[0]
                  << " final=" << pr42a.mean[0]
                  << " gap/scaledSE=" << std::fabs(rm.means[0] - pr42a.mean[0]) / scaledSE
                  << std::endl;
        EXPECT_LE(std::fabs(rm.means[0] - pr42a.mean[0]), 4.0 * scaledSE);
    }
}

// g. Sample paths carry [path][asset][grid point].
TEST(McCoreTest, SamplePathsHaveAssetAndTimeDimensions) {
    McMarket m;
    const auto riskFree = m.flat(0.03);
    const auto a1 =
        mc::MakeBasketAsset("A1", m.spot(100.0), m.flat(0.0), riskFree, m.constVol(0.2));
    const auto a2 =
        mc::MakeBasketAsset("A2", m.spot(50.0), m.flat(0.01), riskFree, m.constVol(0.3));
    const auto processes = mc::BasketModel::build({a1, a2}, correlation2(0.3));
    const auto grid = mc::BuildSimulationGrid(
        m.valuation, {m.plusDays(91), m.plusDays(182), m.plusDays(365)}, Size(4));
    ASSERT_EQ(grid.size(), 6u);

    auto cfg = config(64, kSobol, true, true);
    cfg.samplePaths = 3;
    const mc::PathFunctor noop = [](const QuantLib::MultiPath&, std::vector<Real>& acc) {
        acc[0] = 1.0;
    };
    const auto res = mc::RunPaths(processes, grid.grid, cfg, 1, noop);
    ASSERT_EQ(res.samplePaths.size(), 3u);
    for (const auto& path : res.samplePaths) {
        ASSERT_EQ(path.size(), 2u);
        for (Size j = 0; j < 2; ++j) {
            ASSERT_EQ(path[j].size(), grid.size());
            EXPECT_DOUBLE_EQ(path[j][0], j == 0 ? 100.0 : 50.0);
            for (Size t = 1; t < grid.size(); ++t) {
                EXPECT_GT(path[j][t], 0.0);
            }
        }
    }
    // The second sample path is the antithetic of the first: log-returns negated.
    for (Size j = 0; j < 2; ++j) {
        const Real up = std::log(res.samplePaths[0][j][1] / res.samplePaths[0][j][0]);
        const Real down = std::log(res.samplePaths[1][j][1] / res.samplePaths[1][j][0]);
        const Real dt = grid.grid[1];
        const Real sigma = j == 0 ? 0.2 : 0.3;
        const Real q = j == 0 ? 0.0 : 0.01;
        const Real drift = (0.03 - q - 0.5 * sigma * sigma) * dt;
        EXPECT_NEAR(up - drift, -(down - drift), 1e-10);
    }
    EXPECT_EQ(res.mean[0], 1.0);
    EXPECT_EQ(res.standardError[0], 0.0);
}

// i. Exact-step table vs QuantLib's MultiPathGenerator on the quanto
//    autocall configuration (examples/data/structured_note/
//    bnp_quad_index_classic_autocall_xs2741509801.json rebuilt in QuantLib:
//    the same curve classes the parsers instantiate).
namespace {

struct QuantoBasketMarket {
    Date asOf{21, QuantLib::October, 2026};
    Handle<QuantLib::YieldTermStructure> usd;
    std::vector<mc::BasketAsset> assets;
    QuantLib::Matrix correlation{4, 4};
    std::vector<Date> observation;

    static Handle<QuantLib::YieldTermStructure> flatZero(const Date& asOf, double z) {
        std::vector<Date> d{asOf, asOf + 10 * QuantLib::Years};
        std::vector<QuantLib::Rate> r{z, z};
        return Handle<QuantLib::YieldTermStructure>(
            std::make_shared<QuantLib::ZeroCurve>(d, r, QuantLib::Actual365Fixed()));
    }
    static Handle<QuantLib::BlackVolTermStructure> constVol(
        const Date& asOf, const QuantLib::Calendar& cal, double v) {
        return Handle<QuantLib::BlackVolTermStructure>(
            std::make_shared<QuantLib::BlackConstantVol>(asOf, cal, v, QuantLib::Actual365Fixed()));
    }
    static Handle<QuantLib::Quote> spot(double v) {
        return Handle<QuantLib::Quote>(std::make_shared<QuantLib::SimpleQuote>(v));
    }

    QuantoBasketMarket() {
        using namespace QuantLib;
        Settings::instance().evaluationDate() = asOf;
        // USD SOFR OIS: settlement 2, payment lag 2, annual, ModifiedFollowing,
        // Discount / LogLinear on Actual/365 (Fixed).
        auto sofr = std::make_shared<Sofr>();
        struct P {
            Period tenor;
            double rate;
        };
        const std::vector<P> pts{{1 * Months, 0.0533}, {3 * Months, 0.053}, {6 * Months, 0.052},
                                 {1 * Years, 0.0495},  {2 * Years, 0.044},  {3 * Years, 0.0415},
                                 {5 * Years, 0.04},    {7 * Years, 0.0398}, {10 * Years, 0.04},
                                 {12 * Years, 0.0402}};
        std::vector<std::shared_ptr<RateHelper>> helpers;
        for (const auto& p : pts) {
            helpers.push_back(
                std::make_shared<OISRateHelper>(
                    2, p.tenor, Handle<Quote>(std::make_shared<SimpleQuote>(p.rate)), sofr,
                    Handle<YieldTermStructure>(), false, 2, ModifiedFollowing, Annual));
        }
        auto curve = std::make_shared<PiecewiseYieldCurve<Discount, LogLinear>>(
            asOf, helpers, Actual365Fixed());
        curve->enableExtrapolation();
        usd = Handle<YieldTermStructure>(curve);

        const Calendar chf = Switzerland(), nyse = UnitedStates(UnitedStates::NYSE), eur = TARGET(),
                       jpy = Japan();
        const auto smiDiv = flatZero(asOf, 0.03), chfFlat = flatZero(asOf, 0.0);
        const auto spxDiv = flatZero(asOf, 0.02);
        const auto sx5eDiv = flatZero(asOf, 0.03), eurFlat = flatZero(asOf, 0.02);
        const auto nkyDiv = flatZero(asOf, 0.02), jpyFlat = flatZero(asOf, 0.01);
        const auto smiVol = constVol(asOf, chf, 0.15), spxVol = constVol(asOf, nyse, 0.20),
                   sx5eVol = constVol(asOf, eur, 0.20), nkyVol = constVol(asOf, jpy, 0.25);
        const auto chfusdVol = constVol(asOf, chf, 0.08), eurusdVol = constVol(asOf, eur, 0.08),
                   jpyusdVol = constVol(asOf, jpy, 0.10);
        const auto smiQ =
            buildQuantoDividendCurve(smiDiv, chfFlat, usd, smiVol, chfusdVol, 1.25, -0.1, 12000.0);
        const auto sx5eQ =
            buildQuantoDividendCurve(sx5eDiv, eurFlat, usd, sx5eVol, eurusdVol, 1.1, 0.2, 5000.0);
        const auto nkyQ =
            buildQuantoDividendCurve(nkyDiv, jpyFlat, usd, nkyVol, jpyusdVol, 0.0065, 0.3, 40000.0);
        assets.push_back(mc::MakeBasketAsset("SMI", spot(12000.0), smiQ, usd, smiVol));
        assets.push_back(mc::MakeBasketAsset("SPX", spot(6000.0), spxDiv, usd, spxVol));
        assets.push_back(mc::MakeBasketAsset("SX5E", spot(5000.0), sx5eQ, usd, sx5eVol));
        assets.push_back(mc::MakeBasketAsset("NKY", spot(40000.0), nkyQ, usd, nkyVol));

        const double c[16] = {1.0, 0.6, 0.8, 0.5, 0.6, 1.0, 0.7, 0.5,
                              0.8, 0.7, 1.0, 0.5, 0.5, 0.5, 0.5, 1.0};
        for (Size i = 0; i < 4; ++i)
            for (Size j = 0; j < 4; ++j)
                correlation[i][j] = c[4 * i + j];

        observation = {Date(28, December, 2026), Date(28, June, 2027),     Date(27, December, 2027),
                       Date(27, June, 2028),     Date(27, December, 2028), Date(27, June, 2029),
                       Date(27, December, 2029), Date(27, June, 2030),     Date(27, December, 2030),
                       Date(27, June, 2031)};
    }

    /// A plain StochasticProcessArray over the same handles: RunPaths takes
    /// QuantLib's MultiPathGenerator path for it.
    std::shared_ptr<QuantLib::StochasticProcessArray> quantLibProcesses() const {
        std::vector<std::shared_ptr<QuantLib::StochasticProcess1D>> processes;
        for (const auto& a : assets) {
            processes.push_back(
                std::make_shared<QuantLib::GeneralizedBlackScholesProcess>(
                    a.spot, a.dividend, a.riskFree, a.vol));
        }
        return std::make_shared<QuantLib::StochasticProcessArray>(processes, correlation);
    }
};

} // namespace

TEST(McCoreTest, ExactStepTableReproducesQuantLibPathsBitForBit) {
    const QuantoBasketMarket m;
    const auto grid = mc::BuildSimulationGrid(m.asOf, m.observation, std::nullopt);
    ASSERT_EQ(grid.size(), 11u);

    const auto basket = mc::BasketModel::build(m.assets, m.correlation);
    ASSERT_TRUE(basket->exactStep());
    const auto quantLib = m.quantLibProcesses();

    // Worst-of autocall walk: enough state to make a one-bit difference in any
    // level visible in the means (indicators flip), plus the levels themselves.
    const Size nAcc = 3;
    const mc::PathFunctor worstOf = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        for (Size j = 1; j < path.pathSize(); ++j) {
            Real perf = path[0][j] / 12000.0;
            perf = std::min(perf, path[1][j] / 6000.0);
            perf = std::min(perf, path[2][j] / 5000.0);
            perf = std::min(perf, path[3][j] / 40000.0);
            if (perf >= 1.0) {
                acc[0] += 1.0;
                acc[2] += grid.grid[j];
                return;
            }
            if (j + 1 == path.pathSize()) acc[1] += perf < 0.6 ? 1.0 - perf : 0.0;
        }
    };

    struct Case {
        const char* name;
        mc::PathEngineConfig::Sequence sequence;
        bool antithetic;
        bool bridge;
        Size paths;
    };
    const std::vector<Case> cases{
        {"Sobol+bridge antithetic", kSobol, true, true, 4096},
        {"Sobol antithetic", kSobol, true, false, 1024},
        {"Sobol+bridge plain", kSobol, false, true, 1024},
        {"MersenneTwister antithetic", kPseudo, true, false, 1024},
    };
    for (const auto& c : cases) {
        auto cfg = config(c.paths, c.sequence, c.antithetic, c.bridge);
        cfg.samplePaths = c.paths;
        const auto table = mc::RunPaths(basket, grid.grid, cfg, nAcc, worstOf);
        const auto reference = mc::RunPaths(quantLib, grid.grid, cfg, nAcc, worstOf);

        ASSERT_EQ(table.samplePaths.size(), c.paths) << c.name;
        ASSERT_EQ(reference.samplePaths.size(), c.paths) << c.name;
        Size levels = 0, identical = 0;
        for (Size p = 0; p < c.paths; ++p) {
            for (Size k = 0; k < 4; ++k) {
                ASSERT_EQ(table.samplePaths[p][k].size(), grid.size()) << c.name;
                for (Size j = 0; j < grid.size(); ++j) {
                    ++levels;
                    if (table.samplePaths[p][k][j] == reference.samplePaths[p][k][j]) ++identical;
                }
            }
        }
        std::cout << "[ mc ] exact-step table vs MultiPathGenerator, " << c.name << ": "
                  << identical << "/" << levels << " levels bit-identical" << std::endl;
        EXPECT_EQ(identical, levels) << c.name;
        for (Size k = 0; k < nAcc; ++k) {
            EXPECT_EQ(table.mean[k], reference.mean[k]) << c.name << " accumulator " << k;
            EXPECT_EQ(table.standardError[k], reference.standardError[k])
                << c.name << " accumulator " << k;
        }
        ASSERT_GT(table.mean[0], 0.0) << c.name << ": no path ever called, walk is degenerate";
    }
}

// h. Time grid.
// The shared, edge-clamped local vol of LocalVolCache: inside the strike
// grid every level of every path is bit-identical to QuantLib's lazily
// derived LocalVolSurface (the same object, the same Euler step); beyond
// the grid the lazy one fails on the extrapolation kink (constant strike
// extrapolation makes the total variance concave at the edge of a skewed
// wing, the Dupire denominator turns negative) while the clamped one holds
// the edge local vol. One LocalVolSurface per distinct market; an
// exact-step asset gets none.
TEST(McCoreTest, SharedLocalVolIsBitIdenticalInsideTheGridAndHoldsTheEdgeOutside) {
    McMarket m;
    const Real S = 100.0, r = 0.03, q = 0.01;
    const std::vector<Date> dates = {m.plusDays(182), m.plusDays(365), m.plusDays(730)};
    auto makeSurface = [&](const std::vector<Real>& strikes, const std::vector<Real>& volsAtK) {
        QuantLib::Matrix vols(strikes.size(), dates.size());
        for (Size i = 0; i < strikes.size(); ++i)
            for (Size j = 0; j < dates.size(); ++j)
                vols[i][j] = volsAtK[i];
        auto surface = std::make_shared<QuantLib::BlackVarianceSurface>(
            m.valuation, m.cal, dates, strikes, vols, m.dc,
            QuantLib::BlackVarianceSurface::ConstantExtrapolation,
            QuantLib::BlackVarianceSurface::ConstantExtrapolation);
        surface->setInterpolation<QuantLib::Bilinear>();
        surface->enableExtrapolation();
        return Handle<QuantLib::BlackVolTermStructure>(surface);
    };

    // a. A wide, mild surface: no path leaves the grid at 1y / 20 % vol, so
    //    the shared local vol must reproduce the lazy paths bit for bit.
    {
        const auto wide = makeSurface({20, 60, 100, 140, 180}, {0.26, 0.23, 0.20, 0.19, 0.18});
        const auto lazy = mc::MakeBasketAsset("A", m.spot(S), m.flat(q), m.flat(r), wide);
        auto shared = lazy;
        mc::LocalVolCache cache;
        cache.attach(shared);
        ASSERT_FALSE(shared.localVol.empty());
        EXPECT_TRUE(lazy.localVol.empty());
        EXPECT_EQ(cache.size(), 1u);
        auto again = lazy;
        cache.attach(again);
        EXPECT_EQ(cache.size(), 1u);
        EXPECT_EQ(again.localVol.currentLink().get(), shared.localVol.currentLink().get());
        const auto* clamped =
            dynamic_cast<const mc::EdgeClampedLocalVol*>(shared.localVol.currentLink().get());
        ASSERT_NE(clamped, nullptr);
        EXPECT_EQ(
            clamped->clampedLevel(10.0), 20.0 * std::exp(mc::EdgeClampedLocalVol::kEdgeMargin));
        EXPECT_EQ(clamped->clampedLevel(100.0), 100.0);
        EXPECT_EQ(
            clamped->clampedLevel(500.0), 180.0 * std::exp(-mc::EdgeClampedLocalVol::kEdgeMargin));

        const auto grid = mc::BuildSimulationGrid(m.valuation, {m.plusDays(365)}, Size(52));
        auto cfg = config(1024, kSobol, true, true);
        cfg.samplePaths = 16;
        const mc::PathFunctor terminal = [&](const QuantLib::MultiPath& path,
                                             std::vector<Real>& acc) { acc[0] = path[0].back(); };
        const auto a =
            mc::RunPaths(mc::BasketModel::build({lazy}, identity(1)), grid.grid, cfg, 1, terminal);
        const auto b = mc::RunPaths(
            mc::BasketModel::build({shared}, identity(1)), grid.grid, cfg, 1, terminal);
        EXPECT_EQ(a.mean[0], b.mean[0]);
        EXPECT_EQ(a.standardError[0], b.standardError[0]);
        ASSERT_EQ(a.samplePaths.size(), b.samplePaths.size());
        Size compared = 0;
        for (Size p = 0; p < a.samplePaths.size(); ++p) {
            for (Size j = 0; j < a.samplePaths[p][0].size(); ++j) {
                EXPECT_EQ(a.samplePaths[p][0][j], b.samplePaths[p][0][j])
                    << "path " << p << " point " << j;
                ++compared;
            }
        }
        EXPECT_EQ(compared, 16u * 53u);
        std::cout << "  shared local vol: " << compared << " levels bit-identical, mean "
                  << b.mean[0] << std::endl;
    }

    // b. A narrow, skewed grid (80..120, 45 % -> 36 %; a steeper skew would
    //    be butterfly-arbitrageable inside the first cell, where the
    //    piecewise-linear variance is concave in log-strike) at ~45 % vol
    //    over one year: paths reach 50 and 160. QuantLib's own
    //    LocalVolSurface fails on a level just inside the lower edge (its
    //    stencil straddles the extrapolation kink of the put wing: a concave
    //    corner, negative local variance); the clamped one evaluates there
    //    and beyond, the paths price, and a level beyond the grid reads the
    //    edge local vol.
    {
        const auto narrow = makeSurface({80, 90, 100, 110, 120}, {0.45, 0.42, 0.40, 0.38, 0.36});
        const auto lazy = mc::MakeBasketAsset("B", m.spot(S), m.flat(q), m.flat(r), narrow);
        auto shared = lazy;
        mc::LocalVolCache cache;
        cache.attach(shared);
        QuantLib::LocalVolSurface lazyLocalVol(narrow, lazy.riskFree, lazy.dividend, lazy.spot);
        EXPECT_THROW(lazyLocalVol.localVol(0.5, 80.0005, true), std::exception);
        EXPECT_NO_THROW(shared.localVol->localVol(0.5, 80.0005, true));
        EXPECT_NO_THROW(shared.localVol->localVol(0.5, 40.0, true));
        const auto grid = mc::BuildSimulationGrid(m.valuation, {m.plusDays(365)}, Size(52));
        const auto cfg = config(2048, kSobol, true, true);
        Real lo = S, hi = S;
        const mc::PathFunctor range = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
            acc[0] = path[0].back();
            lo = std::min(lo, path[0].back());
            hi = std::max(hi, path[0].back());
        };
        const auto res =
            mc::RunPaths(mc::BasketModel::build({shared}, identity(1)), grid.grid, cfg, 1, range);
        EXPECT_TRUE(std::isfinite(res.mean[0]));
        EXPECT_LT(lo, 50.0);
        EXPECT_GT(hi, 160.0);
        const QuantLib::LocalVolTermStructure& lv = *shared.localVol.currentLink();
        EXPECT_EQ(lv.localVol(0.5, 40.0, true), lv.localVol(0.5, 80.0 * std::exp(1.0e-3), true));
        EXPECT_EQ(lv.localVol(0.5, 170.0, true), lv.localVol(0.5, 120.0 * std::exp(-1.0e-3), true));
        std::cout << "  narrow grid: paths spanned [" << lo << ", " << hi << "], mean "
                  << res.mean[0] << std::endl;
    }

    // c. An exact-step asset gets no shared local vol; wiring one is a server error.
    {
        auto asset = mc::MakeBasketAsset("C", m.spot(S), m.flat(q), m.flat(r), m.constVol(0.2));
        mc::LocalVolCache cache;
        cache.attach(asset);
        EXPECT_TRUE(asset.localVol.empty());
        EXPECT_EQ(cache.size(), 0u);
    }
}

// The time clamp of FlatLocalVol on a skewed SVI surface whose last slice
// is at 2 years: beyond it the flat implied vol of the surface's own
// extension makes the Dupire local variance negative on the put wing by
// 5 years (FlatImpliedVol: QuantLib's error, unchanged); FlatLocalVol reads
// the local vol at T_last - kTimeMargin for every later time, bit for bit
// QuantLib's LocalVolSurface there, and is QuantLib's own before it.
TEST(McCoreTest, FlatLocalVolHoldsTheLocalVolBeyondTheLastExpiry) {
    McMarket m;
    const Real S = 100.0, r = 0.03, q = 0.01;
    const std::vector<Date> expiries = {m.plusDays(365), m.plusDays(730)};
    std::vector<quantra::SviSliceParams> params(2);
    params[0].forward = S * std::exp((r - q) * 1.0);
    params[0].a = 0.02;
    params[0].b = 0.1;
    params[0].sigma = 0.1;
    params[0].rho = -0.7;
    params[0].m = 0.0;
    params[1] = params[0];
    params[1].forward = S * std::exp((r - q) * 2.0);
    params[1].a = 0.04;
    params[1].b = 0.2;
    auto surface =
        quantra::makeSviSurface(m.valuation, m.cal, QuantLib::Unadjusted, m.dc, expiries, params);
    surface->enableExtrapolation();
    const Handle<QuantLib::BlackVolTermStructure> vol(surface);
    const QuantLib::Time tLast = surface->maxTime();
    ASSERT_DOUBLE_EQ(tLast, 2.0);

    const auto base = mc::MakeBasketAsset("SVI", m.spot(S), m.flat(q), m.flat(r), vol);
    ASSERT_FALSE(base.exactStepCapable);
    QuantLib::LocalVolSurface plain(vol, base.riskFree, base.dividend, base.spot);

    // FlatImpliedVol (the default): no time clamp, QuantLib's local vol.
    auto implied = base;
    EXPECT_EQ(implied.localVolTime, mc::LocalVolTimeExtrapolation::FlatImpliedVol);
    mc::LocalVolCache cache;
    cache.attach(implied);
    const auto* impliedLv =
        dynamic_cast<const mc::EdgeClampedLocalVol*>(implied.localVol.currentLink().get());
    ASSERT_NE(impliedLv, nullptr);
    EXPECT_EQ(impliedLv->clampedTime(5.0), 5.0);
    EXPECT_EQ(implied.localVol->localVol(1.5, 80.0, true), plain.localVol(1.5, 80.0, true));
    EXPECT_THROW(plain.localVol(5.0, 80.0, true), std::exception);
    EXPECT_THROW(implied.localVol->localVol(5.0, 80.0, true), std::exception);

    // FlatLocalVol: another cache entry (the flag is part of the key).
    auto flat = base;
    flat.localVolTime = mc::LocalVolTimeExtrapolation::FlatLocalVol;
    cache.attach(flat);
    EXPECT_EQ(cache.size(), 2u);
    ASSERT_NE(flat.localVol.currentLink().get(), implied.localVol.currentLink().get());
    const auto* flatLv =
        dynamic_cast<const mc::EdgeClampedLocalVol*>(flat.localVol.currentLink().get());
    ASSERT_NE(flatLv, nullptr);
    const QuantLib::Time tClamp = tLast - mc::EdgeClampedLocalVol::kTimeMargin;
    EXPECT_EQ(flatLv->clampedTime(5.0), tClamp);
    EXPECT_EQ(flatLv->clampedTime(1.5), 1.5);
    for (Real K : {40.0, 60.0, 80.0, 100.0, 150.0}) {
        const Real atClamp = plain.localVol(tClamp, K, true);
        EXPECT_GT(atClamp, 0.0) << K;
        for (QuantLib::Time t : {tClamp, tLast, 2.5, 5.0, 10.0}) {
            EXPECT_EQ(flat.localVol->localVol(t, K, true), atClamp) << "K " << K << " t " << t;
        }
        // Inside the expiry range the value is QuantLib's own.
        EXPECT_EQ(flat.localVol->localVol(1.5, K, true), plain.localVol(1.5, K, true)) << K;
    }

    // A 5-year simulation on the FlatLocalVol asset prices.
    const auto grid = mc::BuildSimulationGrid(m.valuation, {m.plusDays(5 * 365)}, Size(12));
    const mc::PathFunctor terminal = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = path[0].back();
    };
    const auto res = mc::RunPaths(
        mc::BasketModel::build({flat}, identity(1)), grid.grid, config(1024, kSobol, true, true), 1,
        terminal);
    EXPECT_TRUE(std::isfinite(res.mean[0]));
    EXPECT_THROW(
        mc::RunPaths(
            mc::BasketModel::build({implied}, identity(1)), grid.grid,
            config(1024, kSobol, true, true), 1, terminal),
        std::exception);
}

// An SVI surface whose payload carries its quoted strike range (strike_min /
// strike_max, BasketAsset::localVolStrikeRange): the surface stays global in
// strike (minStrike 0, maxStrike QL_MAX_REAL, every Black vol read
// unchanged) and the shared local vol holds the edge value beyond the range
// exactly as for a grid. Without the range the clamp is a no-op and a wing
// with butterfly arbitrage fails beyond the quotes.
TEST(McCoreTest, SviQuotedStrikeRangeClampsTheLocalVol) {
    McMarket m;
    const Real S = 100.0, r = 0.03, q = 0.01;
    const std::vector<Date> expiries = {m.plusDays(365)};
    std::vector<quantra::SviSliceParams> params(1);
    params[0].forward = S * std::exp((r - q) * 1.0);
    // A steep put wing (left slope b (1 - rho) = 1.52): the local variance
    // is negative between 30 and 40 (Durrleman's g < 0), positive on the
    // quoted range 60 .. 115.
    params[0].a = 0.01;
    params[0].b = 0.8;
    params[0].sigma = 0.3;
    params[0].rho = -0.9;
    params[0].m = -0.2;
    auto surface =
        quantra::makeSviSurface(m.valuation, m.cal, QuantLib::Unadjusted, m.dc, expiries, params);
    EXPECT_EQ(surface->minStrike(), 0.0);
    EXPECT_EQ(surface->maxStrike(), QL_MAX_REAL);
    const Handle<QuantLib::BlackVolTermStructure> vol(surface);

    auto open = mc::MakeBasketAsset("O", m.spot(S), m.flat(q), m.flat(r), vol);
    auto edged = open;
    edged.localVolStrikeRange = std::make_pair(60.0, 115.0);
    mc::LocalVolCache cache;
    cache.attach(open);
    cache.attach(edged);
    EXPECT_EQ(cache.size(), 2u);
    QuantLib::LocalVolSurface plain(vol, open.riskFree, open.dividend, open.spot);
    // Far down the put wing the raw SVI local variance is negative.
    EXPECT_THROW(plain.localVol(0.5, 35.0, true), std::exception);
    EXPECT_THROW(open.localVol->localVol(0.5, 35.0, true), std::exception);
    const Real lo = 60.0 * std::exp(mc::EdgeClampedLocalVol::kEdgeMargin);
    const Real hi = 115.0 * std::exp(-mc::EdgeClampedLocalVol::kEdgeMargin);
    EXPECT_GT(plain.localVol(0.5, lo, true), 0.0);
    EXPECT_EQ(edged.localVol->localVol(0.5, 35.0, true), plain.localVol(0.5, lo, true));
    EXPECT_EQ(edged.localVol->localVol(0.5, 400.0, true), plain.localVol(0.5, hi, true));
    EXPECT_EQ(edged.localVol->localVol(0.5, 100.0, true), plain.localVol(0.5, 100.0, true));

    auto empty = open;
    empty.localVolStrikeRange = std::make_pair(115.0, 60.0);
    EXPECT_THROW(cache.attach(empty), std::exception);
}

// The local vol floor (MonteCarloSpec.local_vol_floor): on an
// arbitrage-free surface, where the floor does not bind, the floored local
// vol is QuantLib's LocalVolSurface to the bit at every read (the Dupire
// formula is computed in EdgeClampedLocalVol step by step as QuantLib does);
// on a surface whose total variance decreases between two expiries, a read
// QuantLib refuses returns the floor and is counted.
TEST(McCoreTest, LocalVolFloorIsBitIdenticalWhereItDoesNotBindAndCountsWhereItDoes) {
    McMarket m;
    const Real S = 100.0, r = 0.03, q = 0.01;
    const std::vector<Date> expiries = {m.plusDays(91), m.plusDays(182), m.plusDays(365)};
    auto sviSurface = [&](const std::vector<Real>& atm) {
        std::vector<quantra::SviSliceParams> params;
        for (std::size_t i = 0; i < expiries.size(); ++i) {
            const Real T = m.dc.yearFraction(m.valuation, expiries[i]);
            // SSVI power law (eta 1, gamma 1/2), rho -0.6: arbitrage-free.
            const Real theta = atm[i] * atm[i] * T, phi = 1.0 / std::sqrt(theta), rho = -0.6;
            quantra::SviSliceParams p;
            p.forward = S * std::exp((r - q) * T);
            p.a = theta * (1.0 - rho * rho) / 2.0;
            p.b = theta * phi / 2.0;
            p.sigma = std::sqrt(1.0 - rho * rho) / phi;
            p.rho = rho;
            p.m = -rho / phi;
            params.push_back(p);
        }
        auto s = quantra::makeSviSurface(
            m.valuation, m.cal, QuantLib::Unadjusted, m.dc, expiries, params);
        s->enableExtrapolation();
        return Handle<QuantLib::BlackVolTermStructure>(s);
    };

    const auto good = sviSurface({0.22, 0.21, 0.20});
    auto plainAsset = mc::MakeBasketAsset("A", m.spot(S), m.flat(q), m.flat(r), good);
    auto flooredAsset = plainAsset;
    flooredAsset.localVolFloor = 1e-4;
    mc::LocalVolCache cache;
    cache.attach(plainAsset);
    cache.attach(flooredAsset);
    EXPECT_EQ(cache.size(), 2u);
    const auto* floored =
        dynamic_cast<const mc::EdgeClampedLocalVol*>(flooredAsset.localVol.currentLink().get());
    ASSERT_NE(floored, nullptr);
    QuantLib::LocalVolSurface ql(good, plainAsset.riskFree, plainAsset.dividend, plainAsset.spot);
    Size compared = 0;
    for (Real t : {0.0, 1e-5, 0.05, 0.2493, 0.25, 0.4, 0.7, 0.9999, 1.0, 1.5}) {
        for (Real K = 40.0; K <= 200.0; K *= 1.05) {
            const Real expected = ql.localVol(t, K, true);
            EXPECT_EQ(flooredAsset.localVol->localVol(t, K, true), expected)
                << "t " << t << " K " << K;
            EXPECT_EQ(floored->dupire(t, K), expected) << "t " << t << " K " << K;
            EXPECT_EQ(plainAsset.localVol->localVol(t, K, true), expected);
            ++compared;
        }
    }
    EXPECT_GT(compared, 300u);
    EXPECT_EQ(floored->reads(), compared);
    EXPECT_EQ(floored->floored(), 0u);
    EXPECT_EQ(floored->refusals(), 0u);
    floored->resetCounts();
    EXPECT_EQ(floored->reads(), 0u);

    // The six-month slice above the one-year one at the money: total
    // variance decreases in time there. QuantLib refuses; the floor holds.
    const auto bad = sviSurface({0.22, 0.30, 0.20});
    auto badPlain = mc::MakeBasketAsset("B", m.spot(S), m.flat(q), m.flat(r), bad);
    auto badFloored = badPlain;
    badFloored.localVolFloor = 0.05;
    cache.attach(badPlain);
    cache.attach(badFloored);
    const Real t = 0.75;
    EXPECT_THROW(badPlain.localVol->localVol(t, 100.0, true), std::exception);
    EXPECT_EQ(badFloored.localVol->localVol(t, 100.0, true), 0.05);
    const auto* bf =
        dynamic_cast<const mc::EdgeClampedLocalVol*>(badFloored.localVol.currentLink().get());
    ASSERT_NE(bf, nullptr);
    EXPECT_TRUE(std::isnan(bf->dupire(t, 100.0)));
    EXPECT_EQ(bf->reads(), 1u);
    EXPECT_EQ(bf->floored(), 1u);
    EXPECT_EQ(bf->refusals(), 1u);
    // Before the six-month expiry the surface is fine: no floor.
    EXPECT_EQ(
        badFloored.localVol->localVol(0.1, 100.0, true),
        QuantLib::LocalVolSurface(bad, badPlain.riskFree, badPlain.dividend, badPlain.spot)
            .localVol(0.1, 100.0, true));
    EXPECT_EQ(bf->reads(), 2u);
    EXPECT_EQ(bf->floored(), 1u);

    // Through a simulation: the floored basket prices, the plain one throws.
    const auto grid = mc::BuildSimulationGrid(m.valuation, {expiries.back()}, Size(52));
    const mc::PathFunctor terminal = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = path[0].back();
    };
    EXPECT_THROW(
        mc::RunPaths(
            mc::BasketModel::build({badPlain}, identity(1)), grid.grid,
            config(512, kSobol, true, true), 1, terminal),
        std::exception);
    bf->resetCounts();
    const auto res = mc::RunPaths(
        mc::BasketModel::build({badFloored}, identity(1)), grid.grid,
        config(512, kSobol, true, true), 1, terminal);
    EXPECT_GT(res.mean[0], 0.0);
    EXPECT_GT(bf->floored(), 0u);
    EXPECT_GT(bf->refusals(), 0u);
    // QuantLib's Euler step reads the local vol for the drift and for the
    // diffusion: two reads per path and step.
    EXPECT_EQ(bf->reads(), 2u * 512u * (grid.size() - 1));
    std::cout << "  floored fraction " << static_cast<double>(bf->floored()) / bf->reads()
              << ", refusals " << bf->refusals() << std::endl;
}

// Per-expiry strike bands (BlackVolSpec local_vol_strike_min / _max,
// SviVolSpec local_vol_strike_range PerExpiry): at time t the level is
// clamped to the band of the first expiry at or after t (the last band
// beyond the last expiry), intersected with the neighbouring band within
// 2e-4 years of an expiry; inside the band the value is QuantLib's.
TEST(McCoreTest, PerExpiryStrikeBandsClampTheLocalVolByTime) {
    McMarket m;
    const Real S = 100.0, r = 0.03, q = 0.01;
    const std::vector<Date> expiries = {m.plusDays(182), m.plusDays(365)};
    std::vector<quantra::SviSliceParams> params;
    for (std::size_t i = 0; i < expiries.size(); ++i) {
        const Real T = m.dc.yearFraction(m.valuation, expiries[i]);
        quantra::SviSliceParams p;
        p.forward = S * std::exp((r - q) * T);
        p.a = 0.04 * T * 0.5;
        p.b = 0.04 * T;
        p.sigma = 0.3;
        p.rho = -0.4;
        p.m = 0.0;
        params.push_back(p);
    }
    auto surface =
        quantra::makeSviSurface(m.valuation, m.cal, QuantLib::Unadjusted, m.dc, expiries, params);
    const Handle<QuantLib::BlackVolTermStructure> vol(surface);
    auto asset = mc::MakeBasketAsset("A", m.spot(S), m.flat(q), m.flat(r), vol);
    asset.localVolStrikeBands = {{0.5, 80.0, 120.0}, {1.0, 60.0, 150.0}};
    mc::LocalVolCache cache;
    cache.attach(asset);
    const auto* clamped =
        dynamic_cast<const mc::EdgeClampedLocalVol*>(asset.localVol.currentLink().get());
    ASSERT_NE(clamped, nullptr);
    const Real e = std::exp(mc::EdgeClampedLocalVol::kEdgeMargin);
    EXPECT_EQ(clamped->clampedLevel(50.0, 0.2), 80.0 * e);
    EXPECT_EQ(clamped->clampedLevel(50.0, 0.5), 80.0 * e);
    EXPECT_EQ(clamped->clampedLevel(50.0, 0.7), 60.0 * e);
    EXPECT_EQ(
        clamped->clampedLevel(500.0, 0.7), 150.0 * std::exp(-mc::EdgeClampedLocalVol::kEdgeMargin));
    EXPECT_EQ(
        clamped->clampedLevel(500.0, 3.0), 150.0 * std::exp(-mc::EdgeClampedLocalVol::kEdgeMargin));
    // Within the stencil window of the first expiry both bands hold.
    EXPECT_EQ(clamped->clampedLevel(50.0, 0.5 + 1e-4), 80.0 * e);
    EXPECT_EQ(
        clamped->clampedLevel(500.0, 0.5 - 1e-4),
        120.0 * std::exp(-mc::EdgeClampedLocalVol::kEdgeMargin));
    EXPECT_EQ(clamped->clampedLevel(50.0, 0.5 + 1e-3), 60.0 * e);
    EXPECT_EQ(clamped->clampedLevel(100.0, 0.7), 100.0);
    QuantLib::LocalVolSurface ql(vol, asset.riskFree, asset.dividend, asset.spot);
    EXPECT_EQ(asset.localVol->localVol(0.3, 70.0, true), ql.localVol(0.3, 80.0 * e, true));
    EXPECT_EQ(asset.localVol->localVol(0.8, 70.0, true), ql.localVol(0.8, 70.0, true));
    EXPECT_EQ(asset.localVol->localVol(1.5, 70.0, true), ql.localVol(1.5, 70.0, true));
    auto other = asset;
    other.localVolStrikeBands = {{0.5, 80.0, 120.0}};
    cache.attach(other);
    EXPECT_EQ(cache.size(), 2u);
}

TEST(McCoreTest, TimeGridMandatoryOnlyAndRefined) {
    McMarket m;
    const Date d1 = m.plusDays(182), d2 = m.plusDays(365);

    const auto plain = mc::BuildSimulationGrid(m.valuation, {d1, d2, d2}, std::nullopt);
    ASSERT_EQ(plain.size(), 3u);
    EXPECT_DOUBLE_EQ(plain.grid[0], 0.0);
    EXPECT_DOUBLE_EQ(plain.grid[1], 182.0 / 365.0);
    EXPECT_DOUBLE_EQ(plain.grid[2], 1.0);
    EXPECT_EQ(plain.indexOf(d1), 1u);
    EXPECT_EQ(plain.indexOf(d2), 2u);
    ASSERT_EQ(plain.mandatoryIndices.size(), 3u);
    EXPECT_EQ(plain.mandatoryIndices[2], 2u);
    expectInvalidArgument(
        [&] { plain.indexOf(m.plusDays(200)); }, {"is not a mandatory date of the grid"});

    const auto withValuation =
        mc::BuildSimulationGrid(m.valuation, {m.valuation, d2}, std::nullopt);
    ASSERT_EQ(withValuation.size(), 2u);
    EXPECT_EQ(withValuation.indexOf(m.valuation), 0u);
    EXPECT_EQ(withValuation.indexOf(d2), 1u);

    // Refined: ceil(0.4986 * 12) = 6 and ceil(0.5014 * 12) = 7 steps.
    const auto monthly = mc::BuildSimulationGrid(m.valuation, {d1, d2}, Size(12));
    ASSERT_EQ(monthly.size(), 14u);
    EXPECT_EQ(monthly.indexOf(d1), 6u);
    EXPECT_EQ(monthly.indexOf(d2), 13u);
    for (Size i = 1; i < monthly.size(); ++i) {
        EXPECT_LE(monthly.grid[i] - monthly.grid[i - 1], 1.0 / 12.0 + 1e-12);
        EXPECT_GT(monthly.grid[i], monthly.grid[i - 1]);
    }
    EXPECT_DOUBLE_EQ(monthly.grid[6], 182.0 / 365.0);
    EXPECT_DOUBLE_EQ(monthly.grid[13], 1.0);

    // 110 days at 4 steps/year: 1.2 steps -> 2 steps of 0.15 (QuantLib's
    // nearest-integer rule would give one step of 0.30 > 0.25).
    const auto quarterly = mc::BuildSimulationGrid(m.valuation, {m.plusDays(110)}, Size(4));
    ASSERT_EQ(quarterly.size(), 3u);
    EXPECT_LE(quarterly.grid[1] - quarterly.grid[0], 0.25);
    EXPECT_LE(quarterly.grid[2] - quarterly.grid[1], 0.25);

    expectInvalidArgument(
        [&] { mc::BuildSimulationGrid(m.valuation, {}, std::nullopt); },
        {"at least one mandatory date is required"});
    expectInvalidArgument(
        [&] { mc::BuildSimulationGrid(m.valuation, {d2, d1}, std::nullopt); },
        {"mandatory dates must be sorted"});
    expectInvalidArgument(
        [&] { mc::BuildSimulationGrid(m.valuation, {m.valuation - 1}, std::nullopt); },
        {"is before the valuation date"});
    expectInvalidArgument(
        [&] { mc::BuildSimulationGrid(m.valuation, {m.valuation}, std::nullopt); },
        {"at least one mandatory date after the valuation date"});
    expectInvalidArgument(
        [&] { mc::BuildSimulationGrid(m.valuation, {d2}, Size(0)); },
        {"steps_per_year must be > 0"});
}

// 400 contract of the basket model and the path engine.
TEST(McCoreTest, RejectsBadInputs) {
    McMarket m;
    const auto riskFree = m.flat(0.03);
    const auto a1 =
        mc::MakeBasketAsset("A1", m.spot(100.0), m.flat(0.0), riskFree, m.constVol(0.2));
    const auto a2 = mc::MakeBasketAsset("A2", m.spot(50.0), m.flat(0.0), riskFree, m.constVol(0.3));

    expectInvalidArgument(
        [&] { mc::BasketModel::build({a1, a2}, identity(3)); },
        {"correlation matrix dimension 3 does not match the number of assets 2"});
    expectInvalidArgument(
        [&] { mc::BasketModel::build({a1, a2}, QuantLib::Matrix(2, 3, 0.0)); },
        {"correlation matrix must be square"});
    expectInvalidArgument(
        [&] { mc::BasketModel::build({a1, a1}, identity(2)); }, {"duplicate asset id: A1"});
    expectInvalidArgument(
        [&] { mc::BasketModel::build({}, identity(0)); }, {"at least one asset is required"});
    auto zeroSpot = a1;
    zeroSpot.spot = m.spot(0.0);
    expectInvalidArgument(
        [&] { mc::BasketModel::build({zeroSpot}, identity(1)); },
        {"spot must be positive for asset: A1"});
    auto wrongFlag = a1;
    wrongFlag.exactStepCapable = false;
    EXPECT_THROW(mc::BasketModel::build({wrongFlag}, identity(1)), QuantraError);

    const auto processes = mc::BasketModel::build({a1, a2}, correlation2(0.5));
    const auto grid = mc::BuildSimulationGrid(m.valuation, {m.plusDays(365)}, std::nullopt);
    const mc::PathFunctor noop = [](const QuantLib::MultiPath&, std::vector<Real>&) {};
    expectInvalidArgument(
        [&] { mc::RunPaths(processes, grid.grid, config(0, kSobol, false, true), 1, noop); },
        {"paths must be > 0"});
    expectInvalidArgument(
        [&] { mc::RunPaths(processes, grid.grid, config(7, kSobol, true, true), 1, noop); },
        {"paths must be even with antithetic variates, got 7"});
    expectInvalidArgument(
        [&] { mc::RunPaths(processes, grid.grid, config(8, kSobol, false, true), 0, noop); },
        {"at least one accumulator is required"});
    auto tooManySamples = config(8, kSobol, false, true);
    tooManySamples.samplePaths = 9;
    expectInvalidArgument(
        [&] { mc::RunPaths(processes, grid.grid, tooManySamples, 1, noop); },
        {"sample_paths (9) must be <= paths (8)"});
    EXPECT_THROW(
        mc::RunPaths(nullptr, grid.grid, config(8, kSobol, false, true), 1, noop), QuantraError);
}

// Interrupt check: the request's time budget stops a run inside its sample
// loop, and a check that does not stop it leaves the result unchanged.
namespace {

struct InterruptSetup {
    McMarket m;
    std::shared_ptr<QuantLib::StochasticProcessArray> processes;
    mc::SimulationGrid grid;
    Size idx = 0;

    InterruptSetup() {
        const auto asset =
            mc::MakeBasketAsset("SPX", m.spot(100.0), m.flat(0.02), m.flat(0.05), m.constVol(0.2));
        processes = mc::BasketModel::build({asset}, identity(1));
        grid = mc::BuildSimulationGrid(m.valuation, {m.plusDays(365)}, std::size_t{12});
        idx = grid.size() - 1;
    }
};

void expectIdentical(const mc::PathEngineResult& a, const mc::PathEngineResult& b) {
    ASSERT_EQ(a.mean.size(), b.mean.size());
    for (std::size_t k = 0; k < a.mean.size(); ++k) {
        EXPECT_EQ(a.mean[k], b.mean[k]); // bit for bit, not within a tolerance
        EXPECT_EQ(a.standardError[k], b.standardError[k]);
    }
    ASSERT_EQ(a.runningMeans.size(), b.runningMeans.size());
    for (std::size_t i = 0; i < a.runningMeans.size(); ++i) {
        EXPECT_EQ(a.runningMeans[i].means, b.runningMeans[i].means);
        EXPECT_EQ(a.runningMeans[i].standardErrors, b.runningMeans[i].standardErrors);
    }
}

} // namespace

TEST(McCoreTest, InterruptCheckThatDoesNotStopLeavesTheResultBitIdentical) {
    QuantLib::SavedSettings backup;
    InterruptSetup s;
    const mc::PathFunctor payoff = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        acc[0] = std::max(path[0][s.idx] - 100.0, 0.0);
        acc[1] = path[0][s.idx];
    };
    for (const auto& base :
         {config(5000, kSobol, true, true), config(5000, kPseudo, false, false)}) {
        const auto plain = mc::RunPaths(s.processes, s.grid.grid, base, 2, payoff);

        auto counted = base;
        std::size_t calls = 0;
        counted.interruptCheck = [&calls]() { ++calls; };
        expectIdentical(plain, mc::RunPaths(s.processes, s.grid.grid, counted, 2, payoff));
        const std::size_t samples = base.antithetic ? base.paths / 2 : base.paths;
        EXPECT_EQ(calls, (samples - 1) / counted.interruptEvery);

        // A real budget that has not run out.
        auto budgeted = base;
        const auto budget = quantra::RequestBudget::fromDeadlineAndCeiling(
            std::chrono::system_clock::time_point::max(), std::chrono::system_clock::now(), 600000);
        budgeted.interruptCheck = [&budget]() { budget.check(); };
        expectIdentical(plain, mc::RunPaths(s.processes, s.grid.grid, budgeted, 2, payoff));
    }
}

TEST(McCoreTest, InterruptCheckStopsTheRunWithinOneBatch) {
    QuantLib::SavedSettings backup;
    InterruptSetup s;
    std::size_t functorCalls = 0;
    const mc::PathFunctor payoff = [&](const QuantLib::MultiPath& path, std::vector<Real>& acc) {
        ++functorCalls;
        acc[0] = path[0][s.idx];
    };

    // A budget already over: the run stops at the first check, after one
    // batch of interruptEvery samples, with the budget's own error.
    auto cfg = config(1 << 16, kSobol, true, true);
    quantra::RequestBudget expired;
    expired.deadline = std::chrono::system_clock::now() - std::chrono::seconds(1);
    cfg.interruptCheck = [&expired]() { expired.check(); };
    EXPECT_THROW(mc::RunPaths(s.processes, s.grid.grid, cfg, 1, payoff), QuantraDeadlineExceeded);
    EXPECT_EQ(functorCalls, 2 * cfg.interruptEvery); // antithetic: two paths per sample

    // A check that stops on its third call: exactly three batches ran.
    functorCalls = 0;
    std::size_t checks = 0;
    cfg.antithetic = false;
    cfg.interruptEvery = 100;
    cfg.interruptCheck = [&checks]() {
        if (++checks == 3)
            QUANTRA_DEADLINE_EXCEEDED("request deadline exceeded during computation");
    };
    EXPECT_THROW(mc::RunPaths(s.processes, s.grid.grid, cfg, 1, payoff), QuantraDeadlineExceeded);
    EXPECT_EQ(functorCalls, 300u);
}

}} // namespace quantra::testing
