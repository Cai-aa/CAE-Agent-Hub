# Critical Stretch damage model

Build `f25c4928`; extracted from source, not from documentation of another version.

## src/damage/Peridigm_CriticalStretchDamageModel.cpp

- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:1` `/*! \file Peridigm_CriticalStretchDamageModel.cpp */`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:48` `#include "Peridigm_CriticalStretchDamageModel.hpp"`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:53` `PeridigmNS::CriticalStretchDamageModel::CriticalStretchDamageModel(const Teuchos::ParameterList& params)`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:54` `: DamageModel(params), m_applyThermalStrains(false), m_modelCoordinatesFieldId(-1), m_coordinatesFieldId(-1), m_damageFieldId(-1), m_bondDamageFieldId(-1), m_deltaTemperatureFieldId(-1)`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:56` `m_criticalStretch = params.get<double>("Critical Stretch");`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:58` `if(params.isParameter("Thermal Expansion Coefficient")){`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:59` `m_alpha = params.get<double>("Thermal Expansion Coefficient");`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:66` `m_damageFieldId = fieldManager.getFieldId(PeridigmNS::PeridigmField::ELEMENT, PeridigmNS::PeridigmField::SCALAR, PeridigmNS::PeridigmField::TWO_STEP, "Damage");`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:67` `m_bondDamageFieldId = fieldManager.getFieldId(PeridigmNS::PeridigmField::BOND, PeridigmNS::PeridigmField::SCALAR, PeridigmNS::PeridigmField::TWO_STEP, "Bond_Damage");`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:74` `m_fieldIds.push_back(m_bondDamageFieldId);`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:79` `PeridigmNS::CriticalStretchDamageModel::~CriticalStretchDamageModel()`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:84` `PeridigmNS::CriticalStretchDamageModel::initialize(const double dt,`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:90` `double *damage, *bondDamage;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:92` `dataManager.getData(m_bondDamageFieldId, PeridigmField::STEP_NP1)->ExtractView(&bondDamage);`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:103` `bondDamage[bondIndex++] = 0.0;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:109` `PeridigmNS::CriticalStretchDamageModel::computeDamage(const double dt,`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:115` `double *x, *y, *damage, *bondDamageN, *bondDamageNP1, *deltaTemperature;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:119` `dataManager.getData(m_bondDamageFieldId, PeridigmField::STEP_N)->ExtractView(&bondDamageN);`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:120` `dataManager.getData(m_bondDamageFieldId, PeridigmField::STEP_NP1)->ExtractView(&bondDamageNP1);`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:125` `double trialDamage(0.0);`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:128` `double nodeInitialX[3], nodeCurrentX[3], initialDistance, currentDistance, relativeExtension, totalDamage;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:131` `*(dataManager.getData(m_bondDamageFieldId, PeridigmField::STEP_NP1)) = *(dataManager.getData(m_bondDamageFieldId, PeridigmField::STEP_N));`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:156` `trialDamage = 0.0;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:157` `if(relativeExtension > m_criticalStretch)`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:158` `trialDamage = 1.0;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:159` `if(trialDamage > bondDamageNP1[bondIndex]){`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:160` `bondDamageNP1[bondIndex] = trialDamage;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:174` `totalDamage = 0.0;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:176` `totalDamage += bondDamageNP1[bondIndex++];`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:179` `totalDamage /= numNeighbors;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:181` `totalDamage = 0.0;`
- `src/damage/Peridigm_CriticalStretchDamageModel.cpp:182` `damage[nodeId] = totalDamage;`

