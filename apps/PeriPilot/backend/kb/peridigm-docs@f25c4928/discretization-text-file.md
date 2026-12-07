# Text File discretization and node sets

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/io/discretization/Peridigm_TextFileDiscretization.cpp

- `src/io/discretization/Peridigm_TextFileDiscretization.cpp:80` `TEUCHOS_TEST_FOR_EXCEPT_MSG(params->get<string>("Type") != "Text File", "Invalid Type in TextFileDiscretization");`
- `src/io/discretization/Peridigm_TextFileDiscretization.cpp:82` `string meshFileName = params->get<string>("Input Mesh File");`
- `src/io/discretization/Peridigm_TextFileDiscretization.cpp:83` `if(params->isParameter("Omit Bonds Between Blocks"))`
- `src/io/discretization/Peridigm_TextFileDiscretization.cpp:84` `bondFilterCommand = params->get<string>("Omit Bonds Between Blocks");`
- `src/io/discretization/Peridigm_TextFileDiscretization.cpp:376` `string msg = "**** Error, unrecognized value for \"Omit Bonds Between Blocks\":  ";`

