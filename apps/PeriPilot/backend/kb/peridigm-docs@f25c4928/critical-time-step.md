# Peridigm's own stable time-step estimate (compare R-TI-01 and the T0 finding)

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/core/Peridigm_CriticalTimeStep.cpp

- `src/core/Peridigm_CriticalTimeStep.cpp:62` `double density = materialModel()->Density();`
- `src/core/Peridigm_CriticalTimeStep.cpp:65` `double horizon(0.0);`
- `src/core/Peridigm_CriticalTimeStep.cpp:67` `PeridigmNS::HorizonManager& horizonManager = PeridigmNS::HorizonManager::self();`
- `src/core/Peridigm_CriticalTimeStep.cpp:68` `bool blockHasConstantHorizon = horizonManager.blockHasConstantHorizon(blockName);`
- `src/core/Peridigm_CriticalTimeStep.cpp:70` `horizon = horizonManager.getBlockConstantHorizonValue(blockName);`
- `src/core/Peridigm_CriticalTimeStep.cpp:78` `double springConstant(0.0);`
- `src/core/Peridigm_CriticalTimeStep.cpp:80` `springConstant = 18.0*bulkModulus/(pi*horizon*horizon*horizon*horizon);`
- `src/core/Peridigm_CriticalTimeStep.cpp:93` `double delta = horizonManager.evaluateHorizon(blockName, X[0], X[1], X[2]);`
- `src/core/Peridigm_CriticalTimeStep.cpp:94` `springConstant = 18.0*bulkModulus/(pi*delta*delta*delta*delta);`
- `src/core/Peridigm_CriticalTimeStep.cpp:100` `double initialDistance = std::sqrt( (X[0] - x[neighborID*3  ])*(X[0] - x[neighborID*3  ]) +`
- `src/core/Peridigm_CriticalTimeStep.cpp:112` `timestepDenominator += neighborVolume*springConstant/initialDistance;`
- `src/core/Peridigm_CriticalTimeStep.cpp:115` `double criticalTimeStep = 1.0e50;`
- `src/core/Peridigm_CriticalTimeStep.cpp:117` `criticalTimeStep = sqrt(2.0*density/timestepDenominator);`
- `src/core/Peridigm_CriticalTimeStep.cpp:118` `if(criticalTimeStep < minCriticalTimeStep)`
- `src/core/Peridigm_CriticalTimeStep.cpp:119` `minCriticalTimeStep = criticalTimeStep;`

