#include "path_engine.h"

#include "basket_model.h"
#include "error.h"

#include <ql/math/randomnumbers/burley2020sobolrsg.hpp>
#include <ql/math/randomnumbers/inversecumulativersg.hpp>
#include <ql/math/randomnumbers/rngtraits.hpp>
#include <ql/math/randomnumbers/sobolbrownianbridgersg.hpp>
#include <ql/math/randomnumbers/sobolrsg.hpp>
#include <ql/methods/montecarlo/multipathgenerator.hpp>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <memory>
#include <sstream>
#include <utility>

namespace quantra { namespace mc {

namespace {

using SobolBridgeGenerator = QuantLib::SobolBrownianBridgeRsg;
using SobolGenerator =
    QuantLib::InverseCumulativeRsg<QuantLib::SobolRsg, QuantLib::InverseCumulativeNormal>;
using PseudoRandomGenerator = QuantLib::PseudoRandom::rsg_type;
using ScrambledBridgeGenerator = QuantLib::Burley2020SobolBrownianBridgeRsg;
using ScrambledGenerator =
    QuantLib::InverseCumulativeRsg<QuantLib::Burley2020SobolRsg, QuantLib::InverseCumulativeNormal>;

std::uint64_t splitmix64(std::uint64_t x) {
    std::uint64_t z = x + 0x9E3779B97F4A7C15ULL;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

std::vector<std::vector<QuantLib::Real>> copyPath(const QuantLib::MultiPath& path) {
    std::vector<std::vector<QuantLib::Real>> out(path.assetNumber());
    for (QuantLib::Size j = 0; j < path.assetNumber(); ++j) {
        const auto& p = path[j];
        out[j].assign(p.begin(), p.end());
    }
    return out;
}

// Path source of the exact-step table (basket_model.h): the same Gaussian
// sequence generator as MultiPathGenerator<GSG> would consume, the same
// time-major reading of the draws, the same correlation matrix, and the step
// formula of GeneralizedBlackScholesProcess::evolve in the same order of
// operations, so that every level equals MultiPathGenerator's bit for bit
// (tests/parity/mc_core_test.cpp). The antithetic path negates the draws, as
// MultiPathGenerator::antithetic() does; negation commutes exactly with the
// correlation product.
template <class GSG> class TableStepper {
public:
    TableStepper(LognormalStepTable table, const QuantLib::TimeGrid& grid, GSG generator)
        : table_(std::move(table)), generator_(std::move(generator)), path_(table_.assets, grid) {}

    const QuantLib::MultiPath& next() { return step(generator_.nextSequence().value, false); }
    const QuantLib::MultiPath& antithetic() { return step(generator_.lastSequence().value, true); }

private:
    const QuantLib::MultiPath& step(const std::vector<QuantLib::Real>& draws, bool negate) {
        const QuantLib::Size n = table_.assets;
        for (QuantLib::Size k = 0; k < n; ++k) {
            path_[k].front() = table_.x0[k];
        }
        for (QuantLib::Size s = 0; s < table_.steps; ++s) {
            const QuantLib::Real* w = draws.data() + s * n;
            const QuantLib::Real* drift = table_.drift.data() + s * n;
            const QuantLib::Real* stdDev = table_.stdDev.data() + s * n;
            for (QuantLib::Size i = 0; i < n; ++i) {
                // Matrix * Array in QuantLib is std::inner_product(w, w + n,
                // row(i), 0.0): the sum runs over j from 0.0 as w[j] * c[i][j].
                QuantLib::Real z = 0.0;
                const QuantLib::Real* row = table_.sqrtCorrelation.row_begin(i);
                for (QuantLib::Size j = 0; j < n; ++j) {
                    z = z + w[j] * row[j];
                }
                if (negate) {
                    z = -z;
                }
                QuantLib::Path& p = path_[i];
                p[s + 1] = p[s] * std::exp(stdDev[i] * z + drift[i]);
            }
        }
        return path_;
    }

    LognormalStepTable table_;
    GSG generator_;
    QuantLib::MultiPath path_;
};

// QuantLib's own path source (local-vol baskets, or any process array that is
// not a LognormalBasket).
template <class GSG> class QuantLibStepper {
public:
    QuantLibStepper(
        const std::shared_ptr<QuantLib::StochasticProcessArray>& processes,
        const QuantLib::TimeGrid& grid,
        GSG generator)
        : generator_(processes, grid, std::move(generator), false) {}

    const QuantLib::MultiPath& next() { return generator_.next().value; }
    const QuantLib::MultiPath& antithetic() { return generator_.antithetic().value; }

private:
    QuantLib::MultiPathGenerator<GSG> generator_;
};

// One run of `config.paths` paths, replicate by replicate: `makeStepper(r)`
// gives the path source of replicate r (one replicate unless
// SobolScrambled). With one replicate the sample of the statistics is the
// path (the antithetic pair); with several it is the replicate mean.
template <class StepperFactory>
PathEngineResult reduce(
    const StepperFactory& makeStepper,
    QuantLib::Size replicates,
    const PathEngineConfig& config,
    QuantLib::Size nAccumulators,
    const PathFunctor& functor) {
    const QuantLib::Size samples = config.antithetic ? config.paths / 2 : config.paths;
    const QuantLib::Size perReplicate = samples / replicates;
    // Units of the statistics: samples, or replicates.
    const QuantLib::Size units = replicates == 1 ? samples : replicates;
    const QuantLib::Size unitSamples = replicates == 1 ? 1 : perReplicate;
    const QuantLib::Size quarter = units / 4;
    const QuantLib::Size half = units / 2;
    const QuantLib::Size threeQuarters = (3 * units) / 4;

    PathEngineResult result;
    result.paths = config.paths;
    result.samples = samples;
    result.replicates = replicates;
    result.samplePaths.reserve(config.samplePaths);

    std::vector<QuantLib::Real> sum(nAccumulators, 0.0);
    std::vector<QuantLib::Real> sumSq(nAccumulators, 0.0);
    std::vector<QuantLib::Real> replicateSum(nAccumulators, 0.0);
    std::vector<QuantLib::Real> acc(nAccumulators, 0.0);
    std::vector<QuantLib::Real> accAntithetic(nAccumulators, 0.0);

    QuantLib::Size simulated = 0;
    auto maybeRecordRunningMean = [&](QuantLib::Size done, QuantLib::Size at, double fraction) {
        if (done != at || at == 0) {
            return;
        }
        if (!result.runningMeans.empty() &&
            result.runningMeans.back().samples == at * unitSamples) {
            return;
        }
        RunningMean rm;
        rm.fraction = fraction;
        rm.samples = at * unitSamples;
        rm.means.resize(nAccumulators);
        rm.standardErrors.resize(nAccumulators);
        const auto n = static_cast<QuantLib::Real>(at);
        for (QuantLib::Size k = 0; k < nAccumulators; ++k) {
            const QuantLib::Real mean = sum[k] / n;
            rm.means[k] = mean;
            if (at < 2) {
                rm.standardErrors[k] = std::numeric_limits<QuantLib::Real>::quiet_NaN();
            } else {
                QuantLib::Real variance = (sumSq[k] - n * mean * mean) / (n - 1.0);
                if (variance < 0.0) variance = 0.0;
                rm.standardErrors[k] = std::sqrt(variance / n);
            }
        }
        result.runningMeans.push_back(std::move(rm));
    };

    const QuantLib::Size interruptEvery = std::max<QuantLib::Size>(config.interruptEvery, 1);
    QuantLib::Size sampleIndex = 0;
    for (QuantLib::Size r = 0; r < replicates; ++r) {
        const auto stepper = makeStepper(r);
        std::fill(replicateSum.begin(), replicateSum.end(), 0.0);
        for (QuantLib::Size s = 0; s < perReplicate; ++s, ++sampleIndex) {
            if (config.interruptCheck && sampleIndex != 0 && sampleIndex % interruptEvery == 0) {
                config.interruptCheck();
            }
            {
                const QuantLib::MultiPath& path = stepper->next();
                if (simulated < config.samplePaths) {
                    result.samplePaths.push_back(copyPath(path));
                }
                ++simulated;
                std::fill(acc.begin(), acc.end(), 0.0);
                functor(path, acc);
            }
            if (config.antithetic) {
                const QuantLib::MultiPath& path = stepper->antithetic();
                if (simulated < config.samplePaths) {
                    result.samplePaths.push_back(copyPath(path));
                }
                ++simulated;
                std::fill(accAntithetic.begin(), accAntithetic.end(), 0.0);
                functor(path, accAntithetic);
                for (QuantLib::Size k = 0; k < nAccumulators; ++k) {
                    acc[k] = 0.5 * (acc[k] + accAntithetic[k]);
                }
            }
            if (replicates == 1) {
                for (QuantLib::Size k = 0; k < nAccumulators; ++k) {
                    sum[k] += acc[k];
                    sumSq[k] += acc[k] * acc[k];
                }
                const QuantLib::Size done = s + 1;
                maybeRecordRunningMean(done, quarter, 0.25);
                maybeRecordRunningMean(done, half, 0.5);
                maybeRecordRunningMean(done, threeQuarters, 0.75);
            } else {
                for (QuantLib::Size k = 0; k < nAccumulators; ++k) {
                    replicateSum[k] += acc[k];
                }
            }
        }
        if (replicates > 1) {
            // The replicate's mean is one sample of the statistics.
            for (QuantLib::Size k = 0; k < nAccumulators; ++k) {
                const QuantLib::Real m =
                    replicateSum[k] / static_cast<QuantLib::Real>(perReplicate);
                sum[k] += m;
                sumSq[k] += m * m;
            }
            const QuantLib::Size done = r + 1;
            maybeRecordRunningMean(done, quarter, 0.25);
            maybeRecordRunningMean(done, half, 0.5);
            maybeRecordRunningMean(done, threeQuarters, 0.75);
        }
    }

    result.mean.resize(nAccumulators);
    result.standardError.resize(nAccumulators);
    const auto n = static_cast<QuantLib::Real>(units);
    for (QuantLib::Size k = 0; k < nAccumulators; ++k) {
        const QuantLib::Real mean = sum[k] / n;
        result.mean[k] = mean;
        if (units < 2) {
            result.standardError[k] = std::numeric_limits<QuantLib::Real>::quiet_NaN();
        } else {
            QuantLib::Real variance = (sumSq[k] - n * mean * mean) / (n - 1.0);
            if (variance < 0.0) {
                variance = 0.0; // rounding on a constant accumulator
            }
            result.standardError[k] = std::sqrt(variance / n);
        }
    }
    return result;
}

// `generator(r)` is the Gaussian sequence generator of replicate r.
template <class GeneratorFactory>
PathEngineResult simulate(
    const std::shared_ptr<QuantLib::StochasticProcessArray>& processes,
    const QuantLib::TimeGrid& grid,
    const GeneratorFactory& generator,
    QuantLib::Size replicates,
    const PathEngineConfig& config,
    QuantLib::Size nAccumulators,
    const PathFunctor& functor) {
    using GSG = decltype(generator(QuantLib::Size(0)));
    const auto basket = std::dynamic_pointer_cast<const LognormalBasket>(processes);
    if (basket && basket->exactStep()) {
        const LognormalStepTable table = basket->stepTable(grid);
        return reduce(
            [&](QuantLib::Size r) {
                return std::make_unique<TableStepper<GSG>>(table, grid, generator(r));
            },
            replicates, config, nAccumulators, functor);
    }
    return reduce(
        [&](QuantLib::Size r) {
            return std::make_unique<QuantLibStepper<GSG>>(processes, grid, generator(r));
        },
        replicates, config, nAccumulators, functor);
}

} // namespace

unsigned long ScrambleSeed(unsigned long seed, QuantLib::Size replicate) {
    const std::uint64_t root = splitmix64(static_cast<std::uint64_t>(seed));
    return static_cast<unsigned long>(
        splitmix64(root + static_cast<std::uint64_t>(replicate)) & 0xFFFFFFFFULL);
}

PathEngineResult RunPaths(
    const std::shared_ptr<QuantLib::StochasticProcessArray>& processes,
    const QuantLib::TimeGrid& grid,
    const PathEngineConfig& config,
    QuantLib::Size nAccumulators,
    const PathFunctor& functor) {
    if (!processes) {
        QUANTRA_ERROR("path engine: process array is null");
    }
    if (grid.size() < 2) {
        QUANTRA_ERROR("path engine: time grid needs at least one step");
    }
    if (config.paths == 0) {
        QUANTRA_INVALID_ARGUMENT("path engine: paths must be > 0");
    }
    if (config.antithetic && config.paths % 2 != 0) {
        std::ostringstream msg;
        msg << "path engine: paths must be even with antithetic variates, got " << config.paths;
        QUANTRA_INVALID_ARGUMENT(msg.str());
    }
    if (nAccumulators == 0) {
        QUANTRA_INVALID_ARGUMENT("path engine: at least one accumulator is required");
    }
    if (config.samplePaths > config.paths) {
        std::ostringstream msg;
        msg << "path engine: sample_paths (" << config.samplePaths << ") must be <= paths ("
            << config.paths << ")";
        QUANTRA_INVALID_ARGUMENT(msg.str());
    }
    if (!functor) {
        QUANTRA_ERROR("path engine: path functor is empty");
    }

    const QuantLib::Size factors = processes->factors();
    const QuantLib::Size steps = grid.size() - 1;
    const QuantLib::Size dimension = factors * steps;
    if (config.sequence != PathEngineConfig::Sequence::PseudoRandom &&
        dimension > kMaxSobolDimension) {
        std::ostringstream msg;
        msg << "path engine: the Sobol sequence would need " << dimension << " dimensions ("
            << factors << " assets x " << steps << " time steps); QuantLib's Sobol generators "
            << "support at most " << kMaxSobolDimension;
        QUANTRA_INVALID_ARGUMENT(msg.str());
    }
    QuantLib::Size replicates = 1;
    if (config.sequence == PathEngineConfig::Sequence::SobolScrambled) {
        replicates = config.scrambles;
        const QuantLib::Size samples = config.antithetic ? config.paths / 2 : config.paths;
        if (replicates < 2 || samples % replicates != 0) {
            std::ostringstream msg;
            msg << "path engine: SobolScrambled needs at least 2 scrambles and paths that split "
                << "evenly into them, got " << config.scrambles << " scrambles for " << config.paths
                << " paths";
            QUANTRA_INVALID_ARGUMENT(msg.str());
        }
    }

    switch (config.sequence) {
        case PathEngineConfig::Sequence::Sobol:
            if (config.brownianBridge) {
                return simulate(
                    processes, grid,
                    [&](QuantLib::Size) {
                        return SobolBridgeGenerator(
                            factors, steps, QuantLib::SobolBrownianGenerator::Diagonal, config.seed,
                            QuantLib::SobolRsg::JoeKuoD7);
                    },
                    1, config, nAccumulators, functor);
            }
            return simulate(
                processes, grid,
                [&](QuantLib::Size) {
                    return SobolGenerator(
                        QuantLib::SobolRsg(dimension, config.seed, QuantLib::SobolRsg::JoeKuoD7));
                },
                1, config, nAccumulators, functor);
        case PathEngineConfig::Sequence::SobolScrambled:
            if (config.brownianBridge) {
                return simulate(
                    processes, grid,
                    [&](QuantLib::Size r) {
                        return ScrambledBridgeGenerator(
                            factors, steps, QuantLib::SobolBrownianGenerator::Diagonal, config.seed,
                            QuantLib::SobolRsg::JoeKuoD7, ScrambleSeed(config.seed, r));
                    },
                    replicates, config, nAccumulators, functor);
            }
            return simulate(
                processes, grid,
                [&](QuantLib::Size r) {
                    return ScrambledGenerator(
                        QuantLib::Burley2020SobolRsg(
                            dimension, config.seed, QuantLib::SobolRsg::JoeKuoD7,
                            ScrambleSeed(config.seed, r)));
                },
                replicates, config, nAccumulators, functor);
        case PathEngineConfig::Sequence::PseudoRandom:
            return simulate(
                processes, grid,
                [&](QuantLib::Size) {
                    return QuantLib::PseudoRandom::make_sequence_generator(dimension, config.seed);
                },
                1, config, nAccumulators, functor);
    }
    QUANTRA_ERROR("path engine: unknown random sequence");
    return {};
}

}} // namespace quantra::mc
