# Boundary and initial conditions

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/core/Peridigm_BoundaryAndInitialConditionManager.cpp

- `src/core/Peridigm_BoundaryAndInitialConditionManager.cpp:189` `containerParams.set("Type","Prescribed_Displacement");`
- `src/core/Peridigm_BoundaryAndInitialConditionManager.cpp:191` `containerParams.set("Node Set","RANK_DEFICIENT_NODES");`
- `src/core/Peridigm_BoundaryAndInitialConditionManager.cpp:192` `containerParams.set("Value","0.0");`
- `src/core/Peridigm_BoundaryAndInitialConditionManager.cpp:193` `containerParams.set("Coordinate","x");`
- `src/core/Peridigm_BoundaryAndInitialConditionManager.cpp:197` `containerParams.set("Coordinate","y");`
- `src/core/Peridigm_BoundaryAndInitialConditionManager.cpp:199` `containerParams.set("Coordinate","z");`

## src/core/Peridigm_BoundaryCondition.cpp

- `src/core/Peridigm_BoundaryCondition.cpp:68` `string nodeSet = bcParams.get<string>("Node Set");`
- `src/core/Peridigm_BoundaryCondition.cpp:72` `if(bcParams.isType<double>("Value")){`
- `src/core/Peridigm_BoundaryCondition.cpp:74` `ss << bcParams.get<double>("Value");`
- `src/core/Peridigm_BoundaryCondition.cpp:75` `bcParams.set("Value", ss.str());`
- `src/core/Peridigm_BoundaryCondition.cpp:77` `function = bcParams.get<string>("Value");`

