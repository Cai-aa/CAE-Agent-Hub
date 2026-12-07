# Elastic (LPS) material: parameters read by the frozen build

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/materials/Peridigm_ElasticMaterial.cpp

- `src/materials/Peridigm_ElasticMaterial.cpp:73` `m_density = params.get<double>("Density");`
- `src/materials/Peridigm_ElasticMaterial.cpp:74` `m_horizon = params.get<double>("Horizon");`
- `src/materials/Peridigm_ElasticMaterial.cpp:75` `if(params.isParameter("Apply Automatic Differentiation Jacobian"))`
- `src/materials/Peridigm_ElasticMaterial.cpp:76` `m_applyAutomaticDifferentiationJacobian = params.get<bool>("Apply Automatic Differentiation Jacobian");`
- `src/materials/Peridigm_ElasticMaterial.cpp:78` `if(params.isParameter("Thermal Expansion Coefficient")){`
- `src/materials/Peridigm_ElasticMaterial.cpp:79` `m_alpha = params.get<double>("Thermal Expansion Coefficient");`
- `src/materials/Peridigm_ElasticMaterial.cpp:83` `if(params.isParameter("Compute Partial Stress"))`
- `src/materials/Peridigm_ElasticMaterial.cpp:84` `m_computePartialStress = params.get<bool>("Compute Partial Stress");`

## src/materials/Peridigm_Material.cpp

- `src/materials/Peridigm_Material.cpp:341` `if( params.isParameter("Bulk Modulus") ){`
- `src/materials/Peridigm_Material.cpp:343` `bulkModulus = params.get<double>("Bulk Modulus");`
- `src/materials/Peridigm_Material.cpp:345` `if( params.isParameter("Shear Modulus") ){`
- `src/materials/Peridigm_Material.cpp:346` `shearModulus = params.get<double>("Shear Modulus");`
- `src/materials/Peridigm_Material.cpp:349` `if( params.isParameter("Young's Modulus") ){`
- `src/materials/Peridigm_Material.cpp:350` `youngsModulus = params.get<double>("Young's Modulus");`
- `src/materials/Peridigm_Material.cpp:353` `if( params.isParameter("Poisson's Ratio") ){`
- `src/materials/Peridigm_Material.cpp:354` `poissonsRatio = params.get<double>("Poisson's Ratio");`
- `src/materials/Peridigm_Material.cpp:357` `if( params.isParameter("Plane Strain") ){`
- `src/materials/Peridigm_Material.cpp:358` `isPlaneStrain = params.get<bool>("Plane Strain");`
- `src/materials/Peridigm_Material.cpp:360` `if( params.isParameter("Plane Stress") ){`
- `src/materials/Peridigm_Material.cpp:361` `isPlaneStress = params.get<bool>("Plane Stress");`
- `src/materials/Peridigm_Material.cpp:369` `TEUCHOS_TEST_FOR_EXCEPT_MSG(numDefinedConstants != 2, "**** Error:  Exactly two elastic constants must be provided.  Allowable constants are \"Bulk Modulus\", \"Shear Modulus\", \"Young's Modulus\", \`
- `src/materials/Peridigm_Material.cpp:385` `TEUCHOS_TEST_FOR_EXCEPT_MSG(true, "**** Error:  Exactly two elastic constants must be provided.  Allowable constants are \"Bulk Modulus\", \"Shear Modulus\", \"Young's Modulus\", \"Poisson's Ratio\".\`
- `src/materials/Peridigm_Material.cpp:397` `if( params.isParameter("Bulk Modulus") ){`
- `src/materials/Peridigm_Material.cpp:399` `bulkModulus = params.get<double>("Bulk Modulus");`
- `src/materials/Peridigm_Material.cpp:401` `if( params.isParameter("Shear Modulus") ){`
- `src/materials/Peridigm_Material.cpp:402` `shearModulus = params.get<double>("Shear Modulus");`
- `src/materials/Peridigm_Material.cpp:405` `if( params.isParameter("Young's Modulus") ){`
- `src/materials/Peridigm_Material.cpp:406` `youngsModulus = params.get<double>("Young's Modulus");`
- `src/materials/Peridigm_Material.cpp:409` `if( params.isParameter("Poisson's Ratio") ){`
- `src/materials/Peridigm_Material.cpp:410` `poissonsRatio = params.get<double>("Poisson's Ratio");`
- `src/materials/Peridigm_Material.cpp:419` `TEUCHOS_TEST_FOR_EXCEPT_MSG(numDefinedConstants != 2, "**** Error:  Exactly two elastic constants must be provided.  Allowable constants are \"Bulk Modulus\", \"Shear Modulus\", \"Young's Modulus\", \`
- `src/materials/Peridigm_Material.cpp:430` `TEUCHOS_TEST_FOR_EXCEPT_MSG(true, "**** Error:  Exactly two elastic constants must be provided.  Allowable constants are \"Bulk Modulus\", \"Shear Modulus\", \"Young's Modulus\", \"Poisson's Ratio\".\`

## src/materials/Peridigm_MaterialFactory.cpp

- `src/materials/Peridigm_MaterialFactory.cpp:67` `#include "Peridigm_VectorPoissonMaterial.hpp"`
- `src/materials/Peridigm_MaterialFactory.cpp:87` `if (materialModelName == "Elastic")`
- `src/materials/Peridigm_MaterialFactory.cpp:121` `else if (materialModelName == "Vector Poisson")`
- `src/materials/Peridigm_MaterialFactory.cpp:122` `materialModel = Teuchos::rcp( new VectorPoissonMaterial(materialParams) );`
- `src/materials/Peridigm_MaterialFactory.cpp:153` `invalidMaterial += ", must be \"Elastic\" or \"Elastic Plastic\" or \"Elastic Plastic Hardening\" or \"Viscoelastic\" or \"Elastic Correspondence\" or \"LCM\" or \"Vector Poisson\".\n";`

