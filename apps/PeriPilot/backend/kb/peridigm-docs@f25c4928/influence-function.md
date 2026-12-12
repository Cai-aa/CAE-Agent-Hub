# Influence functions (P1 uses One)

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/core/Peridigm_InfluenceFunction.cpp

- `src/core/Peridigm_InfluenceFunction.cpp:1` `/*! \file Peridigm_InfluenceFunction.cpp */`
- `src/core/Peridigm_InfluenceFunction.cpp:48` `#include "Peridigm_InfluenceFunction.hpp"`
- `src/core/Peridigm_InfluenceFunction.cpp:52` `PG_RuntimeCompiler::Function PeridigmNS::InfluenceFunction::rtcFunction(3, "rtcInfluenceFunctionUserDefinedFunction");`
- `src/core/Peridigm_InfluenceFunction.cpp:54` `PeridigmNS::InfluenceFunction& PeridigmNS::InfluenceFunction::self() {`
- `src/core/Peridigm_InfluenceFunction.cpp:55` `static InfluenceFunction influenceFunction;`
- `src/core/Peridigm_InfluenceFunction.cpp:59` `PeridigmNS::InfluenceFunction::InfluenceFunction() : m_influenceFunction(NULL) {`
- `src/core/Peridigm_InfluenceFunction.cpp:62` `setInfluenceFunction("One");`
- `src/core/Peridigm_InfluenceFunction.cpp:70` `double PeridigmNS::InfluenceFunction::userDefinedInfluenceFunction(double zeta, double horizon){`

