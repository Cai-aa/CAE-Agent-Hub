# Exodus output parameters

Build `f25c4928`; extracted from source, not from documentation of another version.

- `src/io/Peridigm_OutputManager.cpp`: not present in this build

## src/io/Peridigm_OutputManager_ExodusII.cpp

- `src/io/Peridigm_OutputManager_ExodusII.cpp:111` `frequency = params->get<int>("Output Frequency",-1);`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:114` `outputFormat = params->get<string>("Output Format","BINARY");`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:122` `filenameBase = params->get<string>("Output Filename","dump");`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:129` `outputVariables = sublist(params, "Output Variables");`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:171` `validParameterList.set("Output Filename","dump");`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:174` `Teuchos::setStringToIntegralParameter<int>("Output Format","BINARY","ASCII or BINARY",Teuchos::tuple<string>("ASCII","BINARY"),&validParameterList);`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:175` `setIntParameter("Output Frequency",-1,"Frequency of Output",&validParameterList,intParam);`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:176` `validParameterList.set("Parallel Write",true);`
- `src/io/Peridigm_OutputManager_ExodusII.cpp:200` `Teuchos::ParameterList& validOutputVariablesParameterList = validParameterList.sublist("Output Variables");`

