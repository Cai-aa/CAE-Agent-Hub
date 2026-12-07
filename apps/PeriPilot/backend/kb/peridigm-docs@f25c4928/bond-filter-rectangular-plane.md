# Rectangular_Plane bond filter (precracks)

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/io/discretization/Peridigm_Discretization.cpp

- `src/io/discretization/Peridigm_Discretization.cpp:158` `if(type == "Rectangular_Plane"){`
- `src/io/discretization/Peridigm_Discretization.cpp:160` `normal[0] = params.get<double>("Normal_X");`
- `src/io/discretization/Peridigm_Discretization.cpp:163` `lowerLeftCorner[0] = params.get<double>("Lower_Left_Corner_X");`
- `src/io/discretization/Peridigm_Discretization.cpp:164` `lowerLeftCorner[1] = params.get<double>("Lower_Left_Corner_Y");`
- `src/io/discretization/Peridigm_Discretization.cpp:165` `lowerLeftCorner[2] = params.get<double>("Lower_Left_Corner_Z");`
- `src/io/discretization/Peridigm_Discretization.cpp:166` `bottomUnitVector[0] = params.get<double>("Bottom_Unit_Vector_X");`
- `src/io/discretization/Peridigm_Discretization.cpp:167` `bottomUnitVector[1] = params.get<double>("Bottom_Unit_Vector_Y");`
- `src/io/discretization/Peridigm_Discretization.cpp:168` `bottomUnitVector[2] = params.get<double>("Bottom_Unit_Vector_Z");`
- `src/io/discretization/Peridigm_Discretization.cpp:169` `bottomLength = params.get<double>("Bottom_Length");`
- `src/io/discretization/Peridigm_Discretization.cpp:170` `sideLength = params.get<double>("Side_Length");`
- `src/io/discretization/Peridigm_Discretization.cpp:180` `normal[0] = params.get<double>("Normal_X");`
- `src/io/discretization/Peridigm_Discretization.cpp:202` `msg += "\n**** Allowable types are:  Rectangular_Plane, Disk, and Exodus Mesh.\n";`

- `src/io/discretization/Peridigm_BondFilter.cpp`: not present in this build

