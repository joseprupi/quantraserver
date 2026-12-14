#include "basket_model.h"

#include "error.h"
#include "smile_slice_vol_surface.h"
#include "ssvi_vol_surface.h"

#include <ql/interestrate.hpp>
#include <ql/processes/blackscholesprocess.hpp>
#include <ql/termstructures/volatility/equityfx/blackconstantvol.hpp>
#include <ql/termstructures/volatility/equityfx/blackvariancecurve.hpp>
#include <ql/termstructures/volatility/equityfx/localvolsurface.hpp>

#include <algorithm>
#include <cmath>
#include <limits>
#include <set>
#include <sstream>

namespace quantra { namespace mc {

bool IsExactStepCapable(const QuantLib::Handle<QuantLib::BlackVolTermStructure>& vol) {
    if (vol.empty()) {
        QUANTRA_ERROR("basket model: Black vol handle must be linked");
    }
    // Mirrors GeneralizedBlackScholesProcess::localVolatility(): a
    // BlackConstantVol or a BlackVarianceCurve is strike-independent and gets
    // the exact lognormal step; anything else goes through LocalVolSurface.
    const auto& ts = vol.currentLink();
    if (std::dynamic_pointer_cast<QuantLib::BlackConstantVol>(ts)) {
        return true;
    }
    if (std::dynamic_pointer_cast<QuantLib::BlackVarianceCurve>(ts)) {
        return true;
    }
    return false;
}

BasketAsset MakeBasketAsset(
    const std::string& id,
    const QuantLib::Handle<QuantLib::Quote>& spot,
    const QuantLib::Handle<QuantLib::YieldTermStructure>& dividend,
    const QuantLib::Handle<QuantLib::YieldTermStructure>& riskFree,
    const QuantLib::Handle<QuantLib::BlackVolTermStructure>& vol) {
    BasketAsset asset;
    asset.id = id;
    asset.spot = spot;
    asset.dividend = dividend;
    asset.riskFree = riskFree;
    asset.vol = vol;
    asset.exactStepCapable = IsExactStepCapable(vol);
    return asset;
}

QuantoLocalVolProcess::QuantoLocalVolProcess(
    const QuantLib::Handle<QuantLib::Quote>& x0,
    const QuantLib::Handle<QuantLib::YieldTermStructure>& dividend,
    const QuantLib::Handle<QuantLib::YieldTermStructure>& riskFree,
    const QuantLib::Handle<QuantLib::BlackVolTermStructure>& blackVol,
    const QuantLib::Handle<QuantLib::LocalVolTermStructure>& localVol,
    QuantoDriftSpec quanto)
    : QuantLib::GeneralizedBlackScholesProcess(x0, dividend, riskFree, blackVol, localVol),
      quanto_(std::move(quanto)) {
    if (quanto_.fxVol.empty()) {
        QUANTRA_ERROR("basket model: the quanto drift needs a linked FX vol");
    }
    registerWith(quanto_.fxVol);
}

QuantLib::Volatility QuantoLocalVolProcess::fxVol(QuantLib::Time t) const {
    const QuantLib::Real v =
        quanto_.fxVol->blackForwardVariance(t, t + kForwardSpan, quanto_.fxLevel, true);
    return std::sqrt(v / kForwardSpan);
}

QuantLib::Real QuantoLocalVolProcess::drift(QuantLib::Time t, QuantLib::Real x) const {
    // GeneralizedBlackScholesProcess::drift (ql/processes/blackscholesprocess.cpp,
    // QuantLib 1.44) with the quanto term between the rates and the Ito
    // term; the local vol is read once.
    const QuantLib::Real sigma = diffusion(t, x);
    const QuantLib::Time t1 = t + kForwardSpan;
    return riskFreeRate()
               ->forwardRate(t, t1, QuantLib::Continuous, QuantLib::NoFrequency, true)
               .rate() -
           dividendYield()
               ->forwardRate(t, t1, QuantLib::Continuous, QuantLib::NoFrequency, true)
               .rate() -
           quanto_.rho * sigma * fxVol(t) - 0.5 * sigma * sigma;
}

EdgeClampedLocalVol::EdgeClampedLocalVol(
    std::shared_ptr<QuantLib::LocalVolTermStructure> inner,
    QuantLib::Real minStrike,
    QuantLib::Real maxStrike,
    QuantLib::Time maxTime)
    : QuantLib::LocalVolTermStructure(inner->businessDayConvention(), inner->dayCounter()),
      inner_(std::move(inner)), lower_(minStrike * std::exp(kEdgeMargin)),
      upper_(maxStrike * std::exp(-kEdgeMargin)), tMax_(QL_MAX_REAL),
      analyticInner_(dynamic_cast<const SsviLocalVol*>(inner_.get()) != nullptr) {
    if (maxTime != QuantLib::Null<QuantLib::Time>() && maxTime > 2.0 * kTimeMargin) {
        tMax_ = maxTime - kTimeMargin;
    }
    if (!(lower_ < upper_)) {
        // A strike range narrower than twice the margin (or unbounded on
        // one side only): no interior to clamp to, evaluate as is.
        lower_ = minStrike;
        upper_ = maxStrike;
    }
    registerWith(inner_);
}

EdgeClampedLocalVol::EdgeClampedLocalVol(
    std::shared_ptr<QuantLib::LocalVolTermStructure> inner,
    const std::vector<LocalVolStrikeBand>& bands,
    QuantLib::Time maxTime)
    : EdgeClampedLocalVol(
          std::move(inner),
          bands.empty() ? 0.0 : bands.front().minStrike,
          bands.empty() ? QL_MAX_REAL : bands.front().maxStrike,
          maxTime) {
    if (bands.empty()) {
        QUANTRA_ERROR("basket model: per-expiry local vol strike bands must not be empty");
    }
    for (std::size_t i = 0; i < bands.size(); ++i) {
        LocalVolStrikeBand b = bands[i];
        if (!(b.minStrike < b.maxStrike) || (i > 0 && !(b.time > bands[i - 1].time))) {
            QUANTRA_ERROR("basket model: invalid per-expiry local vol strike band");
        }
        const QuantLib::Real lo = b.minStrike * std::exp(kEdgeMargin);
        const QuantLib::Real hi = b.maxStrike * std::exp(-kEdgeMargin);
        if (lo < hi) {
            b.minStrike = lo;
            b.maxStrike = hi;
        }
        bands_.push_back(b);
    }
}

std::pair<QuantLib::Real, QuantLib::Real> EdgeClampedLocalVol::strikeBand(QuantLib::Time t) const {
    if (bands_.empty()) return {lower_, upper_};
    // The band of a time x on its own is the band of the first expiry at or
    // after x (the last band beyond the last expiry): the expiry closing the
    // interval x lies in. A read at t evaluates the Black variance at every
    // time within the stencil around it, so the band at t is the
    // intersection of the bands of every interval within kBandTimeWindow of
    // t: one band inside an interval, two around an expiry.
    const std::size_t n = bands_.size();
    auto bandOf = [&](QuantLib::Time x) {
        const auto it = std::lower_bound(
            bands_.begin(), bands_.end(), x,
            [](const LocalVolStrikeBand& b, QuantLib::Time v) { return b.time < v; });
        return std::min(static_cast<std::size_t>(it - bands_.begin()), n - 1);
    };
    const std::size_t from = bandOf(t - kBandTimeWindow), to = bandOf(t + kBandTimeWindow);
    QuantLib::Real lo = bands_[from].minStrike, hi = bands_[from].maxStrike;
    for (std::size_t i = from + 1; i <= to; ++i) {
        lo = std::max(lo, bands_[i].minStrike);
        hi = std::min(hi, bands_[i].maxStrike);
    }
    if (lo < hi) return {lo, hi};
    // Disjoint bands: the band of t itself.
    const auto& b = bands_[bandOf(t)];
    return {b.minStrike, b.maxStrike};
}

QuantLib::Real EdgeClampedLocalVol::clampedLevel(QuantLib::Real s, QuantLib::Time t) const {
    if (bands_.empty()) return std::min(std::max(s, lower_), upper_);
    const auto band = strikeBand(t);
    return std::min(std::max(s, band.first), band.second);
}

QuantLib::Time EdgeClampedLocalVol::clampedTime(QuantLib::Time t) const {
    return std::min(t, tMax_);
}

void EdgeClampedLocalVol::setFloor(
    QuantLib::Real floor,
    QuantLib::Handle<QuantLib::BlackVolTermStructure> black,
    QuantLib::Handle<QuantLib::YieldTermStructure> riskFree,
    QuantLib::Handle<QuantLib::YieldTermStructure> dividend,
    QuantLib::Handle<QuantLib::Quote> spot) {
    if (!(floor > 0.0) || black.empty() || riskFree.empty() || dividend.empty() || spot.empty()) {
        QUANTRA_ERROR("basket model: a local vol floor needs a floor > 0 and linked handles");
    }
    floor_ = floor;
    black_ = std::move(black);
    riskFree_ = std::move(riskFree);
    dividend_ = std::move(dividend);
    spot_ = std::move(spot);
}

QuantLib::Real EdgeClampedLocalVol::dupire(QuantLib::Time t, QuantLib::Real underlyingLevel) const {
    // QuantLib 1.44 LocalVolSurface::localVolImpl
    // (ql/termstructures/volatility/equityfx/localvolsurface.cpp), the same
    // reads and arithmetic in the same order; each QL_ENSURE returns NaN.
    using QuantLib::DiscountFactor;
    using QuantLib::Real;
    using QuantLib::Time;
    const Real nan = std::numeric_limits<Real>::quiet_NaN();
    if (analyticInner_) {
        // A closed-form local vol (eSSVI): its own value, NaN where it refuses.
        try {
            return inner_->localVol(t, underlyingLevel, true);
        } catch (const std::exception&) {
            return nan;
        }
    }
    DiscountFactor dr = riskFree_->discount(t, true);
    DiscountFactor dq = dividend_->discount(t, true);
    Real forwardValue = spot_->value() * dq / dr;

    // strike derivatives
    Real strike, y, dy, strikep, strikem;
    Real w, wp, wm, dwdy, d2wdy2;
    strike = underlyingLevel;
    y = std::log(strike / forwardValue);
    dy = ((std::fabs(y) > 0.001) ? Real(y * 0.0001) : 0.000001);
    strikep = strike * std::exp(dy);
    strikem = strike / std::exp(dy);
    w = black_->blackVariance(t, strike, true);
    wp = black_->blackVariance(t, strikep, true);
    wm = black_->blackVariance(t, strikem, true);
    dwdy = (wp - wm) / (2.0 * dy);
    d2wdy2 = (wp - 2.0 * w + wm) / (dy * dy);

    // time derivative
    Real dt, wpt, wmt, dwdt;
    if (t == 0.0) {
        dt = 0.0001;
        DiscountFactor drpt = riskFree_->discount(t + dt, true);
        DiscountFactor dqpt = dividend_->discount(t + dt, true);
        Real strikept = strike * dr * dqpt / (drpt * dq);

        wpt = black_->blackVariance(t + dt, strikept, true);
        if (!(wpt >= w)) return nan;
        dwdt = (wpt - w) / dt;
    } else {
        dt = std::min<Time>(0.0001, t / 2.0);
        DiscountFactor drpt = riskFree_->discount(t + dt, true);
        DiscountFactor drmt = riskFree_->discount(t - dt, true);
        DiscountFactor dqpt = dividend_->discount(t + dt, true);
        DiscountFactor dqmt = dividend_->discount(t - dt, true);

        Real strikept = strike * dr * dqpt / (drpt * dq);
        Real strikemt = strike * dr * dqmt / (drmt * dq);

        wpt = black_->blackVariance(t + dt, strikept, true);
        wmt = black_->blackVariance(t - dt, strikemt, true);

        if (!(wpt >= w)) return nan;
        if (!(w >= wmt)) return nan;

        dwdt = (wpt - wmt) / (2.0 * dt);
    }

    if (dwdy == 0.0 && d2wdy2 == 0.0) { // avoid /w where w might be 0.0
        return std::sqrt(dwdt);
    } else {
        Real den1 = 1.0 - y / w * dwdy;
        Real den2 = 0.25 * (-0.25 - 1.0 / w + y * y / w / w) * dwdy * dwdy;
        Real den3 = 0.5 * d2wdy2;
        Real den = den1 + den2 + den3;
        Real result = dwdt / den;

        if (!(result >= 0.0)) return nan;

        return std::sqrt(result);
    }
}

QuantLib::Volatility EdgeClampedLocalVol::localVolImpl(QuantLib::Time t, QuantLib::Real s) const {
    // The strike band is the one in force at the time actually read.
    const QuantLib::Time tc = clampedTime(t);
    if (!floor_) return inner_->localVol(tc, clampedLevel(s, tc), true);
    ++reads_;
    QuantLib::Real v;
    try {
        v = dupire(tc, clampedLevel(s, tc));
    } catch (const std::exception&) {
        v = std::numeric_limits<QuantLib::Real>::quiet_NaN();
    }
    if (std::isnan(v)) {
        ++refusals_;
        ++floored_;
        return *floor_;
    }
    if (v < *floor_) {
        ++floored_;
        return *floor_;
    }
    return v;
}

void LocalVolCache::attach(BasketAsset& asset) {
    if (asset.exactStepCapable) {
        return;
    }
    if (asset.spot.empty() || asset.dividend.empty() || asset.riskFree.empty() ||
        asset.vol.empty()) {
        QUANTRA_ERROR(
            "basket model: every spot, curve and vol handle must be linked for asset: " + asset.id);
    }
    const QuantLib::Real minStrike =
        asset.localVolStrikeRange ? asset.localVolStrikeRange->first : asset.vol->minStrike();
    const QuantLib::Real maxStrike =
        asset.localVolStrikeRange ? asset.localVolStrikeRange->second : asset.vol->maxStrike();
    if (!(minStrike < maxStrike)) {
        QUANTRA_ERROR("basket model: empty local vol strike range for asset: " + asset.id);
    }
    std::vector<QuantLib::Real> bandKey;
    for (const auto& b : asset.localVolStrikeBands) {
        bandKey.push_back(b.time);
        bandKey.push_back(b.minStrike);
        bandKey.push_back(b.maxStrike);
    }
    const Key key{
        asset.vol.currentLink().get(),
        asset.spot.currentLink().get(),
        asset.dividend.currentLink().get(),
        asset.riskFree.currentLink().get(),
        static_cast<int>(asset.localVolTime),
        minStrike,
        maxStrike,
        bandKey,
        asset.localVolFloor ? *asset.localVolFloor : 0.0};
    auto it = cache_.find(key);
    if (it == cache_.end()) {
        // The very object GeneralizedBlackScholesProcess::localVolatility()
        // would build (ql/processes/blackscholesprocess.cpp): LocalVolSurface
        // on the Black vol, the risk-free and dividend curves and the spot;
        // read at the level clamped to the interior of the strike grid and,
        // with FlatLocalVol, at the time clamped below the last expiry.
        //
        // An eSSVI surface has a closed-form local vol (SsviLocalVol: the analytic Dupire
        // formula of its slices, drift-corrected for this process's forward), used in place
        // of the finite-difference LocalVolSurface; the clamps and the floor apply to it the
        // same way. Its last expiry is the last slice (the surface itself has no maxDate).
        std::shared_ptr<QuantLib::LocalVolTermStructure> inner;
        QuantLib::Time lastTime;
        // A forward-moneyness smile surface is differentiated against the
        // process forward's shape between its expiries (the slices stay
        // where they were written; src/market/smile_slice_vol_surface.h,
        // localVolReadingSurface); any other surface as is.
        const QuantLib::Handle<QuantLib::BlackVolTermStructure> readVol(
            localVolReadingSurface(asset.vol.currentLink(), asset.dividend, asset.riskFree));
        if (const auto ssviVol = std::dynamic_pointer_cast<SsviBlackVol>(asset.vol.currentLink())) {
            inner =
                std::make_shared<SsviLocalVol>(ssviVol, asset.spot, asset.dividend, asset.riskFree);
            lastTime = ssviVol->lastSliceTime();
        } else {
            inner = std::make_shared<QuantLib::LocalVolSurface>(
                readVol, asset.riskFree, asset.dividend, asset.spot);
            lastTime = asset.vol->maxTime();
        }
        const QuantLib::Time maxTime = asset.localVolTime == LocalVolTimeExtrapolation::FlatLocalVol
                                           ? lastTime
                                           : QuantLib::Null<QuantLib::Time>();
        auto clamped =
            asset.localVolStrikeBands.empty()
                ? std::make_shared<EdgeClampedLocalVol>(inner, minStrike, maxStrike, maxTime)
                : std::make_shared<EdgeClampedLocalVol>(inner, asset.localVolStrikeBands, maxTime);
        if (asset.localVolFloor) {
            clamped->setFloor(
                *asset.localVolFloor, readVol, asset.riskFree, asset.dividend, asset.spot);
        }
        it = cache_.emplace(key, QuantLib::Handle<QuantLib::LocalVolTermStructure>(clamped)).first;
    }
    asset.localVol = it->second;
}

bool BasketModel::allExactStepCapable(const std::vector<BasketAsset>& assets) {
    for (const auto& a : assets) {
        if (!a.exactStepCapable) {
            return false;
        }
    }
    return true;
}

LognormalBasket::LognormalBasket(
    std::vector<BasketAsset> assets,
    const std::vector<std::shared_ptr<QuantLib::StochasticProcess1D>>& processes,
    const QuantLib::Matrix& correlation)
    : QuantLib::StochasticProcessArray(processes, correlation), assets_(std::move(assets)),
      exactStep_(BasketModel::allExactStepCapable(assets_)) {}

LognormalStepTable LognormalBasket::stepTable(const QuantLib::TimeGrid& grid) const {
    if (!exactStep_) {
        QUANTRA_ERROR("basket model: the exact-step table needs every asset exact-step capable");
    }
    if (grid.size() < 2) {
        QUANTRA_ERROR("basket model: the exact-step table needs a grid with at least one step");
    }
    using QuantLib::Continuous;
    using QuantLib::NoFrequency;
    using QuantLib::Real;
    using QuantLib::Size;
    using QuantLib::Time;

    LognormalStepTable table;
    table.assets = assets_.size();
    table.steps = grid.size() - 1;
    table.drift.assign(table.assets * table.steps, 0.0);
    table.stdDev.assign(table.assets * table.steps, 0.0);
    // The matrix StochasticProcessArray correlates the draws with (its
    // constructor's pseudoSqrt(correlation, SalvagingAlgorithm::Spectral)).
    table.sqrtCorrelation = sqrtCorrelation_;
    table.x0.reserve(table.assets);
    for (const auto& a : assets_) {
        table.x0.push_back(a.spot->value());
    }
    for (Size s = 0; s < table.steps; ++s) {
        // MultiPathGenerator::next passes t0 = grid[s] and dt = grid.dt(s) to
        // evolve, which reads the term structures at t0 and t0 + dt (not at
        // grid[s + 1], which can differ in the last bit).
        const Time t0 = grid[s];
        const Time dt = grid.dt(s);
        for (Size k = 0; k < table.assets; ++k) {
            const auto& a = assets_[k];
            // Same reads, same expression, same order as
            // GeneralizedBlackScholesProcess::evolve for a strike-independent
            // vol (ql/processes/blackscholesprocess.cpp, QuantLib 1.44).
            const Real var = a.vol->blackVariance(t0 + dt, 0.01) - a.vol->blackVariance(t0, 0.01);
            const Real drift =
                (a.riskFree->forwardRate(t0, t0 + dt, Continuous, NoFrequency, true).rate() -
                 a.dividend->forwardRate(t0, t0 + dt, Continuous, NoFrequency, true).rate()) *
                    dt -
                0.5 * var;
            table.drift[s * table.assets + k] = drift;
            table.stdDev[s * table.assets + k] = std::sqrt(var);
        }
    }
    return table;
}

std::shared_ptr<LognormalBasket> BasketModel::build(
    const std::vector<BasketAsset>& assets, const QuantLib::Matrix& correlation) {
    if (assets.empty()) {
        QUANTRA_INVALID_ARGUMENT("basket model: at least one asset is required");
    }
    if (correlation.rows() != correlation.columns()) {
        std::ostringstream msg;
        msg << "basket model: correlation matrix must be square, got " << correlation.rows() << "x"
            << correlation.columns();
        QUANTRA_INVALID_ARGUMENT(msg.str());
    }
    if (correlation.rows() != assets.size()) {
        std::ostringstream msg;
        msg << "basket model: correlation matrix dimension " << correlation.rows()
            << " does not match the number of assets " << assets.size();
        QUANTRA_INVALID_ARGUMENT(msg.str());
    }

    std::set<std::string> ids;
    std::vector<std::shared_ptr<QuantLib::StochasticProcess1D>> processes;
    processes.reserve(assets.size());
    for (const auto& a : assets) {
        if (!ids.insert(a.id).second) {
            QUANTRA_INVALID_ARGUMENT("basket model: duplicate asset id: " + a.id);
        }
        if (a.spot.empty() || a.dividend.empty() || a.riskFree.empty() || a.vol.empty()) {
            QUANTRA_ERROR(
                "basket model: every spot, curve and vol handle must be linked for asset: " + a.id);
        }
        if (!(a.spot->value() > 0.0)) {
            QUANTRA_INVALID_ARGUMENT("basket model: spot must be positive for asset: " + a.id);
        }
        if (a.exactStepCapable != IsExactStepCapable(a.vol)) {
            QUANTRA_ERROR(
                "basket model: exactStepCapable does not match the vol type for asset: " + a.id);
        }
        if (a.quantoDrift) {
            // A quanto local-vol asset: its own curves, the quanto term on
            // the local vol at the simulated level.
            if (a.exactStepCapable || a.localVol.empty()) {
                QUANTRA_ERROR(
                    "basket model: a quanto drift needs a local-vol asset with its local vol "
                    "attached: " +
                    a.id);
            }
            processes.push_back(
                std::make_shared<QuantoLocalVolProcess>(
                    a.spot, a.dividend, a.riskFree, a.vol, a.localVol, *a.quantoDrift));
        } else if (a.localVol.empty()) {
            processes.push_back(
                std::make_shared<QuantLib::GeneralizedBlackScholesProcess>(
                    a.spot, a.dividend, a.riskFree, a.vol));
        } else {
            if (a.exactStepCapable) {
                QUANTRA_ERROR("basket model: a shared local vol on an exact-step asset: " + a.id);
            }
            // QuantLib's external-local-vol process: the same Euler step on
            // the same LocalVolSurface arithmetic as the lazily derived one.
            processes.push_back(
                std::make_shared<QuantLib::GeneralizedBlackScholesProcess>(
                    a.spot, a.dividend, a.riskFree, a.vol, a.localVol));
        }
    }
    return std::make_shared<LognormalBasket>(assets, processes, correlation);
}

}} // namespace quantra::mc
