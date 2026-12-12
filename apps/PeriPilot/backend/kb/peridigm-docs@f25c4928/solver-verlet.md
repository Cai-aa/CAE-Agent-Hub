# Explicit Verlet solver parameters

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/core/Peridigm.cpp

- `src/core/Peridigm.cpp:1005` `currentTime = firstSolver->get("Initial Time", 0.0);`
- `src/core/Peridigm.cpp:1262` `if(solverParams->isSublist("Verlet")){`
- `src/core/Peridigm.cpp:1292` `Teuchos::RCP<Teuchos::ParameterList> verletParams = sublist(solverParams, "Verlet", true);`
- `src/core/Peridigm.cpp:1306` `if(verletParams->isParameter("Fixed dt")){`
- `src/core/Peridigm.cpp:1307` `userDefinedTimeStep = verletParams->get<double>("Fixed dt");`
- `src/core/Peridigm.cpp:1312` `if(verletParams->isParameter("Safety Factor")){`
- `src/core/Peridigm.cpp:1313` `safetyFactor = verletParams->get<double>("Safety Factor");`
- `src/core/Peridigm.cpp:1316` `double timeInitial = solverParams->get("Initial Time", 0.0);`
- `src/core/Peridigm.cpp:1317` `double timeFinal   = solverParams->get("Final Time", 1.0);`
- `src/core/Peridigm.cpp:1336` `cout << "Time step (seconds):" << endl;`
- `src/core/Peridigm.cpp:1337` `cout << "  Stable time step    " << globalCriticalTimeStep << endl;`
- `src/core/Peridigm.cpp:1338` `if(verletParams->isParameter("Fixed dt"))`
- `src/core/Peridigm.cpp:1342` `if(verletParams->isParameter("Safety Factor"))`
- `src/core/Peridigm.cpp:1346` `cout << "  Time step           " << dt << "\n" << endl;`
- `src/core/Peridigm.cpp:2058` `if( solverParams->isParameter("Final Time") && noxQuasiStaticParams->isParameter("Number of Load Steps") ){`
- `src/core/Peridigm.cpp:2059` `double timeInitial = solverParams->get("Initial Time", 0.0);`
- `src/core/Peridigm.cpp:2060` `double timeFinal = solverParams->get<double>("Final Time");`
- `src/core/Peridigm.cpp:2557` `belosList.set( "Output Frequency", -1 );`
- `src/core/Peridigm.cpp:2561` `belosList.set( "Output Frequency", 1 );`
- `src/core/Peridigm.cpp:2580` `if( solverParams->isParameter("Final Time") && quasiStaticParams->isParameter("Number of Load Steps") ){`
- `src/core/Peridigm.cpp:2581` `double timeInitial = solverParams->get("Initial Time", 0.0);`
- `src/core/Peridigm.cpp:2582` `double timeFinal = solverParams->get<double>("Final Time");`
- `src/core/Peridigm.cpp:3012` `Teuchos::ParameterList& verletParams = explicitSolverParams->sublist("Verlet");`
- `src/core/Peridigm.cpp:3013` `if(verletSolverParams->isParameter("Fixed dt")){`
- `src/core/Peridigm.cpp:3014` `double userDefinedTimeStep = verletSolverParams->get<double>("Fixed dt");`
- `src/core/Peridigm.cpp:3015` `verletParams.set("Fixed dt", userDefinedTimeStep);`
- `src/core/Peridigm.cpp:3019` `if(verletSolverParams->isParameter("Safety Factor"))`
- `src/core/Peridigm.cpp:3020` `safetyFactor = verletSolverParams->get<double>("Safety Factor");`
- `src/core/Peridigm.cpp:3021` `verletParams.set("Safety Factor", safetyFactor);`
- `src/core/Peridigm.cpp:3024` `explicitSolverParams->set("Initial Time", timePrevious);`
- `src/core/Peridigm.cpp:3025` `explicitSolverParams->set("Final Time", timeFinal);`
- `src/core/Peridigm.cpp:3027` `if(verletSolverParams->isParameter("Output Frequency")){`
- `src/core/Peridigm.cpp:3028` `int output_frequency = verletSolverParams->get<int>("Output Frequency");`
- `src/core/Peridigm.cpp:3074` `belosList.set( "Output Frequency", -1 );`
- `src/core/Peridigm.cpp:3078` `belosList.set( "Output Frequency", 1 );`
- `src/core/Peridigm.cpp:3097` `if( solverParams->isParameter("Final Time") && implicitSolverParams->isParameter("Number of Load Steps") ){`
- `src/core/Peridigm.cpp:3098` `double timeInitial = solverParams->get("Initial Time", 0.0);`
- `src/core/Peridigm.cpp:3099` `double timeFinal = solverParams->get<double>("Final Time");`
- `src/core/Peridigm.cpp:3641` `double timeInitial = solverParams->get("Initial Time", 0.0);`
- `src/core/Peridigm.cpp:3642` `double timeFinal = solverParams->get<double>("Final Time");`
- `src/core/Peridigm.cpp:3647` `double dt                      = implicitParams->get<double>("Fixed dt");`
- `src/core/Peridigm.cpp:3674` `belosList.set( "Output Frequency", -1 );`
- `src/core/Peridigm.cpp:4464` `double timeInitial = solverParams->get("Initial Time", 0.0);`
- `src/core/Peridigm.cpp:4465` `currentTime += solverParams->get("Final Time", 1.0)-timeInitial;`
- `src/core/Peridigm.cpp:4550` `double timeInitial = solverParams->get("Initial Time", 0.0);`

